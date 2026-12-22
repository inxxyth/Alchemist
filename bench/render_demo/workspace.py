"""Serve the Alan workspace with a synthetic ERP and a change-feed worker."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from alan_platform.settings import (
    ENTERPRISE_ASK_WORK_V1,
    ENTERPRISE_INVESTIGATION_CANVAS_V1,
    ENTERPRISE_TODAY_V1,
)
from alan_platform.tenancy import ActorContext
from app.api import create_app
from app.auth import CSRF_COOKIE, SESSION_COOKIE, AuthError
from app.config import load_settings
from app.proactive_runtime import ProactiveRuntime
from bench.render_demo.scenarios import (
    EXPECTED_SIGNALS,
    GROUP,
    SCENARIOS,
    SCHOOL,
    apply_scenario,
    seed_erp,
)
from bench.workspace_bridge import workspace_dataset_from_erp
from domain_engines.investigation.ask_agent import ask_synthetic_erp

DEMO_ORIGIN = os.environ.get("ALAN_DEMO_ORIGIN", "https://alan-by-alchemist.onrender.com")
PANEL_ORIGIN = os.environ.get("ALAN_PANEL_ORIGIN", "https://alan-erp-testing.onrender.com")
FRONTEND = Path(__file__).resolve().parents[2] / "web" / "dist"
logger = logging.getLogger(__name__)

settings = load_settings({
    "MSOE_APP_ENV": "staging",
    "MSOE_AUTH_MODE": "host_launch",
    "MSOE_SESSION_SECRET": token_urlsafe(48),
    "MSOE_CORS_ORIGINS": f"{DEMO_ORIGIN},{PANEL_ORIGIN}",
    "MSOE_LLM_EXTERNAL": (
        os.environ.get("MSOE_LLM_EXTERNAL", "off")
        if os.environ.get("OPENROUTER_API_KEY") else "off"
    ),
    "MSOE_FEATURE_FLAGS": ",".join((
        ENTERPRISE_TODAY_V1, ENTERPRISE_ASK_WORK_V1, ENTERPRISE_INVESTIGATION_CANVAS_V1,
    )),
})
app = create_app(settings, workspace_ask_handler=ask_synthetic_erp, workspace_erp_only=True)
auth = app.state.auth
worker_actor = ActorContext(
    actor_id="syn-demo-sentinel",
    actor_type="staff",
    role_ids=("principal",),
    group_id=GROUP,
    school_id=SCHOOL,
    scopes=(f"school:{SCHOOL}",),
    session_id="syn-demo-worker",
)
erp = seed_erp()
operations: dict[str, dict] = {}


def now() -> datetime:
    return datetime.now(timezone.utc)


def publish_snapshot():
    snapshot = workspace_dataset_from_erp(erp, synced_at=now())
    gate = app.state.gate_state
    runtime = ProactiveRuntime(audit=gate.audit, approvals=gate.approvals, dispatcher=gate.outbox, clock=now)
    run = runtime.run(snapshot, worker_actor)
    app.state.proactive_runtime = runtime
    app.state.workspace_dataset = snapshot
    return run


def describe_result(operation: dict, run) -> None:
    signal_id = EXPECTED_SIGNALS[operation["scenario"]]
    signal = next((item for item in run.signals if item.signal_id == signal_id), None)
    handoff = next((item for item in run.handoffs if item.signal_id == signal_id), None)
    if signal is None or handoff is None:
        operation.update(status="error", message="The ERP changed, but the expected follow-up was not created.")
        return
    operation.update(
        status="complete",
        processed_at=run.generated_at,
        signal={
            "title": signal.title,
            "summary": signal.summary,
            "why": signal.why_seeing_this,
            "sentinel": signal.sentinel_id,
            "evidence": signal.evidence_refs,
        },
        case={
            "id": handoff.case_id,
            "owner": handoff.owner_role,
            "due_at": handoff.sla_due_at,
            "status": "Open for staff review",
        },
    )


async def watch_changes() -> None:
    cursor = erp["changes"][-1]["cursor"]
    while True:
        await asyncio.sleep(0.75)
        latest = erp["changes"][-1]["cursor"]
        pending = [item for item in operations.values() if item["status"] == "queued"]
        if latest == cursor and not pending:
            continue
        try:
            run = publish_snapshot()
            for operation in pending:
                describe_result(operation, run)
            cursor = latest
        except Exception:
            logger.exception("The synthetic ERP worker could not complete its scan")
            for operation in pending:
                operation.update(status="error", message="Alan could not process this ERP change.")
            cursor = latest


production_lifespan = app.router.lifespan_context


@asynccontextmanager
async def lifespan(instance):
    async with production_lifespan(instance):
        publish_snapshot()
        worker = asyncio.create_task(watch_changes())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


app.router.lifespan_context = lifespan


@app.middleware("http")
async def restrict_demo(request: Request, call_next):
    path = request.url.path.removeprefix("/api/enterprise/v1/")
    if request.url.path.startswith("/api/enterprise/v1/"):
        areas = {"meta", "host", "today", "threads", "work", "investigations", "work-queue",
                 "approvals", "notifications", "artifacts", "events"}
        area = path.split("/", 1)[0]
        is_auth = path in {"auth/whoami", "auth/verify", "auth/revoke"}
        allowed = area in areas or is_auth
        if area in {"approvals", "events"} and request.method != "GET":
            allowed = False
        if not allowed:
            return JSONResponse({"detail": "This feature is outside the synthetic demo."}, status_code=404)
    response = await call_next(request)
    if request.url.path in {"/", "/enterprise-app.html"}:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'"
        )
    return response


@app.get("/demo-api/scenarios")
async def scenario_status():
    return {
        "scenarios": [
            {"id": key, "title": title, "description": description, "operation": operations.get(key)}
            for key, (title, description) in SCENARIOS.items()
        ],
    }



def require_panel(request: Request) -> None:
    if request.headers.get("origin") != PANEL_ORIGIN:
        raise HTTPException(403, "Open the ERP testing panel to change demo records.")
    if request.headers.get("content-type") != "application/json":
        raise HTTPException(415, "Submit this request from the panel.")


@app.post("/demo-api/reset")
async def reset_scenarios(request: Request):
    require_panel(request)
    if any(item["status"] == "queued" for item in operations.values()):
        raise HTTPException(409, "Wait for Alan to finish the current scan.")
    if operations:
        global erp
        erp = seed_erp()
        publish_snapshot()
        operations.clear()
    return await scenario_status()


@app.post("/demo-api/scenarios/{scenario}", status_code=202)
async def submit_scenario(scenario: str, request: Request):
    require_panel(request)
    if scenario not in SCENARIOS:
        raise HTTPException(404, "Unknown scenario.")
    if scenario not in operations:
        events = apply_scenario(erp, scenario, now())
        operations[scenario] = {"scenario": scenario, "status": "queued", "changes": events}
    return operations[scenario]


@app.get("/app/plugin", include_in_schema=False)
@app.get("/app/plugin/", include_in_schema=False)
def submitted_deep_link():
    return RedirectResponse("/")


@app.get("/", include_in_schema=False)
@app.get("/enterprise-app.html", include_in_schema=False)
def workspace(request: Request):
    response = FileResponse(FRONTEND / "enterprise-app.html", headers={"Cache-Control": "no-store"})
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        try:
            auth.authenticate_session_cookie(token)
            return response
        except AuthError:
            pass
    identity = f"syn-demo-{uuid4().hex}"
    assertion = auth.verifier.sign({
        "subject_id": identity,
        "actor_id": identity,
        "group_id": GROUP,
        "school_id": SCHOOL,
        "role_ids": ["principal"],
        "scopes": [f"school:{SCHOOL}"],
        "mfa_verified": True,
        "locale": "en",
        "timezone": "Asia/Dubai",
    })
    token = auth.establish_session(assertion).token
    cookie = {"secure": DEMO_ORIGIN.startswith("https://"), "samesite": "lax"}
    response.set_cookie(SESSION_COOKIE, token, httponly=True, **cookie)
    response.set_cookie(CSRF_COOKIE, auth.csrf_token_for(token), **cookie)
    return response


app.mount("/assets", StaticFiles(directory=FRONTEND / "assets", check_dir=False), name="assets")


@app.get("/{asset}", include_in_schema=False)
def public_asset(asset: str):
    if asset not in {"manifest.webmanifest", "icon.svg"}:
        raise HTTPException(404)
    return FileResponse(FRONTEND / asset)
