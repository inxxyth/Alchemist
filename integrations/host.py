"""Host adapter contract — the boundary between the SPA/API and one SIS host.

The API and ``web/`` only know this protocol.  Each host (Gibbon, a second
SIS, a synthetic fixture host) supplies launch-token verification, roster
reads, approved write-back methods, and its own theme.  Manifests name the
adapter and the environment variable holding its launch secret; they never
hold the secret itself.
"""

from __future__ import annotations

import importlib
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from auth_gibbon import ALL_PERMISSIONS
from connectors.base import CanonicalBatch
from connectors.manifest import ENV_NAME_RE, ManifestError, load_manifest
from integrations.host_roles import merged_role_map

HOST_ACTIONS = ("CREATE_LEAVE_REQUEST", "ASSIGN_SUBSTITUTE",
                "SEND_PARENT_NOTIFICATION", "SEND_FAMILY_DIGEST")
_ADAPTER_REGISTRY = {
    "gibbon": "integrations.gibbon.adapter.GibbonHostAdapter",
    "synthetic": "integrations.synthetic.SyntheticHostAdapter",
}
_PARAM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_PRIMARY_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_URL_RE = re.compile(r"^https?://[^\s]+$")
#: A bare web origin: scheme, host, optional port, no path, no wildcard.
_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(?::[0-9]{1,5})?$")


class HostAdapterError(ValueError):
    """The host configuration or adapter is invalid.

    ``code`` is a stable refusal the launch endpoint can return and audit
    (``BAD_SIGNATURE``, ``EXPIRED_ASSERTION``, ...).  It is never the token.
    """

    def __init__(self, message: str, *, code: str = "HOST_ERROR") -> None:
        super().__init__(message)
        self.code = code


