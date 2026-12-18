import { plainErrorMessage } from "../../api";
import { resolveLocale } from "../../../i18n/i18n";
import type {
  AskWorkFetch,
  EventSourceFactory,
  EventStreamConnection,
  EventStreamHandlers,
  SseEvent,
} from "./types";

export const SSE_ACCEPT = "text/event-stream";
export const DEFAULT_API_BASE = "/api/enterprise/v1";
export const LAST_EVENT_ID_HEADER = "Last-Event-ID";
export const SSE_RECONNECT_ATTEMPTS = 4;
export const SSE_RECONNECT_DELAY_MS = 1500;

export function normalizeLastEventId(
  value: string | number | null | undefined,
): string | null {
  if (value === null || value === undefined) return null;
  const text = String(value).trim();
  if (!/^\d+$/.test(text)) return null;
  return text;
}

export interface SseParser {
  feed(chunk: string): SseEvent[];
  flush(): SseEvent[];
  readonly lastEventId: string | null;
}

export function createSseParser(
  initialLastEventId?: string | number | null,
): SseParser {
  let buffer = "";
  let lastEventId = normalizeLastEventId(initialLastEventId);
  let pendingId: string | null = null;
  let eventName = "";
  let dataLines: string[] = [];
  let pendingEvents: SseEvent[] = [];

  const dispatchFrame = (): void => {
    if (dataLines.length === 0) {
      dataLines = [];
      eventName = "";
      pendingId = null;
      return;
    }
    const raw = dataLines.join("\n");
    const frameId = pendingId;
    const name = eventName.trim() || "message";
    dataLines = [];
    eventName = "";
    pendingId = null;
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
    } catch {
      // A malformed frame is skipped; reconnect resumes from the last
      // complete event id so nothing half-parsed is shown.
      return;
    }
    if (frameId !== null && frameId !== "") lastEventId = frameId;
    pendingEvents.push({
      id: frameId ?? lastEventId ?? "",
      event: name,
      data: parsed,
    });
  };

  const processLine = (line: string): void => {
    if (line === "") {
      dispatchFrame();
      return;
    }
    if (line.startsWith(":")) return;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") {
      eventName = value;
    } else if (field === "data") {
      dataLines.push(value);
    } else if (field === "id") {
      if (!value.includes("\0")) pendingId = value;
    }
  };

  return {
    feed(chunk: string): SseEvent[] {
      pendingEvents = [];
      buffer += chunk;
      let idx = buffer.indexOf("\n");
      while (idx !== -1) {
        let line = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 1);
        if (line.endsWith("\r")) line = line.slice(0, -1);
        processLine(line);
        idx = buffer.indexOf("\n");
      }
      const out = pendingEvents;
      pendingEvents = [];
      return out;
    },
    flush(): SseEvent[] {
      // Incomplete trailing frames are discarded so a reconnect can replay
      // them using the last complete Last-Event-ID.
      buffer = "";
      const out = pendingEvents;
      pendingEvents = [];
      return out;
    },
    get lastEventId(): string | null {
      return lastEventId;
    },
  };
}

export function parseSseText(
  text: string,
  initialLastEventId?: string | number | null,
): { events: SseEvent[]; lastEventId: string | null } {
  const parser = createSseParser(initialLastEventId);
  const events = [...parser.feed(text), ...parser.flush()];
  return { events, lastEventId: parser.lastEventId };
}

export interface ThreadEventsRequest {
  url: string;
  headers: Record<string, string>;
  lastEventId: string | null;
}

export function buildThreadEventsRequest(
  threadId: string,
  options?: {
    baseUrl?: string;
    lastEventId?: string | number | null;
  },
): ThreadEventsRequest {
  const base = (options?.baseUrl ?? DEFAULT_API_BASE).replace(/\/+$/, "");
  const encoded = encodeURIComponent(threadId);
  const last = normalizeLastEventId(options?.lastEventId);
  const headers: Record<string, string> = { Accept: SSE_ACCEPT };
  if (last !== null) headers[LAST_EVENT_ID_HEADER] = last;
  return {
    url: `${base}/threads/${encoded}/events`,
    headers,
    lastEventId: last,
  };
}

export class SseStreamError extends Error {
  readonly code: string;
  readonly status: number;
  readonly fallbackMessage: string;

  constructor(code: string, status: number, fallbackMessage = "") {
    super(fallbackMessage || code);
    this.name = "SseStreamError";
    this.code = code;
    this.status = status;
    this.fallbackMessage = fallbackMessage;
  }

  userMessage(locale?: string | null): string {
    const loc = resolveLocale(locale);
    return plainErrorMessage(this.code, loc, this.fallbackMessage);
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function firstString(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === "string" && value.trim() !== "") return value;
  }
  return undefined;
}

