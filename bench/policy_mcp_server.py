#!/usr/bin/env python3
"""Live UAE education Policy MCP server (stdlib HTTP).

Fetches the official MoE/KHDA/ADEK/SPEA source pages live, extracts text and
serves the Policy MCP client contract at GET /policies/{document_id}. Never
returns canned policy content; upstream failures return 503/404 honestly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from domain_engines.knowledge.policy_catalog import POLICY_SOURCES, catalog_entries

HOST = os.environ.get("MSOE_POLICY_MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MSOE_POLICY_MCP_PORT", "8091"))
TOKEN = os.environ.get("MSOE_POLICY_MCP_TOKEN", "")
USER_AGENT = "AlanPolicyMCP/1.0 (+school policy grounding; live official sources)"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._in_title = False
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        name = tag.lower()
        attr = {str(k).lower(): str(v) for k, v in attrs}
        if name in ("script", "style", "noscript", "svg"):
            self._skip += 1
        elif name == "title":
            self._in_title = True
        elif name == "meta":
            key = (attr.get("property") or attr.get("name") or "").lower()
            if key and attr.get("content"):
                self.meta[key] = attr["content"]
        elif name in ("p", "li", "h1", "h2", "h3", "h4", "br", "tr", "div", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1
        elif name == "title":
            self._in_title = False
        elif name in ("p", "li", "h1", "h2", "h3", "h4", "tr", "section"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self.title_parts.append(text)
        else:
            self.parts.append(text + " ")


def _extract_text(body: bytes, content_type: str, suffix: str) -> tuple[str, dict[str, str]]:
    if "pdf" in content_type.lower() or suffix.lower() == ".pdf":
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", "-", "-"],
                input=body,
                capture_output=True,
                timeout=25,
                check=False,
            )
            text = proc.stdout.decode("utf-8", "ignore") if proc.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            text = ""
        if not text.strip():
            raise ValueError("PDF text extraction unavailable")
        return text, {}
    html = body.decode("utf-8", "ignore")
    parser = _TextExtractor()
    parser.feed(html)
    text = "\n".join(
        line.strip()
        for line in "".join(parser.parts).splitlines()
        if line.strip()
    )
    meta = dict(parser.meta)
    if parser.title_parts:
        meta.setdefault("page_title", " ".join(parser.title_parts))
    return text, meta


def _effective_date(meta: dict[str, str], last_modified: str | None, now: datetime) -> str:
    for key in (
        "article:modified_time",
        "article:published_time",
        "date",
        "dcterms.modified",
        "last-modified",
    ):
        match = re.search(r"\d{4}-\d{2}-\d{2}", meta.get(key, ""))
        if match:
            return match.group(0)
    if last_modified:
        match = re.search(r"\d{4}-\d{2}-\d{2}", last_modified)
        if match:
            return match.group(0)
    return now.date().isoformat()


def _fetch_policy(document_id: str) -> dict[str, Any] | None:
    entry = POLICY_SOURCES.get(document_id)
    if entry is None:
        return None
    request = urllib.request.Request(
        entry["url"], headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
    )
    with urllib.request.urlopen(request, timeout=25) as response:
        body = response.read(4_000_000)
        content_type = response.headers.get("Content-Type", "")
        last_modified = response.headers.get("Last-Modified")
        final_url = response.geturl()
    suffix = final_url.rsplit(".", 1)[-1].lower() if "." in final_url else ""
    text, meta = _extract_text(body, content_type, suffix)
    if len(text.strip()) < 120:
        raise ValueError("upstream policy page produced insufficient readable text")
    now = datetime.now(timezone.utc)
    title = meta.get("page_title") or entry["title"]
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    paragraphs = [part.strip() for part in text.splitlines() if len(part.strip()) >= 40]
    if not paragraphs:
        paragraphs = [text.strip()[:4000]]
    clauses = [
        {
            "clause_id": f"clause-{idx}",
            "heading": " ".join(paragraph.split()[:8])[:120],
            "text": paragraph[:2000],
        }
        for idx, paragraph in enumerate(paragraphs[:80], start=1)
    ]
    return {
        "document_id": document_id,
        "title": title[:240],
        "source": entry["url"],
        "resolved_url": final_url,
        "authority": entry["authority"],
        "revision": f"live-{content_hash[:12]}",
        "effective_date": _effective_date(meta, last_modified, now),
        "content_hash": content_hash,
        "content": text[:120000],
        "clauses": clauses,
        "fetched_at": now.isoformat(),
    }


class _Handler(BaseHTTPRequestHandler):
    server_version = "AlanPolicyMCP/1.0"

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        if not TOKEN:
            return True
        supplied = self.headers.get("Authorization", "")
        return supplied == f"Bearer {TOKEN}"

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._json(200, {"status": "ok", "service": "alan-policy-mcp", "live": True})
            return
        if path == "/policies":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {"policies": catalog_entries()})
            return
        prefix = "/policies/"
        if path.startswith(prefix):
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            document_id = path[len(prefix):].strip("/")
            try:
                document = _fetch_policy(document_id)
            except ValueError as exc:
                self._json(502, {"error": f"policy_source_unreadable: {exc}"})
                return
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                self._json(503, {"error": f"policy_source_unavailable: {type(exc).__name__}"})
                return
            if document is None:
                self._json(404, {"error": "policy_not_found"})
                return
            self._json(200, document)
            return
        self._json(404, {"error": "not_found"})

    def log_message(self, fmt: str, *args: Any) -> None:
        # Path/status only; never log auth headers or query secrets.
        sys.stderr.write("policy-mcp: " + (fmt % args) + "\n")


def main() -> int:
    server = ThreadingHTTPServer((HOST, PORT), _Handler)
    print(f"Policy MCP listening on http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