@runtime_checkable
class HostAdapter(Protocol):
    """Everything the host-neutral API needs from one SIS integration."""

    name: str

    def launch_token(self, identity: dict[str, Any]) -> str:
        """Sign a launch assertion for ``identity`` (tests/tools/other hosts)."""

    def verify_launch_token(self, token: str) -> dict[str, Any]:
        """Verify + consume a launch assertion; return internal claims."""

    def read_roster(self, since: Optional[str] = None) -> CanonicalBatch:
        """Read canonical students/staff/attendance/fees/leave rows."""

    def write_leave(self, payload: dict[str, Any], *,
                    idempotency_key: str) -> dict[str, Any]:
        """Write one approved staff absence; replay-safe by key."""

    def write_coverage(self, payload: dict[str, Any], *,
                       idempotency_key: str) -> dict[str, Any]:
        """Write one approved coverage assignment; replay-safe by key."""

    def write_message(self, payload: dict[str, Any], *,
                      idempotency_key: str) -> dict[str, Any]:
        """Write one approved parent notification; replay-safe by key."""

    def theme(self) -> dict[str, Any]:
        """Host-specific visual tokens for the shared SPA."""

    # Session plumbing (still host-neutral; used by main.py).
    def issue_session(self, claims: dict[str, Any]) -> str:
        """Issue a short-lived browser session signed with the host secret."""

    def verify_session(self, token: str) -> dict[str, Any]:
        """Verify a browser session; raise HostAdapterError when invalid."""

    # Internal plumbing (still host-neutral; used by main.py).
    def signing_secret(self) -> str:
        """Resolve the launch/session HMAC secret from the configured env name."""

    def target(self, action: str) -> Optional[str]:
        """External table name for an approved action, or None if simulated."""

    def preflight(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Read-only readiness checks for an approval (never writes/sends)."""


@dataclass
class HostConfig:
    adapter: str = "gibbon"
    host_id: str = "gibbon"
    display_name: str = "Gibbon"
    base_url: str = ""
    launch_param: str = "gibbon"
    launch_secret_env: str = "MSOE_GIBBON_SHARED_SECRET"
    exchange_path: str = "/api/v1/auth/launch"
    role_map: dict[str, str] = field(default_factory=dict)
    theme: dict[str, Any] = field(default_factory=dict)
    branding: dict[str, Any] = field(default_factory=dict)
    policy_pack_path: str = ""
    manifest_path: str = ""
    # PLUGIN §2.1/§2.2: iframe launch and the extension fallback.
    plugin_embed_url: str = "/app/plugin"
    frame_ancestors: tuple[str, ...] = ()
    bridge_origins: tuple[str, ...] = ()
    plugin_fallback: str = "extension"
    raw: dict[str, Any] = field(default_factory=dict)

    def public_payload(self) -> dict[str, Any]:
        """Safe host settings for the SPA — never a secret name or value."""
        return {
            "adapter": self.adapter,
            "host_id": self.host_id,
            "display_name": self.display_name,
            "base_url": self.base_url,
            "launch": {
                "param": self.launch_param,
                "exchange_path": self.exchange_path,
            },
            "role_map": dict(self.role_map),
            "theme": dict(self.theme),
            "branding": dict(self.branding),
            "policy_pack": {"path": self.policy_pack_path},
            # Public on purpose: the browser needs the embed URL and the
            # postMessage allowlist, and CSP already advertises the ancestors.
            # Never the secret env name or value.
            "plugin": {
                "embed_url": self.plugin_embed_url,
                "frame_ancestors": list(self.frame_ancestors),
                "bridge_origins": list(self.bridge_origins),
                "fallback": self.plugin_fallback,
            },
        }


def _host_validation(data: dict[str, Any], source: str) -> list[str]:
    problems: list[str] = []

    def bad(message: str) -> None:
        problems.append(f"{source}: {message}")

    host = data.get("host", {})
    if host is None:
        host = {}
    if not isinstance(host, dict):
        return [f"{source}: host must be a mapping"]
    adapter = host.get("adapter", "gibbon")
    if not isinstance(adapter, str) or not adapter.strip():
        bad("host.adapter must be a non-empty string")
    display_name = host.get("display_name", "Gibbon")
    if not isinstance(display_name, str) or not display_name.strip():
        bad("host.display_name must be a non-empty string")
    base_url = host.get("base_url", "")
    if base_url and (not isinstance(base_url, str) or not _URL_RE.match(base_url)):
        bad("host.base_url must be an http(s) URL")
    launch = host.get("launch", {})
    if launch is None:
        launch = {}
    if not isinstance(launch, dict):
        bad("host.launch must be a mapping")
    else:
        param = launch.get("param", "launch")
        if not isinstance(param, str) or not _PARAM_RE.match(param):
            bad("host.launch.param must match [A-Za-z][A-Za-z0-9_-]*")
        secret_env = launch.get("secret_env", "")
        if not isinstance(secret_env, str) or not ENV_NAME_RE.match(secret_env):
            bad("host.launch.secret_env must be an env var name (A-Z0-9_)")
        exchange = launch.get("exchange_path", "/api/v1/auth/launch")
        if (not isinstance(exchange, str)
                or not exchange.startswith("/api/v1/")
                or ".." in exchange or " " in exchange):
            bad("host.launch.exchange_path must be an /api/v1/ path")
    role_map = host.get("role_map", {})
    if not isinstance(role_map, dict):
        bad("host.role_map must be a mapping")
    else:
        for source_role, internal in role_map.items():
            if not isinstance(internal, str) or not internal:
                bad(f"host.role_map['{source_role}'] must be a non-empty string")
    theme = host.get("theme", {})
    if not isinstance(theme, dict):
        bad("host.theme must be a mapping")
    elif theme.get("primary") and not _PRIMARY_RE.match(str(theme["primary"])):
        bad("host.theme.primary must be a #rrggbb colour")
    plugin = host.get("plugin", {})
    if plugin is None:
        plugin = {}
    if not isinstance(plugin, dict):
        bad("host.plugin must be a mapping")
    else:
        embed = plugin.get("embed_url", "/app/plugin")
        if (not isinstance(embed, str) or not embed.startswith("/")
                or ".." in embed or any(ch.isspace() for ch in embed)):
            bad("host.plugin.embed_url must be an absolute app path")
        fallback = plugin.get("fallback", "extension")
        if fallback not in {"extension", "none"}:
            bad("host.plugin.fallback must be 'extension' or 'none'")
        for key in ("frame_ancestors", "bridge_origins"):
            value = plugin.get(key, [])
            if value is None:
                continue
            if not isinstance(value, list):
                bad(f"host.plugin.{key} must be a list of origins")
                continue
            for origin in value:
                if not isinstance(origin, str) or not _ORIGIN_RE.match(origin):
                    bad(f"host.plugin.{key} entry must be a bare http(s) origin")
    return problems


def host_config_from_manifest(data: dict[str, Any], source: str = "<manifest>",
                              manifest_path: str = "") -> HostConfig:
    problems = _host_validation(data, source)
    if problems:
        raise HostAdapterError("; ".join(problems))
    host = data.get("host") or {}
    launch = host.get("launch") or {}
    branding = data.get("branding") or {}
    colors = branding.get("colors") if isinstance(branding, dict) else None
    theme = dict(host.get("theme") or {})
    if "primary" not in theme and isinstance(colors, dict) and colors.get("primary"):
        theme["primary"] = colors["primary"]
    pack = data.get("policy_pack") or {}
    plugin = host.get("plugin") or {}
    adapter = str(host.get("adapter", "gibbon"))
    host_id = str(host.get("id") or adapter)
    frame_ancestors = tuple(str(origin) for origin in
                            (plugin.get("frame_ancestors") or []))
    bridge_origins = tuple(str(origin) for origin in
                           (plugin.get("bridge_origins") or frame_ancestors))
    return HostConfig(
        adapter=adapter,
        host_id=host_id,
        display_name=str(host.get("display_name", "Gibbon")),
        base_url=str(host.get("base_url") or ""),
        launch_param=str(launch.get("param", "launch")),
        launch_secret_env=str(launch.get("secret_env", "")),
        exchange_path=str(launch.get("exchange_path", "/api/v1/auth/launch")),
        role_map=merged_role_map(host_id, host.get("role_map") or {}),
        theme=theme,
        branding=dict(branding) if isinstance(branding, dict) else {},
        policy_pack_path=str(pack.get("path") or ""),
        manifest_path=manifest_path,
        plugin_embed_url=str(plugin.get("embed_url", "/app/plugin")),
        frame_ancestors=frame_ancestors,
        bridge_origins=bridge_origins,
        plugin_fallback=str(plugin.get("fallback", "extension")),
        raw=data,
    )


def load_host_config(path: str | os.PathLike[str] | None = None,
                     *, overrides: Optional[dict[str, Any]] = None) -> HostConfig:
    candidate = Path(path or os.environ.get("MSOE_HOST_MANIFEST")
                     or Path(__file__).resolve().parent.parent / "client.manifest.yml")
    try:
        manifest = load_manifest(str(candidate))
    except (OSError, ManifestError) as exc:
        raise HostAdapterError(f"{candidate}: {exc}") from exc
    config = host_config_from_manifest(
        manifest.raw, source=os.path.basename(str(candidate)),
        manifest_path=str(candidate),
    )
    if overrides:
        try:
            config = replace(config, **overrides)
        except TypeError as exc:
            raise HostAdapterError(str(exc)) from exc
    return config


def create_adapter(config: HostConfig, *,
                   env: Optional[dict[str, str]] = None) -> HostAdapter:
    class_path = _ADAPTER_REGISTRY.get(config.adapter)
    if class_path is None:
        raise HostAdapterError(
            f"unknown host adapter '{config.adapter}' "
            f"(known: {sorted(_ADAPTER_REGISTRY)})"
        )
    module_name, class_name = class_path.rsplit(".", 1)
    cls = getattr(importlib.import_module(module_name), class_name)
    adapter = cls(config, env=env)
    if not isinstance(adapter, HostAdapter):
        raise HostAdapterError(f"{class_path} does not implement HostAdapter")
    return adapter


def resolve_secret(env_name: str, env: Optional[dict[str, str]] = None) -> str:
    values = os.environ if env is None else env
    secret = (values.get(env_name) or "").strip()
    if not secret:
        raise HostAdapterError(
            f"host launch secret is not configured ({env_name})"
        )
    return secret


def map_role(role: Any, role_map: dict[str, str]) -> Any:
    text = str(role or "").strip()
    return role_map.get(text, role_map.get(text.lower(), role))
