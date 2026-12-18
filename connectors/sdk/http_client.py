"""Connector SDK HTTP client with timeouts, retries and secret redaction."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Protocol

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_SECRET_HEADERS = frozenset({"authorization", "x-api-key", "api-key", "cookie", "set-cookie"})


class HttpClientError(Exception):
    """Typed connector transport failure with redacted diagnostics."""

    def __init__(self, message: str, *, code: str = "HTTP_CLIENT_ERROR", status: Optional[int] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Optional[Mapping[str, Any]],
        body: Optional[bytes],
        timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]: ...


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {
        key: ("<redacted>" if key.lower() in _SECRET_HEADERS else value)
        for key, value in headers.items()
    }


@dataclass(frozen=True)
class HeaderAuth:
    header_name: str
    secret: str

    def __repr__(self) -> str:  # never leak the secret in logs/repr
        return f"HeaderAuth(header_name={self.header_name!r}, secret=<redacted>)"

    def apply(self, headers: Mapping[str, str]) -> dict[str, str]:
        merged = dict(headers)
        merged[self.header_name] = self.secret
        return merged


@dataclass(frozen=True)
class BearerAuth:
    token: str

    def __repr__(self) -> str:
        return "BearerAuth(token=<redacted>)"

    def apply(self, headers: Mapping[str, str]) -> dict[str, str]:
        merged = dict(headers)
        merged["authorization"] = f"Bearer {self.token}"
        return merged


class UrllibTransport:
    """Stdlib outbound HTTP transport; always sets a finite timeout."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Optional[Mapping[str, Any]],
        body: Optional[bytes],
        timeout: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        if params:
            query = urllib.parse.urlencode(params, doseq=True)
            url = f"{url}?{query}" if "?" not in url else f"{url}&{query}"
        req = urllib.request.Request(
            url,
            data=body,
            headers=dict(headers),
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return int(response.status), dict(response.headers.items()), response.read()
        except urllib.error.HTTPError as exc:
            return int(exc.code), dict(exc.headers.items()), exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HttpClientError("connector request failed", code="TRANSPORT_ERROR") from exc


class SdkHttpClient:
    """Bounded-retry JSON client for connector adapters."""

    def __init__(
        self,
        *,
        transport: Transport,
        base_url: str,
        auth: Optional[BearerAuth | HeaderAuth] = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        backoff_base: float = 0.2,
        max_backoff: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        default_headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        if not base_url.startswith("https://") and not base_url.startswith("http://127.0.0.1"):
            raise HttpClientError("connector base_url must be https", code="CONFIG_ERROR")
        if timeout <= 0 or max_retries < 0 or backoff_base < 0:
            raise HttpClientError("invalid timeout or retry settings", code="CONFIG_ERROR")
        self._transport = transport
        self._base_url = base_url.rstrip("/")
        self._auth = auth
        self._timeout = float(timeout)
        self._max_retries = int(max_retries)
        self._backoff_base = float(backoff_base)
        self._max_backoff = float(max_backoff)
        self._sleep = sleep
        self._headers = dict(default_headers or {})

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            raise HttpClientError("absolute URLs are not allowed", code="INVALID_URL")
        return f"{self._base_url}/{path.lstrip('/')}"

    def request_json(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        body: Optional[Any] = None,
    ) -> Any:
        url = self._url(path)
        headers = dict(self._headers)
        headers.setdefault("accept", "application/json")
        payload: Optional[bytes] = None
        if body is not None:
            payload = json.dumps(body, sort_keys=True).encode("utf-8")
            headers["content-type"] = "application/json"
        if self._auth is not None:
            headers = self._auth.apply(headers)
        last_error: Optional[HttpClientError] = None
        for attempt in range(self._max_retries + 1):
            try:
                status, response_headers, raw = self._transport.request(
                    method.upper(),
                    url,
                    headers=headers,
                    params=params,
                    body=payload,
                    timeout=self._timeout,
                )
            except HttpClientError as exc:
                last_error = exc
                if attempt < self._max_retries:
                    self._sleep(min(self._max_backoff, self._backoff_base * (2**attempt)))
                    continue
                raise
            if status in RETRYABLE_STATUS and attempt < self._max_retries:
                self._sleep(min(self._max_backoff, self._backoff_base * (2**attempt)))
                continue
            if status >= 400:
                raise HttpClientError(
                    f"connector request failed with status {status}",
                    code="HTTP_STATUS_ERROR",
                    status=status,
                )
            if not raw:
                return None
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HttpClientError("connector returned invalid JSON", code="INVALID_JSON") from exc
        raise last_error or HttpClientError("connector request failed", code="TRANSPORT_ERROR")

    def paginate(
        self,
        path: str,
        *,
        items_key: str = "items",
        next_key: str = "next_cursor",
        cursor_param: str = "cursor",
        allow_missing_items: bool = False,
        params: Optional[Mapping[str, Any]] = None,
        max_pages: int = 50,
        max_items: Optional[int] = None,
    ) -> tuple[Any, ...]:
        if max_pages < 1:
            raise HttpClientError("max_pages must be >= 1", code="CONFIG_ERROR")
        if max_items is not None and max_items < 1:
            raise HttpClientError("max_items must be >= 1", code="CONFIG_ERROR")
        cursor: Optional[str] = None
        seen: set[str] = set()
        items: list[Any] = []
        for _page in range(min(max_pages, 1000)):
            page_params = dict(params or {})
            if cursor is not None:
                page_params[cursor_param] = cursor
            data = self.request_json("GET", path, params=page_params)
            if not isinstance(data, Mapping) or (
                items_key not in data and not allow_missing_items
            ):
                raise HttpClientError("paginated response missing items", code="INVALID_RESPONSE")
            items.extend((data.get(items_key) if isinstance(data, Mapping) else None) or ())
            if max_items is not None and len(items) >= max_items:
                return tuple(items)
            cursor = data.get(next_key) if isinstance(data, Mapping) else None
            if not cursor:
                return tuple(items)
            if cursor in seen:
                raise HttpClientError("pagination cursor repeated", code="PAGINATION_LOOP")
            seen.add(cursor)
        raise HttpClientError("pagination exceeded max_pages", code="PAGINATION_LIMIT")
