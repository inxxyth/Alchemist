"""Native PDF rendering for the artifact side panel.

DOCX, PPTX and XLSX are converted with LibreOffice into a cached PDF page so
the viewer shows the document the way a person expects to read it, not a text
extraction. The conversion is read-only; the source artifact is never changed.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


class ArtifactRenderError(ValueError):
    """The source artifact cannot be converted to a preview PDF."""


def _soffice() -> str:
    for name in ("soffice", "libreoffice"):
        binary = shutil.which(name)
        if binary:
            return binary
    raise ArtifactRenderError("LibreOffice is not installed on this server")


def preview_pdf(path: str | Path, kind: str | None = None) -> Path:
    """Return the artifact as a PDF, converting Office files when needed.

    The cached PDF lives beside the immutable source file and is regenerated
    when the source is newer. A unique LibreOffice profile lets two conversions
    run concurrently without sharing a lock.
    """
    source = Path(path)
    if not source.is_file():
        raise ArtifactRenderError("artifact file is missing")
    resolved = str(kind or source.suffix.lstrip(".")).upper()
    if resolved == "PDF":
        return source
    if resolved not in {"DOCX", "PPTX", "XLSX"}:
        raise ArtifactRenderError(f"preview is not available for {resolved}")
    # The human filename can be identical across kinds (brief.docx,
    # brief.pptx). The preview cache must still be kind-specific or one
    # document would show another document's pages.
    cached = source.with_name(
        f"{source.stem}.{resolved.lower()}.preview.pdf")
    if cached.is_file() and cached.stat().st_mtime >= source.stat().st_mtime:
        return cached

    with tempfile.TemporaryDirectory(prefix="alan-artifact-") as tmp:
        root = Path(tmp)
        profile = root / "lo-profile"
        outdir = root / "out"
        outdir.mkdir()
        command = [
            _soffice(),
            "--headless",
            "--norestore",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(outdir),
            str(source),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ArtifactRenderError("document conversion timed out") from exc
        produced = outdir / f"{source.stem}.pdf"
        if result.returncode != 0 or not produced.is_file():
            detail = (result.stderr or result.stdout or "").strip()[:200]
            raise ArtifactRenderError(
                f"document conversion failed: {detail or 'no PDF produced'}")
        temporary = root / "preview.pdf"
        shutil.copyfile(produced, temporary)
        cached.write_bytes(temporary.read_bytes())
    return cached


def _pdftoppm() -> str:
    binary = shutil.which("pdftoppm")
    if not binary:
        raise ArtifactRenderError("Poppler is not installed on this server")
    return binary


def preview_pages(path: str | Path, kind: str | None = None,
                  limit: int = 40) -> list[Path]:
    """Render the preview PDF into page images for the side panel.

    A browser PDF iframe depends on a plugin and carries its own toolbar. Page
    images give every browser the same clean, Word-like reading surface, and
    they let the panel cache each page independently. The source is untouched;
    the images live in a cache directory beside the preview PDF.
    """
    pdf = preview_pdf(path, kind)
    pages_dir = pdf.with_name(f"{pdf.stem}.pages")
    stamp = pdf.stat().st_mtime
    existing = sorted(pages_dir.glob("page-*.png")) if pages_dir.is_dir() else []
    if existing and min(item.stat().st_mtime for item in existing) >= stamp:
        return existing

    with tempfile.TemporaryDirectory(prefix="alan-pages-") as tmp:
        root = Path(tmp)
        command = [
            _pdftoppm(),
            "-png",
            "-r", "120",
            "-f", "1",
            "-l", str(max(1, int(limit))),
            str(pdf),
            str(root / "page"),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ArtifactRenderError("page rendering timed out") from exc
        produced = sorted(root.glob("page-*.png"))
        if result.returncode != 0 or not produced:
            detail = (result.stderr or result.stdout or "").strip()[:200]
            raise ArtifactRenderError(
                f"page rendering failed: {detail or 'no pages produced'}")
        if pages_dir.exists():
            shutil.rmtree(pages_dir)
        pages_dir.mkdir(parents=True)
        for item in produced:
            shutil.copyfile(item, pages_dir / item.name)
    return sorted(pages_dir.glob("page-*.png"))


__all__ = ["ArtifactRenderError", "preview_pages", "preview_pdf"]
