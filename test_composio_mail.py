"""Tests for the Composio MCP email transport and the approval guard.

No network, no database. The MCP endpoint is simulated with a scripted opener
so the JSON-RPC framing, session header, SSE parsing and error mapping are all
pinned without credentials.
"""

from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

import composio_mcp
import mail_transport
from approval_preflight import build_readiness


class FakeResponse:
    def __init__(self, body="", headers=None):
        self._body = body.encode("utf-8") if isinstance(body, str) else body
        self.headers = headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def scripted_opener(responses):
    calls = []

    def opener(request, timeout=None):
        calls.append({
            "url": request.full_url,
            "headers": {str(k).lower(): str(v)
                        for k, v in dict(request.header_items()).items()},
            "body": json.loads(request.data.decode("utf-8"))
                    if request.data else {},
            "timeout": timeout,
        })
        return responses.pop(0)

    return opener, calls


def _result(payload, request_id=2):
    return json.dumps({
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload)}],
        },
    })


class McpCallTest(unittest.TestCase):
    def setUp(self):
        composio_mcp.reset_session_cache()

    def test_call_tool_initializes_then_calls_with_session_header(self):
        opener, calls = scripted_opener([
            FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1,
                                     "result": {"protocolVersion": "2025-06-18"}}),
                         {"Content-Type": "application/json",
                          "Mcp-Session-Id": "sess-1"}),
            FakeResponse("", {}),
            FakeResponse(_result({"successful": True,
                                  "data": {"id": "msg-1"}}),
                         {"Content-Type": "application/json"}),
        ])
        session = {"url": "https://mcp.example.test/session",
                   "headers": {"x-api-key": "secret"}}
        payload = composio_mcp.call_tool(
            "GMAIL_SEND_EMAIL", {"recipient_email": "p@example.test"},
            session=session, opener=opener)

        self.assertEqual(payload["data"]["id"], "msg-1")
        self.assertEqual([c["body"]["method"] for c in calls],
                         ["initialize", "notifications/initialized", "tools/call"])
        self.assertEqual(calls[0]["headers"]["x-api-key"], "secret")
        self.assertEqual(calls[2]["headers"]["mcp-session-id"], "sess-1")
        self.assertEqual(calls[2]["body"]["params"]["name"], "GMAIL_SEND_EMAIL")

    def test_sse_response_is_decoded(self):
        sse = ('event: message\n'
               'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n')
        opener, _calls = scripted_opener([
            FakeResponse(sse, {"Content-Type": "text/event-stream"}),
            FakeResponse("", {}),
            FakeResponse('data: ' + _result({"sent": True}) + '\n\n',
                         {"Content-Type": "text/event-stream"}),
        ])
        payload = composio_mcp.call_tool(
            "GMAIL_SEND_EMAIL", {},
            session={"url": "https://mcp.example.test/s", "headers": {}},
            opener=opener)
        self.assertTrue(payload["sent"])

    def test_tool_error_raises(self):
        opener, _calls = scripted_opener([
            FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}),
                         {"Content-Type": "application/json"}),
            FakeResponse("", {}),
            FakeResponse(json.dumps({
                "jsonrpc": "2.0", "id": 2,
                "result": {"isError": True,
                           "content": [{"type": "text", "text": "nope"}]},
            }), {"Content-Type": "application/json"}),
        ])
        with self.assertRaises(composio_mcp.McpProtocolError):
            composio_mcp.call_tool(
                "GMAIL_SEND_EMAIL", {},
                session={"url": "https://mcp.example.test/s", "headers": {}},
                opener=opener)

    def test_http_error_is_wrapped_without_leaking_headers(self):
        import io
        import urllib.error

        def opener(request, timeout=None):
            raise urllib.error.HTTPError(
                request.full_url, 401, "Unauthorized", {},
                io.BytesIO(b'{"error":"bad key"}'))

        with self.assertRaises(composio_mcp.ComposioError) as ctx:
            composio_mcp.call_tool(
                "GMAIL_SEND_EMAIL", {},
                session={"url": "https://mcp.example.test/s",
                         "headers": {"x-api-key": "super-secret"}},
                opener=opener)
        self.assertNotIn("super-secret", str(ctx.exception))
        self.assertNotIn("bad key", str(ctx.exception))

    def test_send_email_maps_the_gmail_tool_arguments(self):
        opener, calls = scripted_opener([
            FakeResponse(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}),
                         {"Content-Type": "application/json"}),
            FakeResponse("", {}),
            FakeResponse(_result({"successful": True,
                                  "data": {"messageId": "18c5f5d1"}}),
                         {"Content-Type": "application/json"}),
        ])
        result = composio_mcp.send_email(
            {"to": "parent@example.test", "subject": "Attendance",
             "body": "Your child was absent."},
            session={"url": "https://mcp.example.test/s",
                     "headers": {"x-api-key": "k"}},
            opener=opener)
        args = calls[2]["body"]["params"]["arguments"]
        self.assertEqual(args["recipient_email"], "parent@example.test")
        self.assertEqual(args["subject"], "Attendance")
        self.assertFalse(args["is_html"])
        self.assertEqual(result["message_id"], "18c5f5d1")
        self.assertEqual(result["provider"], "composio")