async function readErrorEnvelope(
  response: Response,
): Promise<{ code?: string; message?: string }> {
  try {
    const payload = await response.json();
    const root = asRecord(payload);
    if (!root) return {};
    const detail = asRecord(root.detail);
    const source = detail ?? root;
    return {
      code: firstString(source.code, source.error_code, root.code),
      message: firstString(source.message, source.detail, root.message),
    };
  } catch {
    return {};
  }
}

async function errorForResponse(response: Response): Promise<SseStreamError> {
  const status = typeof response.status === "number" ? response.status : 0;
  const envelope = await readErrorEnvelope(response);
  let fallback = "HTTP_ERROR";
  if (status === 401) fallback = "AUTH_REQUIRED";
  else if (status === 403) fallback = "FORBIDDEN";
  else if (status === 408) fallback = "TIMEOUT";
  else if (status === 429) fallback = "RATE_LIMITED";
  else if (status === 0) fallback = "NETWORK_ERROR";
  return new SseStreamError(
    envelope.code ?? fallback,
    status,
    envelope.message ?? "",
  );
}

function defaultFetch(input: string, init?: RequestInit): Promise<Response> {
  if (typeof fetch !== "function") {
    return Promise.reject(new Error("fetch is unavailable"));
  }
  return fetch(input, init);
}

export interface OpenFetchEventStreamOptions {
  fetchImpl?: AskWorkFetch;
  headers: Record<string, string>;
  lastEventId: string | null;
  handlers: EventStreamHandlers;
}

export function openFetchEventStream(
  url: string,
  options: OpenFetchEventStreamOptions,
): EventStreamConnection {
  let closed = false;
  const controller =
    typeof AbortController !== "undefined" ? new AbortController() : null;
  const headers: Record<string, string> = { ...options.headers };
  const last = normalizeLastEventId(options.lastEventId);
  if (last !== null) headers[LAST_EVENT_ID_HEADER] = last;
  const fetchImpl = options.fetchImpl ?? defaultFetch;

  void (async () => {
    try {
      const init: RequestInit = {
        method: "GET",
        credentials: "include",
        headers,
      };
      if (controller) init.signal = controller.signal;
      let response: Response;
      try {
        response = await fetchImpl(url, init);
      } catch (error) {
        if (!closed) options.handlers.onError?.(error);
        return;
      }
      if (closed) return;
      const ok =
        typeof response.ok === "boolean"
          ? response.ok
          : typeof response.status === "number" &&
            response.status >= 200 &&
            response.status < 300;
      if (!ok) {
        options.handlers.onError?.(await errorForResponse(response));
        return;
      }
      options.handlers.onOpen?.();
      const parser = createSseParser(last);
      const emit = (events: SseEvent[]): void => {
        for (const event of events) {
          if (closed) return;
          options.handlers.onEvent(event);
        }
      };
      const body = response.body as
        | ReadableStream<Uint8Array>
        | null
        | undefined;
      if (body && typeof body.getReader === "function") {
        const reader = body.getReader();
        const decoder =
          typeof TextDecoder !== "undefined" ? new TextDecoder() : null;
        while (!closed) {
          const result = await reader.read();
          if (result.done) break;
          const value = result.value;
          const chunk = decoder
            ? decoder.decode(value ?? new Uint8Array(), { stream: true })
            : String(value ?? "");
          emit(parser.feed(chunk));
        }
        if (!closed && decoder) {
          const tail = decoder.decode();
          if (tail) emit(parser.feed(tail));
        }
      } else if (typeof response.text === "function") {
        const text = await response.text();
        if (!closed) emit(parser.feed(text));
      }
      if (!closed) options.handlers.onClose?.();
    } catch (error) {
      if (!closed) options.handlers.onError?.(error);
    }
  })();

  return {
    close: () => {
      if (closed) return;
      closed = true;
      try {
        controller?.abort();
      } catch {
        /* abort is best-effort */
      }
    },
  };
}

export interface ConnectThreadEventsOptions {
  threadId: string;
  baseUrl?: string;
  lastEventId?: string | number | null;
  fetchImpl?: AskWorkFetch;
  eventSourceFactory?: EventSourceFactory;
  handlers: EventStreamHandlers;
}

export function connectThreadEvents(
  options: ConnectThreadEventsOptions,
): EventStreamConnection {
  const request = buildThreadEventsRequest(options.threadId, {
    baseUrl: options.baseUrl,
    lastEventId: options.lastEventId,
  });
  if (options.eventSourceFactory) {
    let closed = false;
    const connection = options.eventSourceFactory(request.url, {
      lastEventId: request.lastEventId,
      headers: { ...request.headers },
      handlers: options.handlers,
    });
    return {
      close: () => {
        if (closed) return;
        closed = true;
        try {
          connection.close();
        } catch {
          /* close is best-effort */
        }
      },
    };
  }
  return openFetchEventStream(request.url, {
    fetchImpl: options.fetchImpl,
    headers: request.headers,
    lastEventId: request.lastEventId,
    handlers: options.handlers,
  });
}
