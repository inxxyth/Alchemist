"""DB-backed policy-pack resolution + sandbox external-LLM blocking.

Postgres-backed (the session ``conftest`` applies ``schema.sql``).  Every
school here is a throwaway uuid-suffixed tenant seeded directly in
``schools`` and deleted afterwards.  The LLM transport is faked at
``urllib.request.urlopen`` — the same boundary ``test_pii_llm.py`` uses —
so a sandbox refusal must show *zero* recorded calls.

Covers:
* ``schools.policy_pack`` resolves with no env map and no restart, both as
  a ``pack_id`` (``msoe-uae-reference``, what the provisioner stores) and
  as a pack directory path;
* explicit ``MSOE_POLICY_PACK_MAP`` still wins over the DB record;
* unknown school -> env/default fallback (``None`` for a named school);
* 60s DB-pack cache (counted queries, injectable clock) and expiry;
* DB down (``pg_connect`` raising) -> fail-safe fall-through, no escape;
* ``pii_guard.school_is_sandbox``: true/false/missing/DB-down, 30s cache;
* sandbox tenant: ``chat`` raises the typed transport refusal with zero
  network, ``chat_json`` returns the caller fallback exactly like
  ``MSOE_LLM_EXTERNAL=off``; non-sandbox proceeds to the mocked transport;
  ``school_id=None`` never touches the sandbox DB lookup.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from pathlib import Path

import pytest

import db_config
import llm_client
import pii_guard
import policy_pack

ROOT = Path(__file__).resolve().parent
_REAL_PG_CONNECT = db_config.pg_connect


def _new_school(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"[:64]


def _seed_school(school_id: str, *, pack: str | None = None,
                 sandbox: bool = False) -> None:
    conn = _REAL_PG_CONNECT(owner=True, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO schools (school_id, name, timezone, "
                "policy_pack, sandbox) VALUES (%s, %s, 'Asia/Dubai', %s, %s) "
                "ON CONFLICT (school_id) DO UPDATE SET "
                "policy_pack = EXCLUDED.policy_pack, "
                "sandbox = EXCLUDED.sandbox",
                (school_id, "Policy/Sandbox synthetic school", pack, sandbox),
            )
        conn.commit()
    finally:
        conn.close()


def _delete_school(school_id: str) -> None:
    conn = _REAL_PG_CONNECT(owner=True, connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM schools WHERE school_id=%s", (school_id,))
        conn.commit()
    finally:
        conn.close()


def _clear_caches() -> None:
    policy_pack.clear_school_pack_registry()
    # Defensive: the helpers under test own private caches; clear them via
    # their public clearers when present so no state leaks between tests.
    clear_sandbox = getattr(pii_guard, "clear_sandbox_cache", None)
    if callable(clear_sandbox):
        clear_sandbox()
    clear_db_pack = getattr(policy_pack, "clear_db_pack_cache", None)
    if callable(clear_db_pack):
        clear_db_pack()


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.delenv("MSOE_POLICY_PACK_MAP", raising=False)
    _clear_caches()
    yield
    _clear_caches()


def _make_tmp_pack(tmp_path: Path) -> Path:
    """A minimal valid pack dir (mirrors the probe pack in test_policy_pack)."""
    pack = tmp_path / "tmp_pack"
    pack.mkdir()
    (pack / "governing.md").write_text(
        "# Synthetic Governing Code\n\n"
        "**Document Reference:** SYNTH-01\n\n"
        "## 1. Purpose\nSynthetic purpose clause.\n",
        encoding="utf-8",
    )
    (pack / "pack.config.yml").write_text(
        "schema_version: 1\n"
        "pack_id: 'synthetic-tmp-pack'\n"
        "DEPARTMENTS:\n"
        "  - {name: 'Probe', full_name: 'Probe Regulator', jurisdiction: 'SYNTHETIC'}\n"
        "POLICY_DEPT_RULES:\n"
        "  - {match: 'Synthetic', dept: 'Probe'}\n"
        "RISK_POLICY_MAP:\n"
        "  VACCINATION_EXPIRED:\n"
        "    policy_file: 'governing'\n"
        "    clause_keyword: 'Purpose'\n",
        encoding="utf-8",
    )
    return pack


# ---------------------------------------------------------------------------
# Task 1 — DB policy-pack resolution
# ---------------------------------------------------------------------------

def test_db_policy_pack_id_resolves_without_env_map(monkeypatch):
    sid = _new_school("polpackid")
    try:
        _seed_school(sid, pack="msoe-uae-reference")
        _clear_caches()
        monkeypatch.delenv("MSOE_POLICY_PACK_MAP", raising=False)

        resolved = policy_pack.pack_dir_for_school(sid)

        assert resolved is not None
        assert Path(resolved).resolve() == (ROOT / "policy_vault").resolve()
        assert policy_pack.load_pack_config(resolved).pack_id == (
            "msoe-uae-reference")
    finally:
        _delete_school(sid)


def test_db_policy_pack_dir_path_resolves(tmp_path):
    sid = _new_school("polpackpath")
    pack = _make_tmp_pack(tmp_path)
    try:
        _seed_school(sid, pack=str(pack))
        _clear_caches()

        assert policy_pack.pack_dir_for_school(sid) == pack
    finally:
        _delete_school(sid)


def test_env_map_wins_over_db_record(tmp_path, monkeypatch):
    sid = _new_school("polpackenv")
    pack = _make_tmp_pack(tmp_path)
    try:
        _seed_school(sid, pack="msoe-uae-reference")
        _clear_caches()
        monkeypatch.setenv(
            "MSOE_POLICY_PACK_MAP", json.dumps({sid: str(pack)}))

        assert policy_pack.pack_dir_for_school(sid) == pack
    finally:
        _delete_school(sid)


def test_unknown_school_falls_through(monkeypatch):
    sid = _new_school("polpackunknown")  # never seeded
    monkeypatch.delenv("MSOE_POLICY_PACK_MAP", raising=False)
    _clear_caches()
    assert policy_pack.pack_dir_for_school(sid) is None


def test_db_pack_cache_ttl(monkeypatch):
    sid = _new_school("polpackcache")
    try:
        _seed_school(sid, pack="msoe-uae-reference")
        _clear_caches()
        monkeypatch.delenv("MSOE_POLICY_PACK_MAP", raising=False)

        calls = {"count": 0}

        def counting_pg_connect(*args, **kwargs):
            calls["count"] += 1
            return _REAL_PG_CONNECT(*args, **kwargs)

        monkeypatch.setattr(db_config, "pg_connect", counting_pg_connect)
        now = {"t": 1000.0}
        monkeypatch.setattr(
            policy_pack, "_db_pack_clock", lambda: now["t"], raising=False)

        first = policy_pack.pack_dir_for_school(sid)
        second = policy_pack.pack_dir_for_school(sid)
        assert first is not None and second == first
        assert calls["count"] == 1, "second resolve within TTL must not requery"

        now["t"] += 61.0
        third = policy_pack.pack_dir_for_school(sid)
        assert third == first
        assert calls["count"] == 2, "resolve after TTL expiry must requery"
    finally:
        _delete_school(sid)


def test_db_down_falls_through_to_env_without_raising(tmp_path, monkeypatch):
    sid = _new_school("polpackdown")
    pack = _make_tmp_pack(tmp_path)

    def boom(*_args, **_kwargs):
        raise RuntimeError("postgres is down (simulated)")

    monkeypatch.setattr(db_config, "pg_connect", boom)
    monkeypatch.setattr(policy_pack, "pg_connect", boom, raising=False)
    _clear_caches()
    monkeypatch.delenv("MSOE_POLICY_PACK_MAP", raising=False)

    # Named unknown school: no DB record reachable -> earlier semantics (None).
    assert policy_pack.pack_dir_for_school(sid) is None
    # 'default' school: DB error falls through to MSOE_POLICY_PACK.
    monkeypatch.setenv("MSOE_POLICY_PACK", str(pack))
    assert policy_pack.pack_dir_for_school("default") == pack


# ---------------------------------------------------------------------------
# Task 2 — sandbox helper + LLM guard
# ---------------------------------------------------------------------------

def test_school_is_sandbox_true_false_missing():
    sid = _new_school("sbhelper")
    try:
        _seed_school(sid, sandbox=True)
        _clear_caches()
        assert pii_guard.school_is_sandbox(sid) is True

        _seed_school(sid, sandbox=False)
        _clear_caches()
        assert pii_guard.school_is_sandbox(sid) is False

        _clear_caches()
        assert pii_guard.school_is_sandbox(_new_school("sbmissing")) is False
        assert pii_guard.school_is_sandbox(None) is False
        assert pii_guard.school_is_sandbox("") is False
    finally:
        _delete_school(sid)


def test_school_is_sandbox_cache_ttl_and_db_down(monkeypatch):
    sid = _new_school("sbcache")
    try:
        _seed_school(sid, sandbox=True)
        _clear_caches()

        calls = {"count": 0}

        def counting_pg_connect(*args, **kwargs):
            calls["count"] += 1
            return _REAL_PG_CONNECT(*args, **kwargs)

        monkeypatch.setattr(db_config, "pg_connect", counting_pg_connect)
        now = {"t": 2000.0}
        monkeypatch.setattr(
            pii_guard, "_sandbox_clock", lambda: now["t"], raising=False)

        assert pii_guard.school_is_sandbox(sid) is True
        assert pii_guard.school_is_sandbox(sid) is True
        assert calls["count"] == 1, "second sandbox read within TTL is cached"

        now["t"] += 31.0
        assert pii_guard.school_is_sandbox(sid) is True
        assert calls["count"] == 2, "sandbox read after TTL expiry requeries"
    finally:
        _delete_school(sid)


def test_school_is_sandbox_db_down_is_false_not_raise(monkeypatch):
    sid = _new_school("sbdown")  # never seeded; DB simulated down anyway

    def boom(*_args, **_kwargs):
        raise RuntimeError("postgres is down (simulated)")

    monkeypatch.setattr(db_config, "pg_connect", boom)
    monkeypatch.setattr(pii_guard, "pg_connect", boom, raising=False)
    _clear_caches()

    assert pii_guard.school_is_sandbox(sid) is False


class _FakeResponse:
    headers: dict[str, str] = {}

    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def _client(monkeypatch) -> llm_client.LLMClient:
    monkeypatch.setenv("MSOE_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setenv("OPENROUTER_MODEL", "nvidia/nemotron-3.5-lightning:free")
    monkeypatch.setenv(
        "OPENROUTER_FALLBACK_MODEL", "nvidia/nemotron-3.5-lightning:free")
    monkeypatch.setenv("MSOE_LLM_EXTERNAL", "on")
    # Roster scrub is not under test here; keep it hermetic and empty.
    monkeypatch.setattr(
        pii_guard, "_load_known_student_names", lambda school_id: set())
    return llm_client.LLMClient()


def _capture(monkeypatch, content: str = "mocked-model-text") -> dict:
    captured: dict = {"calls": 0}

    def fake_urlopen(request, timeout=None):
        captured["calls"] += 1
        captured["body"] = json.loads(request.data.decode())
        return _FakeResponse(json.dumps({
            "id": "gen-sandbox-test",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "choices": [{
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
        }).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return captured


def test_sandbox_school_chat_raises_typed_with_zero_network(monkeypatch):
    sid = _new_school("sbchat")
    try:
        _seed_school(sid, sandbox=True)
        _clear_caches()
        client = _client(monkeypatch)
        captured = _capture(monkeypatch)

        with pytest.raises(llm_client.LLMTransportError) as excinfo:
            client.chat("system", "hello", school_id=sid)

        assert "sandbox tenant: external model calls are disabled" in (
            str(excinfo.value))
        assert captured["calls"] == 0
    finally:
        _delete_school(sid)


def test_sandbox_school_chat_json_returns_caller_fallback(monkeypatch):
    sid = _new_school("sbjson")
    try:
        _seed_school(sid, sandbox=True)
        _clear_caches()
        client = _client(monkeypatch)
        captured = _capture(monkeypatch, content='{"intent": "model"}')
        fallback = {"intent": "fallback", "language": "en"}

        result = client.chat_json(
            "system", "user",
            required_keys=("intent", "language"),
            fallback_fn=lambda: dict(fallback),
            school_id=sid,
        )

        assert result == fallback
        assert captured["calls"] == 0

        # raise_on_error stays typed (transport), exactly the offline shape.
        with pytest.raises(llm_client.LLMTransportError):
            client.chat_json(
                "system", "user",
                required_keys=("intent", "language"),
                fallback_fn=lambda: dict(fallback),
                raise_on_error=True,
                school_id=sid,
            )
        assert captured["calls"] == 0
    finally:
        _delete_school(sid)


def test_non_sandbox_school_chat_proceeds_to_mocked_transport(monkeypatch):
    sid = _new_school("sblive")
    try:
        _seed_school(sid, sandbox=False)
        _clear_caches()
        client = _client(monkeypatch)
        captured = _capture(monkeypatch, content="mocked-model-text")

        result = client.chat("system", "hello", school_id=sid)

        assert result["content"] == "mocked-model-text"
        assert captured["calls"] == 1
    finally:
        _delete_school(sid)


def test_no_school_id_skips_sandbox_db_lookup(monkeypatch):
    client = _client(monkeypatch)
    captured = _capture(monkeypatch, content="mocked-model-text")

    def boom(*_args, **_kwargs):
        raise RuntimeError("pg_connect must not be called without a school_id")

    monkeypatch.setattr(db_config, "pg_connect", boom)
    monkeypatch.setattr(pii_guard, "pg_connect", boom, raising=False)
    _clear_caches()

    result = client.chat("system", "hello")  # no school_id at all

    assert result["content"] == "mocked-model-text"
    assert captured["calls"] == 1
