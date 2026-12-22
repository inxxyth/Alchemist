"""Separate Render web service for the synthetic ERP testing controls."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
PANEL = Path(__file__).with_name("panel.html")


@app.get("/")
def panel():
    return FileResponse(PANEL, headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health():
    return {"status": "ok"}
