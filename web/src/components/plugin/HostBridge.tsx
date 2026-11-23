// The iframe host bridge (ALAN-1 Day 18, PLAN §2.1 / §11.1).
//
// Mounted once, above the router, so the launch handshake runs before the
// plugin surface needs a session. It is a no-op outside `?embed=1`.
//
// Security:
//   * every inbound message is origin-checked against the manifest allow-list
//     (`host.plugin.bridge_origins`, falling back to `frame_ancestors`);
//   * a message can not carry a role, tenant or permission — those keys are
//     rejected by `validateHostMessage` and never reach React state;
//   * a refusal is reported to the API as a code + bare origin, and the API
//     writes one audit row (no approval, no outbox);
//   * outbound messages use `hostOrigin` as `targetOrigin`, never `*`;
//   * theme and locale are applied as CSS variables / locale state, never as
//     inline script or an HTML string.
//
// The provider also exposes `close()` and `open(path)` so the shell can hand
// navigation to the host instead of routing inside the frame.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ApiError, api } from "../../api/client";
import { isEmbed } from "../../lib/format";
import {
  clampHeight,
  isAllowedOrigin,
  looksLikeHostMessage,
  normalizeOrigins,
  parseOrigin,
  referrerOrigin,
  themeVariables,
  validateHostMessage,
  validateInternalPath,
} from "../../lib/hostBridge";
import { useAuth } from "../../auth/AuthContext";
import { useLocale } from "../LocaleProvider";

export interface HostBridgeValue {
  embedded: boolean;
  connected: boolean;
  close: () => void;
  open: (path: string) => void;
}

const NOOP = () => {};
const DEFAULT_VALUE: HostBridgeValue = {
  embedded: false,
  connected: false,
  close: NOOP,
  open: NOOP,
};

const HostBridgeContext = createContext<HostBridgeValue>(DEFAULT_VALUE);

export function useHostBridge(): HostBridgeValue {
  return useContext(HostBridgeContext);
}

function refusalCode(problem: unknown): string {
  if (problem instanceof ApiError) {
    const raw = problem.detail;
    const body =
      raw && typeof raw === "object" && "detail" in raw
        ? (raw as { detail: unknown }).detail
        : raw;
    if (body && typeof body === "object" && "code" in body) {
      const code = (body as { code: unknown }).code;
      if (typeof code === "string" && code) return code;
    }
  }
  return "LAUNCH_REFUSED";
}