class SessionCreationTest(unittest.TestCase):
    def setUp(self):
        composio_mcp.reset_session_cache()

    def test_creates_a_gmail_scoped_session_from_api_key(self):
        opener, calls = scripted_opener([
            FakeResponse(json.dumps({
                "mcp": {"url": "https://mcp.example.test/session",
                        "headers": {"x-api-key": "key-123"}},
            }), {"Content-Type": "application/json"}),
        ])
        env = {"COMPOSIO_API_KEY": "key-123"}
        with patch.dict(os.environ, env, clear=True):
            session = composio_mcp.session_config(opener=opener, use_cache=False)
        self.assertEqual(session["url"], "https://mcp.example.test/session")
        self.assertEqual(session["headers"]["x-api-key"], "key-123")
        body = calls[0]["body"]
        self.assertEqual(body["tools"]["gmail"]["enable"], ["GMAIL_SEND_EMAIL"])
        self.assertEqual(calls[0]["headers"]["x-api-key"], "key-123")

    def test_requires_a_url_or_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(composio_mcp.ComposioNotConfigured):
                composio_mcp.session_config(use_cache=False)


class MailTransportTest(unittest.TestCase):
    class FakeHost:
        def __init__(self):
            self.calls = []

        def write_message(self, payload, *, idempotency_key):
            self.calls.append((payload, idempotency_key))
            return {"table": "gibbonMessenger", "message_id": "m-1"}

        def target(self, action):
            return "gibbonMessenger"

    def test_refuses_an_email_without_an_approval_id(self):
        with self.assertRaises(mail_transport.UnapprovedSend):
            mail_transport.deliver({"to": "p@example.test"},
                                   approval_id="", host_adapter=self.FakeHost())

    def test_host_provider_uses_the_adapter_and_approval_key(self):
        host = self.FakeHost()
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "host"}, clear=False):
            result = mail_transport.deliver(
                {"to": "p@example.test", "body": "hi"},
                approval_id="ACT-00007", host_adapter=host)
        self.assertEqual(result["message_id"], "m-1")
        self.assertEqual(host.calls[0][1], "ACT-00007")

    def test_composio_provider_routes_to_gmail(self):
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "composio"},
                        clear=False), \
             patch("mail_transport.composio_mcp.send_email",
                   return_value={"table": "composioGmail",
                                 "message_id": "g-1"}) as send:
            result = mail_transport.deliver(
                {"to": "p@example.test", "body": "hi"},
                approval_id="ACT-00008", host_adapter=self.FakeHost())
        self.assertEqual(result["message_id"], "g-1")
        send.assert_called_once()

    def test_target_label_follows_the_provider(self):
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "composio"},
                        clear=False):
            self.assertEqual(mail_transport.target(self.FakeHost()),
                             "composioGmail")
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "host"}, clear=False):
            self.assertEqual(mail_transport.target(self.FakeHost()),
                             "gibbonMessenger")

    def test_unknown_provider_is_reported_not_silently_used(self):
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "sendgrid"},
                        clear=False):
            self.assertEqual(mail_transport.status()["provider"], "invalid")
            with self.assertRaises(mail_transport.EmailTransportError):
                mail_transport.provider()


class EmailPreflightTest(unittest.TestCase):
    def _readiness(self, payload):
        class Adapter:
            def target(self, action):
                return "gibbonMessenger"

            def preflight(self, action, payload):
                return {"checks": [], "context": {}}

        class Outbox:
            def get_by_key(self, key):
                return None

        return build_readiness(
            {"action_id": "ACT-1", "action": "SEND_PARENT_NOTIFICATION",
             "payload": payload}, Adapter(), Outbox())

    def test_composio_selected_without_credentials_blocks_approval(self):
        payload = {"to": "p@example.test", "body": "hi", "channel": "email",
                   "priority": "ROUTINE_DIGEST"}
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "composio"},
                        clear=True), \
             patch("approval_preflight.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_gst": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            result = self._readiness(payload)
        self.assertFalse(result["ready"])
        self.assertIn("EMAIL_TRANSPORT_CONFIGURED",
                      [c["code"] for c in result["blockers"]])

    def test_host_transport_is_configured(self):
        payload = {"to": "p@example.test", "body": "hi", "channel": "email",
                   "priority": "ROUTINE_DIGEST"}
        with patch.dict(os.environ, {"MSOE_EMAIL_TRANSPORT": "host"}, clear=False), \
             patch("approval_preflight.curfew_guard.evaluate_curfew_window",
                   return_value={"allowed_now": True, "release_at_gst": None,
                                 "reason": "OPEN_WINDOW_OR_URGENT"}):
            result = self._readiness(payload)
        self.assertTrue(result["ready"])
        self.assertEqual(result["context"]["email_transport"]["provider"], "host")


if __name__ == "__main__":
    unittest.main()