export function HostBridgeProvider({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const { setLocale, t } = useLocale();
  const embedded = typeof window !== "undefined" && isEmbed(window.location.search);
  const [connected, setConnected] = useState(false);
  const [originReady, setOriginReady] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const hostOrigin = useRef<string | null>(null);
  const allowlist = useRef<string[]>([]);
  const authenticated = useRef(Boolean(user));
  const authLoading = useRef(Boolean(loading));
  const launching = useRef(false);
  const refusedReports = useRef(0);
  const pendingLaunch = useRef<string | null>(null);

  authenticated.current = Boolean(user);
  authLoading.current = Boolean(loading);

  const reportRefused = useCallback(
    (kind: "origin_rejected" | "message_refused", origin: unknown, reason: string) => {
      // Never echo the payload; only a bare origin and a fixed reason code.
      const clean = parseOrigin(origin);
      if (!clean || refusedReports.current >= 5) return;
      refusedReports.current += 1;
      void api.reportBridgeEvent({ kind, origin: clean, reason }).catch(() => {
        /* The id is our own origin; a failed report never blocks the UI. */
      });
    },
    [],
  );

  // Read the manifest allow-list once. A failure fails closed: no origin.
  useEffect(() => {
    if (!embedded) return;
    let cancelled = false;
    api
      .hostConfig()
      .then((host) => {
        if (cancelled) return;
        const plugin = host.plugin;
        allowlist.current = normalizeOrigins(
          plugin?.bridge_origins?.length
            ? plugin.bridge_origins
            : plugin?.frame_ancestors ?? [],
        );
        // `document.referrer` is browser-set, so it may seed the reply origin
        // before the host sends its first message — but only if listed.
        const referrer = referrerOrigin(
          typeof document === "undefined" ? "" : document.referrer,
        );
        if (referrer && isAllowedOrigin(referrer, allowlist.current)) {
          hostOrigin.current = referrer;
          setOriginReady(true);
        }
        setConnected(true);
      })
      .catch(() => {
        if (!cancelled) {
          allowlist.current = [];
          setConnected(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [embedded]);

  const exchange = useCallback((assertion: string) => {
    if (authenticated.current || launching.current) return;
    launching.current = true;
    setRefusal(null);
    api
      .exchangeLaunch(assertion)
      .then(() => window.location.reload())
      .catch((problem: unknown) => {
        launching.current = false;
        setRefusal(refusalCode(problem));
      });
  }, []);

  // A launch that arrived while the initial /me was in flight runs now.
  useEffect(() => {
    if (loading) return;
    const assertion = pendingLaunch.current;
    pendingLaunch.current = null;
    if (assertion && !user) exchange(assertion);
  }, [loading, user, exchange]);

  // Inbound messages.
  useEffect(() => {
    if (!embedded) return;
    const onMessage = (event: MessageEvent) => {
      const message = validateHostMessage(event.data);
      if (!message) {
        if (looksLikeHostMessage(event.data)) {
          reportRefused("message_refused", event.origin, "invalid_message");
        }
        return;
      }
      if (!isAllowedOrigin(event.origin, allowlist.current)) {
        reportRefused("origin_rejected", event.origin, "origin_not_allowed");
        return;
      }
      const origin = parseOrigin(event.origin);
      if (origin) {
        hostOrigin.current = origin;
        setOriginReady(true);
      }
      switch (message.type) {
        case "alchemist:launch": {
          if (authenticated.current || launching.current) return;
          // The host posts on iframe load, which can race the initial /me.
          // Queue until AuthProvider has resolved, then exchange once.
          if (authLoading.current) {
            pendingLaunch.current = message.assertion;
            return;
          }
          exchange(message.assertion);
          return;
        }
        case "alchemist:theme": {
          for (const [name, value] of Object.entries(
            themeVariables(message.theme),
          )) {
            document.documentElement.style.setProperty(name, value);
          }
          return;
        }
        case "alchemist:locale": {
          setLocale(message.locale);
          return;
        }
        default:
          // resize/close/open are plugin-to-host; never acted on inbound.
          return;
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [embedded, reportRefused, setLocale]);

  // Resize: report the rendered height, clamped, only to the verified origin.
  useEffect(() => {
    if (!embedded || typeof ResizeObserver === "undefined") return;
    let frame = 0;
    const post = () => {
      frame = 0;
      const origin = hostOrigin.current;
      if (!origin) return;
      const height = clampHeight(document.documentElement.scrollHeight);
      window.parent.postMessage({ type: "alchemist:resize", height }, origin);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(post);
    };
    const observer = new ResizeObserver(schedule);
    observer.observe(document.documentElement);
    window.addEventListener("resize", schedule);
    schedule();
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", schedule);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [embedded, connected, originReady]);

  const close = useCallback(() => {
    const origin = hostOrigin.current;
    if (!origin) return;
    window.parent.postMessage({ type: "alchemist:close" }, origin);
  }, []);

  const open = useCallback((path: string) => {
    const origin = hostOrigin.current;
    const safe = validateInternalPath(path);
    if (!origin || !safe) return;
    window.parent.postMessage({ type: "alchemist:open", path: safe }, origin);
  }, []);

  const value = useMemo<HostBridgeValue>(
    () => ({ embedded, connected, close, open }),
    [embedded, connected, close, open],
  );

  return (
    <HostBridgeContext.Provider value={value}>
      {embedded && refusal ? (
        <div className="alan-host-refusal" role="alert" data-testid="alan-host-refusal">
          <strong>{t("hostLaunchRefused", { code: refusal })}</strong>
          <span>{t("hostLaunchRefusedDetail")}</span>
        </div>
      ) : null}
      {children}
    </HostBridgeContext.Provider>
  );
}
