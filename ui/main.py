#!/usr/bin/env python3
"""AlexandriaSandwich Web UI (FastAPI)"""
from __future__ import annotations
import asyncio
import io
import html, json, logging, os, platform, re, shutil, subprocess, sys, tempfile, time, uuid, zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse
import httpx
from fastapi import FastAPI, File, Form, UploadFile, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

try:
    import pymupdf
except ImportError:
    pymupdf = None

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
_PKG_ROOT = BASE_DIR if (BASE_DIR / "scripts").is_dir() else PROJECT_ROOT
if (_PKG_ROOT / "scripts").is_dir() and str(_PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(_PKG_ROOT))
if pymupdf is not None:
    from scripts.detect_pdf_toc import (
        detect_pdf_toc_structure,
        format_toc_entries,
        normalize_toc_hierarchy,
    )
else:
    detect_pdf_toc_structure = None
    format_toc_entries = None
    normalize_toc_hierarchy = None
_default_data = "/data" if Path("/data").exists() else str(BASE_DIR.parent / "data")
DATA_DIR = Path(os.getenv("DATA_DIR", _default_data))
INPUT_DIR = DATA_DIR / "input"
PROC_DIR = DATA_DIR / "processing"
OUT_DIR = DATA_DIR / "output"
REPORTS_DIR = OUT_DIR / "reports"
PDF_DIR = OUT_DIR / "pdf"
TEI_DIR = OUT_DIR / "tei"
BOOKS_DIR = OUT_DIR / "books"
RUNS_DIR = OUT_DIR / "runs"
TOC_STUDIO_DIR = PROC_DIR / "toc_studio"
TOC_STUDIO_DIR.mkdir(parents=True, exist_ok=True)
VALID_IMG_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".pnm", ".ppm"}

N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "http://localhost:5678/webhook/alexandria/ocr")
FALLBACK_N8N_URL = os.getenv("FALLBACK_N8N_URL", "")
N8N_WEBHOOK_TIMEOUT = float(os.getenv("N8N_WEBHOOK_TIMEOUT", "180"))
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8080").rstrip("/")
AUTH_LOGIN_URL = os.getenv("AUTH_LOGIN_URL", "").strip()
SHOW_PROJECT_LINKS = os.getenv("SHOW_PROJECT_LINKS", "false").lower() in {"1", "true", "yes"}
INGRESS_LABEL = os.getenv("INGRESS_LABEL", "Traefik v3 + Authelia 2FA" if AUTH_LOGIN_URL else "Lokal / Standalone")
SITE_NAME = os.getenv("SITE_NAME", "AlexandriaSandwich")
BRAND_LOGO = os.getenv("BRAND_LOGO", "/static/birchville_logo.png")
ADMIN_CONTACT_EMAIL = os.getenv("ADMIN_CONTACT_EMAIL", "alex@birchville.org").strip()
ADMIN_USERS = {u.strip().lower() for u in os.getenv("ADMIN_USERS", "marco,admin,administrator").split(",") if u.strip()}

TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title=f"{SITE_NAME} UI")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals.update({
    "site_name": SITE_NAME,
    "public_url": PUBLIC_URL,
    "auth_login_url": AUTH_LOGIN_URL,
    "show_project_links": SHOW_PROJECT_LINKS,
    "ingress_label": INGRESS_LABEL,
    "brand_logo": BRAND_LOGO,
    "admin_contact_email": ADMIN_CONTACT_EMAIL,
})
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# ── Security & Validation Utilities ───────────────────────────────────────────
MAX_FILE_SIZE = 500 * 1024 * 1024  # 500 MB per file
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED = 1024 * 1024 * 1024  # 1 GB
CHUNK_SIZE = 1024 * 1024  # 1 MB


def _validate_job(job: str) -> str:
    """Validiert den Job-Namen gegen Path-Traversal und illegale Zeichen."""
    if not job or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", job) or ".." in job:
        raise HTTPException(
            status_code=400,
            detail="Ungültiger Job-Name (erlaubt: A-Z, a-z, 0-9, _, -, .; 1-64 Zeichen)",
        )
    return job


def _validate_run_id(run_id: str) -> str:
    """Validiert eine Run-ID gegen Path-Traversal."""
    if not run_id or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", run_id):
        raise HTTPException(status_code=400, detail="Ungültige Run-ID")
    return run_id


def _validate_lang(lang: str) -> str:
    """Validiert den Tesseract/OCR-Sprachcode."""
    cleaned = (lang or "deu+eng").strip()
    if not re.fullmatch(r"[A-Za-z0-9+_-]{2,32}", cleaned):
        return "deu+eng"
    return cleaned


def _validate_threshold(val: Any) -> int:
    """Validiert den Konfidenz-Schwellenwert (0-100%)."""
    try:
        t = int(val)
        if not (0 <= t <= 100):
            raise ValueError
        return t
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Threshold muss eine Ganzzahl zwischen 0 und 100 sein")


def _validate_limit(val: Any) -> int:
    """Validiert das optionale Seitenlimit (0-100000)."""
    try:
        lim = int(val)
        if not (0 <= lim <= 100000):
            raise ValueError
        return lim
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Limit muss eine Ganzzahl zwischen 0 und 100000 sein")


_ALLOWED_TYPESET_MODES = {"", "reconstructed_1to1", "scholarly_reflow", "dictionary_grid", "paginated", "1to1"}
_ALLOWED_PAPERS = {"", "iso-b5", "b5", "a4", "a5", "us-letter"}


def _validate_typeset_mode(val: Any) -> str:
    """Validiert den Typst-Neusatzmodus."""
    cleaned = str(val or "").strip()
    return cleaned if cleaned in _ALLOWED_TYPESET_MODES else ""


def _validate_paper(val: Any) -> str:
    """Validiert das Papierformat für den digitalen Neusatz."""
    cleaned = str(val or "").strip().lower()
    return cleaned if cleaned in _ALLOWED_PAPERS else ""


def _write_job_config(job_dir: Path, opts: dict[str, Any]) -> None:
    """Schreibt oder aktualisiert job.config.json im Job-Verzeichnis für run_pipeline.sh und consolidate_book.py."""
    if not job_dir.is_dir():
        return
    cfg_path = job_dir / "job.config.json"
    cfg: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}

    if opts.get("job_title"):
        cfg["title"] = opts["job_title"]
    if opts.get("author") is not None:
        cfg["author"] = opts["author"]
    if opts.get("lang"):
        cfg["lang"] = opts["lang"]
    if "threshold" in opts:
        cfg["threshold"] = int(opts["threshold"])
    if "limit" in opts:
        cfg["limit"] = int(opts["limit"])
    if "no_mistral" in opts:
        cfg["use_mistral"] = not bool(opts["no_mistral"])
    if "no_unpaper" in opts:
        cfg["use_unpaper"] = not bool(opts["no_unpaper"])
    if "skip_preprocess" in opts:
        cfg["skip_preprocess"] = bool(opts["skip_preprocess"])
    if opts.get("typeset_mode"):
        cfg["typeset_mode"] = opts["typeset_mode"]
    else:
        cfg.pop("typeset_mode", None)
    if opts.get("paper"):
        cfg["paper"] = opts["paper"]
    else:
        cfg.pop("paper", None)

    ui_keys = ("target_edition", "despeckle_mode", "spread_mode", "font_family", "body_start_page", "title_page_style", "colophon_blank")
    heuristics = cfg.get("heuristics")
    if not isinstance(heuristics, dict):
        heuristics = {}
    for k in ui_keys:
        if k in opts:
            heuristics[k] = opts[k]
    if opts.get("typeset_mode"):
        heuristics["typeset_mode"] = opts["typeset_mode"]
    else:
        heuristics.pop("typeset_mode", None)
    if opts.get("paper"):
        heuristics["paper"] = opts["paper"]
    else:
        heuristics.pop("paper", None)
    if heuristics:
        cfg["heuristics"] = heuristics
    cfg.pop("ui_options", None)

    try:
        cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logging.warning("Could not write job.config.json: %s", e)


def _check_csrf_origin(request: Request) -> None:
    """Prüft den Origin-Header bei zustandsändernden POST-Requests."""
    origin = request.headers.get("origin")
    if origin:
        host = request.headers.get("host", "").split(":")[0]
        parsed_origin = urlparse(origin)
        origin_host = parsed_origin.hostname or ""
        pub_host = urlparse(PUBLIC_URL).hostname or ""
        allowed = {host, pub_host, "localhost", "127.0.0.1"}
        env_allowed = os.getenv("ALLOWED_ORIGINS") or os.getenv("CSRF_TRUSTED_ORIGINS")
        if env_allowed:
            for item in env_allowed.split(","):
                h = item.strip().split(":")[0]
                if h:
                    allowed.add(h)
        else:
            allowed.update({"synology.local", "alex.local", "alex.birchville.org"})
        if origin_host and origin_host not in allowed:
            raise HTTPException(status_code=403, detail="Cross-Origin Request Blocked")


# ── User Identity & Role-Based Access Control (Authelia 2FA) ───────────────────
def _get_current_user(request: Request) -> dict[str, Any]:
    """Extrahiert Benutzeridentität und Gruppen aus den von Authelia/Traefik übergebenen Headern."""
    user = (
        request.headers.get("remote-user")
        or request.headers.get("x-forwarded-user")
        or ""
    ).strip()
    email = (
        request.headers.get("remote-email")
        or request.headers.get("x-forwarded-email")
        or ""
    ).strip()
    name = (
        request.headers.get("remote-name")
        or ""
    ).strip()
    groups_raw = (
        request.headers.get("remote-groups")
        or ""
    ).strip()
    groups = [g.strip().lower() for g in groups_raw.split(",") if g.strip()]

    is_authenticated = bool(user or email)
    is_admin = ("admins" in groups) or (user.lower() in ADMIN_USERS)

    # Lokaler Entwicklungsmodus ohne aktives SSO
    if not is_authenticated and not AUTH_LOGIN_URL:
        user = "admin"
        name = "Lokaler Administrator"
        is_authenticated = True
        is_admin = True

    return {
        "user": user,
        "email": email,
        "name": name or user or "Gast",
        "groups": groups,
        "is_admin": is_admin,
        "is_authenticated": is_authenticated,
    }


def _check_job_access(job_data: dict[str, Any], current_user: dict[str, Any], action: str = "view") -> bool:
    """Prüft Berechtigungen für einen Job (view/trigger/edit/delete/assign)."""
    if current_user.get("is_admin"):
        return True

    assigned = (job_data.get("assigned_to") or "").strip().lower()
    if not assigned:
        # Nicht zugewiesene Jobs sind für authentifizierte Benutzer triggerbar, für alle sichtbar
        if action in {"trigger", "edit", "delete", "assign"}:
            return current_user.get("is_authenticated", False)
        return True

    u_user = current_user.get("user", "").strip().lower()
    u_email = current_user.get("email", "").strip().lower()
    return assigned in {u_user, u_email}


def _get_job_options(job: str) -> dict[str, Any]:
    """Liest die gespeicherten job_options.json eines Jobs aus Input- oder Output-Verzeichnis ein."""
    candidates = [
        INPUT_DIR / job / "job_options.json",
        OUT_DIR / job / "job_options.json",
    ]
    for c in candidates:
        if c.is_file():
            try:
                return json.loads(c.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _render_template(request: Request, name: str, context: dict[str, Any] | None = None) -> HTMLResponse:
    """Rendert ein Jinja-Template mit automatischer Injektion von current_user und Systemparametern."""
    ctx = dict(context or {})
    ctx["current_user"] = _get_current_user(request)
    ctx["admin_contact_email"] = ADMIN_CONTACT_EMAIL
    return templates.TemplateResponse(request, name, ctx)


# ── Job Execution Concurrency Lock ───────────────────────────────────────────
_active_job_locks: set[str] = set()
_job_lock_mutex = asyncio.Lock()


async def _acquire_job_lock(job: str) -> bool:
    """Erwirbt einen atomaren Lock für einen Job, um Race Conditions zu verhindern."""
    async with _job_lock_mutex:
        lock_file = PROC_DIR / f"{job}.lock"
        if job in _active_job_locks or lock_file.exists():
            if lock_file.exists():
                try:
                    # Auto-clearing stale locks older than 2 hours
                    if time.time() - lock_file.stat().st_mtime > 7200:
                        lock_file.unlink(missing_ok=True)
                    else:
                        return False
                except OSError:
                    return False
            else:
                return False
        _active_job_locks.add(job)
        try:
            PROC_DIR.mkdir(parents=True, exist_ok=True)
            lock_file.write_text(json.dumps({"job": job, "pid": os.getpid(), "time": time.time()}))
        except Exception:
            pass
        return True


async def _release_job_lock(job: str) -> None:
    """Gibt den Job-Lock wieder frei."""
    async with _job_lock_mutex:
        _active_job_locks.discard(job)
        lock_file = PROC_DIR / f"{job}.lock"
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass


def _content_disposition(disposition: str, filename: str) -> str:
    """Generiert einen RFC-5987 / RFC-6266 konformen Content-Disposition Header."""
    clean_name = Path(filename).name
    ascii_name = re.sub(r'[^\x20-\x7E]', '_', clean_name).replace('"', '\\"')
    encoded_name = quote(clean_name, encoding="utf-8")
    return f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded_name}'


async def _save_upload_file(upload_file: UploadFile, dest_path: Path, max_size: int = MAX_FILE_SIZE) -> int:
    """Speichert eine hochgeladene Datei gestreamt in Chunks und erzwingt ein Größenlimit."""
    total = 0
    with open(dest_path, "wb") as out:
        while chunk := await upload_file.read(CHUNK_SIZE):
            total += len(chunk)
            if total > max_size:
                dest_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=413,
                    detail=f"Datei '{upload_file.filename}' überschreitet das Limit von {max_size // (1024*1024)} MB",
                )
            out.write(chunk)
    return total


def _get_job_artifacts(job: str, run_id: str | None = None) -> dict[str, Any]:
    """Sammelt alle erzeugten Artefakte eines Jobs (oder eines archivierten Vorlaufs)."""
    job = _validate_job(job)
    if run_id:
        run_id = _validate_run_id(run_id)
    items = []
    if run_id:
        target_dir = (OUT_DIR / job / "runs" / run_id) if (OUT_DIR / job / "runs" / run_id).is_dir() else (RUNS_DIR / job / run_id)
        if target_dir.is_dir():
            for p in sorted(target_dir.iterdir()):
                if p.is_file() and p.name != "meta.json":
                    size_kb = round(p.stat().st_size / 1024, 1)
                    ext = p.suffix.lower()
                    kind = "pdf" if ext == ".pdf" else ("tei" if ".tei" in p.name else ("books" if ext in {".epub", ".json", ".md"} else "reports"))
                    title = p.name
                    desc = "Archiviertes Artefakt"
                    if "sandwich" in p.name:
                        title = "1:1 Sandwich-PDF"
                        desc = "Originalscan + native OCR-Textebene"
                    elif "aligned" in p.name or "pathb" in p.name:
                        title = "KI-synchronisiertes Faksimile"
                        desc = "Mistral-bereinigter Textlayer (.aligned.pdf)"
                    elif "digital" in p.name:
                        title = "Digitales Neusatz-PDF"
                        desc = "Typst wissenschaftlicher Buchsatz"
                    elif p.name.endswith(".epub"):
                        title = "Reflowable EPUB 3 E-Book"
                        desc = "E-Reader & Mobilgeräte"
                    elif "tei" in p.name:
                        title = "Generisches TEI-P5 XML"
                        desc = "Langzeitarchivierungs-Standard"
                    elif p.name == "book.json":
                        title = "Buch-AST (JSON)"
                        desc = "Strukturierte Objektrepräsentation"
                    elif p.name == "book.md":
                        title = "Konsolidiertes Markdown"
                        desc = "Bereinigter Fließtext"
                    elif "sidecar" in p.name:
                        title = "OCR-Textstrom (Sidecar)"
                        desc = "Unformatierter Text"
                    elif "pipeline.json" in p.name:
                        title = "Pipeline-Auditbericht"
                        desc = "Qualitätsmetriken & Kostenaufstellung"

                    items.append({
                        "name": p.name,
                        "title": title,
                        "desc": desc,
                        "path": str(p),
                        "size_kb": size_kb,
                        "size_mb": round(size_kb / 1024, 2),
                        "ext": ext,
                        "kind": kind,
                        "download_url": f"/jobs/{job}/runs/{run_id}/download/{p.name}",
                        "browse_url": f"/jobs/{job}/runs/{run_id}/browse/{p.name}",
                    })
    else:
        # Aktueller Lauf: Suche zuerst im job-zentrierten Verzeichnis (data/output/<job>/)
        job_dir = OUT_DIR / job
        candidates = [
            # Job-zentriertes Layout (Standard)
            (job_dir / f"{job}.report.md", "reports", "Abschlussbericht & Qualitätsaudit", "Detaillierte Analyse aller Stufen und Qualitätsmetriken"),
            (job_dir / f"{job}.perfect_sandwich.pdf", "pdf", "Restauriertes Perfect-Sandwich-PDF", "Binarisiertes Faksimile (98% #FFFFFF) mit unsichtbarer Vektor-Textebene"),
            (job_dir / f"{job}.typeset_edition.pdf", "pdf", "Typografische Vektor-Neuedition", "Freilaufender zweispaltiger Typst-Neusatz (Boethlingk-Architektur)"),
            (job_dir / f"{job}.sandwich.pdf", "pdf", "1:1 Sandwich-PDF", "Originalscan + native OCR-Textebene"),
            (job_dir / f"{job}.aligned.pdf" if (job_dir / f"{job}.aligned.pdf").exists() else job_dir / f"{job}.pathb.pdf", "pdf", "KI-synchronisiertes Faksimile", "Post-Assembly KI-Textlayer-Synchronisation (.aligned.pdf)"),
            (job_dir / f"{job}.digital.pdf", "pdf", "Digitales Scan-Klon-PDF", "Moderner Typst Vektorsatz"),
            (job_dir / f"{job}.tei.xml", "tei", "Generisches TEI-P5 XML", "Bibliotheksstandard zur Langzeitarchivierung"),
            (job_dir / f"{job}.epub", "books", "Reflowable EPUB 3 E-Book", "Mobilgeräte & E-Reader mit eingebetteten Schriften"),
            (job_dir / "book.json", "books", "Hierarchischer AST (book.json)", "Single Source of Truth mit Bounding Boxes"),
            (job_dir / "book.md", "books", "Konsolidiertes Markdown (book.md)", "Bereinigter UTF-8 Fließtext"),
            (job_dir / f"{job}.sidecar.txt", "pdf", "OCR-Textstrom (Sidecar)", "Unformatierter Volltext"),
            (job_dir / f"{job}.pipeline.json", "reports", "Pipeline-Auditbericht", "Qualitätsmetriken & Kostenaufstellung"),
            # Legacy-Pfade als Fallback
            (PDF_DIR / f"{job}.perfect_sandwich.pdf", "pdf", "Restauriertes Perfect-Sandwich-PDF", "Binarisiertes Faksimile (98% #FFFFFF) mit unsichtbarer Vektor-Textebene"),
            (PDF_DIR / f"{job}.typeset_edition.pdf", "pdf", "Typografische Vektor-Neuedition", "Freilaufender zweispaltiger Typst-Neusatz (Boethlingk-Architektur)"),
            (PDF_DIR / f"{job}.sandwich.pdf", "pdf", "1:1 Sandwich-PDF", "Originalscan + native OCR-Textebene"),
            (PDF_DIR / f"{job}.aligned.pdf" if (PDF_DIR / f"{job}.aligned.pdf").exists() else PDF_DIR / f"{job}.pathb.pdf", "pdf", "KI-synchronisiertes Faksimile", "Post-Assembly KI-Textlayer-Synchronisation (.aligned.pdf)"),
            (PDF_DIR / f"{job}.digital.pdf", "pdf", "Digitales Scan-Klon-PDF", "Moderner Typst Vektorsatz"),
            (TEI_DIR / f"{job}.tei.xml", "tei", "Generisches TEI-P5 XML", "Bibliotheksstandard zur Langzeitarchivierung"),
            (BOOKS_DIR / job / f"{job}.epub", "books", "Reflowable EPUB 3 E-Book", "Mobilgeräte & E-Reader mit eingebetteten Schriften"),
            (BOOKS_DIR / job / "book.json", "books", "Hierarchischer AST (book.json)", "Single Source of Truth mit Bounding Boxes"),
            (BOOKS_DIR / job / "book.md", "books", "Konsolidiertes Markdown (book.md)", "Bereinigter UTF-8 Fließtext"),
            (PDF_DIR / f"{job}.sidecar.txt", "pdf", "OCR-Textstrom (Sidecar)", "Unformatierter Volltext"),
            (REPORTS_DIR / f"{job}.pipeline.json", "reports", "Pipeline-Auditbericht", "Qualitätsmetriken & Kostenaufstellung"),
        ]
        # Fallback EPUB Check
        if not (job_dir / f"{job}.epub").exists() and not (BOOKS_DIR / job / f"{job}.epub").exists() and (OUT_DIR / "books" / f"{job}.epub").exists():
            candidates.append(((OUT_DIR / "books" / f"{job}.epub"), "books", "Reflowable EPUB 3 E-Book", "Mobilgeräte & E-Reader mit eingebetteten Schriften"))

        for path, kind, title, desc in candidates:
            if path.exists() and path.stat().st_size > 0:
                size_kb = round(path.stat().st_size / 1024, 1)
                items.append({
                    "name": path.name,
                    "title": title,
                    "desc": desc,
                    "path": str(path),
                    "size_kb": size_kb,
                    "size_mb": round(size_kb / 1024, 2),
                    "ext": path.suffix.lower(),
                    "kind": kind,
                    "download_url": f"/download/{kind}/{job}/{path.name}",
                    "browse_url": f"/browse/{kind}/{job}/{path.name}",
                })

        # Erfasse weitere Dateien direkt im Job-Verzeichnis (z. B. HTML, Typst, zusätzliche PDFs)
        seen_paths = set(Path(it["path"]).resolve() for it in items)
        if job_dir.is_dir():
            for p in sorted(job_dir.iterdir()):
                if p.is_file() and not p.name.startswith(".") and p.resolve() not in seen_paths and p.stat().st_size > 0:
                    ext = p.suffix.lower()
                    kind = "pdf" if ext == ".pdf" else ("tei" if ".tei" in p.name else ("books" if ext in {".epub", ".json", ".md", ".html", ".typ"} else "reports"))
                    size_kb = round(p.stat().st_size / 1024, 1)
                    items.append({
                        "name": p.name,
                        "title": p.name,
                        "desc": "Zusätzliches Job-Artefakt",
                        "path": str(p),
                        "size_kb": size_kb,
                        "size_mb": round(size_kb / 1024, 2),
                        "ext": ext,
                        "kind": kind,
                        "download_url": f"/download/{kind}/{job}/{p.name}",
                        "browse_url": f"/browse/{kind}/{job}/{p.name}",
                    })

    total_kb = sum(it["size_kb"] for it in items)
    total_mb = round(total_kb / 1024, 2)
    zip_url = f"/jobs/{job}/runs/{run_id}/download-zip" if run_id else f"/jobs/{job}/download-zip"

    return {
        "job": job,
        "run_id": run_id,
        "files": items,
        "items": items,
        "count": len(items),
        "has_any": len(items) > 0,
        "total_size_kb": round(total_kb, 1),
        "total_size_mb": total_mb,
        "zip_download_url": zip_url,
    }


def _archive_current_run(job: str, note: str = "") -> str | None:
    """Archiviert die aktuellen Ziel-Artefakte und den Report eines Jobs als separaten Vorlauf."""
    job = _validate_job(job)
    current_art = _get_job_artifacts(job)
    if not current_art["has_any"]:
        return None

    now = datetime.now()
    run_id = f"run_{now.strftime('%Y%m%d_%H%M%S')}"
    run_dir = (OUT_DIR / job / "runs" / run_id) if (OUT_DIR / job).is_dir() else (RUNS_DIR / job / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    copied = []
    for item in current_art["items"]:
        src = Path(item["path"])
        dst = run_dir / src.name
        try:
            shutil.copy2(src, dst)
            copied.append({
                "name": src.name,
                "title": item["title"],
                "kind": item["kind"],
                "size_kb": round(dst.stat().st_size / 1024, 1),
                "ext": item["ext"],
            })
        except Exception as e:
            logging.warning(f"Could not copy {src} to {dst}: {e}")

    rep_file = (OUT_DIR / job / f"{job}.pipeline.json") if (OUT_DIR / job / f"{job}.pipeline.json").exists() else (REPORTS_DIR / f"{job}.pipeline.json")
    rep_data = {}
    if rep_file.exists():
        try:
            rep_data = json.loads(rep_file.read_text())
        except Exception:
            pass

    meta = {
        "run_id": run_id,
        "job": job,
        "archived_at": now.isoformat(),
        "archived_str": now.strftime("%d.%m.%Y, %H:%M:%S"),
        "note": note or "Vorangegangener Lauf",
        "status": "PASS" if rep_data.get("fail", 1) == 0 or rep_data.get("pass", 0) > 0 else (rep_data.get("status") or "COMPLETED"),
        "threshold": rep_data.get("threshold", 100),
        "lang": rep_data.get("lang", "deu+eng"),
        "pages_total": rep_data.get("pages_total", len(copied)),
        "pass": rep_data.get("pass", 0),
        "fail": rep_data.get("fail", 0),
        "mistral_ok": rep_data.get("mistral_ok", 0),
        "mistral_cost_usd": round(rep_data.get("mistral_ok", 0) * 0.004, 4),
        "artifacts_count": len(copied),
        "total_size_kb": round(sum(c["size_kb"] for c in copied), 1),
        "artifacts": copied
    }

    meta_file = run_dir / "meta.json"
    meta_file.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    return run_id


def _list_job_runs(job: str) -> list[dict[str, Any]]:
    """Listet alle archivierten Vorläufe eines Jobs chronologisch sortiert auf (neueste zuerst)."""
    job = _validate_job(job)
    runs = []
    seen = set()
    search_dirs = [OUT_DIR / job / "runs", RUNS_DIR / job]

    for jrd in search_dirs:
        if not jrd.is_dir():
            continue
        for d in sorted(jrd.iterdir(), reverse=True):
            if d.is_dir() and d.name.startswith("run_") and d.name not in seen:
                seen.add(d.name)
                meta_file = d / "meta.json"
                meta = {}
                if meta_file.exists():
                    try:
                        meta = json.loads(meta_file.read_text())
                    except Exception:
                        pass

                artifacts_info = _get_job_artifacts(job, run_id=d.name)
                run_entry = {
                    "run_id": d.name,
                    "job": job,
                    "archived_at": meta.get("archived_at", datetime.fromtimestamp(d.stat().st_mtime).isoformat()),
                    "archived_str": meta.get("archived_str", datetime.fromtimestamp(d.stat().st_mtime).strftime("%d.%m.%Y, %H:%M:%S")),
                    "note": meta.get("note", "Archivierter Vorlauf"),
                    "status": meta.get("status", "PASS"),
                    "threshold": meta.get("threshold", 100),
                    "lang": meta.get("lang", "deu+eng"),
                    "pages_total": meta.get("pages_total", artifacts_info["count"]),
                    "pass": meta.get("pass", 0),
                    "fail": meta.get("fail", 0),
                    "mistral_ok": meta.get("mistral_ok", 0),
                    "mistral_cost_usd": meta.get("mistral_cost_usd", 0.0),
                    "artifacts": artifacts_info["items"],
                    "artifacts_count": artifacts_info["count"],
                    "total_size_mb": artifacts_info["total_size_mb"],
                    "zip_download_url": artifacts_info["zip_download_url"],
                }
                runs.append(run_entry)

    runs.sort(key=lambda r: r.get("archived_at", ""), reverse=True)
    return runs


def _delete_job_run(job: str, run_id: str) -> bool:
    """Löscht einen spezifischen Vorlauf sicher."""
    job = _validate_job(job)
    run_id = _validate_run_id(run_id)
    candidate_dirs = [OUT_DIR / job / "runs" / run_id, RUNS_DIR / job / run_id]
    for run_dir in candidate_dirs:
        try:
            if run_dir.is_dir():
                resolved = run_dir.resolve()
                parent_resolved = run_dir.parent.resolve()
                if not resolved.is_relative_to(parent_resolved):
                    raise ValueError("Path traversal blocked")
                shutil.rmtree(run_dir)
                return True
        except Exception as e:
            logging.error(f"Error deleting run {run_id} for job {job}: {e}")
    return False


def _clear_all_runs(job: str) -> int:
    """Löscht alle archivierten Vorläufe eines Jobs."""
    job = _validate_job(job)
    job_runs_dir = RUNS_DIR / job
    count = 0
    if job_runs_dir.is_dir():
        for d in list(job_runs_dir.iterdir()):
            if d.is_dir() and d.name.startswith("run_"):
                try:
                    shutil.rmtree(d)
                    count += 1
                except Exception as e:
                    logging.error(f"Error removing {d}: {e}")
    return count


def _delete_entire_job(job: str) -> bool:
    """Löscht alle Daten eines Jobs (Input, Preprocessing, Quality, Markdown, Books, PDFs, TEI, Reports, Runs)."""
    job = _validate_job(job)
    in_dir = INPUT_DIR / job
    if in_dir.is_dir() and in_dir.resolve().is_relative_to(INPUT_DIR.resolve()):
        shutil.rmtree(in_dir, ignore_errors=True)
    pre_dir = PROC_DIR / "preprocessed" / job
    if pre_dir.is_dir() and pre_dir.resolve().is_relative_to(PROC_DIR.resolve()):
        shutil.rmtree(pre_dir, ignore_errors=True)
    qc_dir = PROC_DIR / "quality" / job
    if qc_dir.is_dir() and qc_dir.resolve().is_relative_to(PROC_DIR.resolve()):
        shutil.rmtree(qc_dir, ignore_errors=True)
    md_dir = OUT_DIR / "markdown" / job
    if md_dir.is_dir() and md_dir.resolve().is_relative_to(OUT_DIR.resolve()):
        shutil.rmtree(md_dir, ignore_errors=True)
    bk_dir = BOOKS_DIR / job
    if bk_dir.is_dir() and bk_dir.resolve().is_relative_to(BOOKS_DIR.resolve()):
        shutil.rmtree(bk_dir, ignore_errors=True)
    for p in PDF_DIR.glob(f"{job}.*"):
        p.unlink(missing_ok=True)
    for p in TEI_DIR.glob(f"{job}.*"):
        p.unlink(missing_ok=True)
    for p in REPORTS_DIR.glob(f"{job}.*"):
        p.unlink(missing_ok=True)
    job_out = OUT_DIR / job
    if job_out.is_dir() and job_out.resolve().is_relative_to(OUT_DIR.resolve()):
        shutil.rmtree(job_out, ignore_errors=True)
    return True


def _build_zip_response(job: str, run_id: str | None = None) -> StreamingResponse | JSONResponse:
    job = _validate_job(job)
    if run_id:
        run_id = _validate_run_id(run_id)
    art = _get_job_artifacts(job, run_id=run_id)
    if not art["items"]:
        return JSONResponse({"error": "Keine Artefakte zum Download vorhanden"}, status_code=404)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        summary = {
            "job": job,
            "run_id": run_id or "aktuell",
            "exported_at": datetime.now().isoformat(),
            "artifacts_count": len(art["items"]),
            "artifacts": [{"name": it["name"], "title": it["title"], "size_kb": it["size_kb"]} for it in art["items"]],
        }
        zf.writestr("MANIFEST.json", json.dumps(summary, indent=2, ensure_ascii=False))

        for item in art["items"]:
            file_path = Path(item["path"])
            if file_path.exists() and file_path.is_file():
                zf.write(file_path, arcname=file_path.name)

    buf.seek(0)
    suffix = f"_{run_id}" if run_id else ""
    filename = f"{job}{suffix}_artefakte.zip"
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": _content_disposition("attachment", filename)}
    )


def _list_jobs():
    jobs = {}
    if INPUT_DIR.is_dir():
        for d in sorted(INPUT_DIR.iterdir()):
            if d.is_dir() and not d.name.startswith("."):
                jobs.setdefault(d.name, {
                    "name": d.name,
                    "input_pages": len([p for p in d.iterdir() if p.suffix.lower() in VALID_IMG_EXTS]),
                    "status": "-",
                    "has_report": False,
                    "has_pdf": False,
                    "runs_count": 0,
                    "has_artifacts": False
                })

    # 1. Job-zentrierte Verzeichnisse in data/output/<job>/
    if OUT_DIR.is_dir():
        for d in sorted(OUT_DIR.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name not in {"pdf", "reports", "tei", "books", "markdown", "runs", "images"}:
                name = d.name
                entry = jobs.setdefault(name, {
                    "name": name,
                    "input_pages": 0,
                    "status": "-",
                    "has_report": False,
                    "has_pdf": False,
                    "runs_count": 0,
                    "has_artifacts": False
                })
                # Suche nach Pipeline Report im Job-Ordner
                rep_path = d / f"{name}.pipeline.json"
                if not rep_path.exists():
                    reports = list(d.glob("*.pipeline.json"))
                    if reports:
                        rep_path = reports[0]
                if rep_path.exists():
                    try:
                        report = json.loads(rep_path.read_text())
                    except Exception:
                        report = {}
                    entry["status"] = "PASS" if report.get("fail", 1) == 0 or report.get("pass", 0) > 0 else "FAIL"
                    entry["has_report"] = True
                    entry["pass"] = report.get("pass", 0)
                    entry["fail"] = report.get("fail", 0)
                    mistral_pages = report.get("mistral_ok", 0)
                    entry["mistral_ok"] = mistral_pages
                    entry["mistral_cost_usd"] = round(mistral_pages * 0.004, 4)
                    entry["pages_total"] = report.get("pages_total", 0)
                    entry["threshold"] = report.get("threshold", 0)
                    entry["lang"] = report.get("lang", "")
                    entry["modified"] = datetime.fromtimestamp(rep_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")

                # Prüfe auf PDFs im Job-Ordner
                if any(p.suffix.lower() == ".pdf" for p in d.iterdir() if p.is_file()):
                    entry["has_pdf"] = True
                # Prüfe auf TEI-XML im Job-Ordner
                if (d / f"{name}.tei.xml").exists() or any(".tei" in p.name for p in d.iterdir() if p.is_file()):
                    entry["has_tei"] = True
                # Falls modified noch nicht gesetzt ist, nimm MTime des Verzeichnisses
                if "modified" not in entry:
                    entry["modified"] = datetime.fromtimestamp(d.stat().st_mtime).strftime("%Y-%m-%d %H:%M")

    # 2. Legacy-Reports und PDFs als Fallback
    if REPORTS_DIR.is_dir():
        for f in sorted(REPORTS_DIR.glob("*.pipeline.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            name = f.stem.replace(".pipeline", "")
            try: report = json.loads(f.read_text())
            except: report = {}
            entry = jobs.setdefault(name, {
                "name": name,
                "input_pages": 0,
                "status": "-",
                "has_report": False,
                "has_pdf": False,
                "runs_count": 0,
                "has_artifacts": False
            })
            if not entry.get("has_report"):
                entry["status"] = "PASS" if report.get("fail", 1) == 0 or report.get("pass", 0) > 0 else "FAIL"
                entry["has_report"] = True
                entry["pass"] = report.get("pass", 0)
                entry["fail"] = report.get("fail", 0)
                mistral_pages = report.get("mistral_ok", 0)
                entry["mistral_ok"] = mistral_pages
                entry["mistral_cost_usd"] = round(mistral_pages * 0.004, 4)
                entry["pages_total"] = report.get("pages_total", 0)
                entry["threshold"] = report.get("threshold", 0)
                entry["lang"] = report.get("lang", "")
                entry["modified"] = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    if PDF_DIR.is_dir():
        for f in PDF_DIR.glob("*.pdf"):
            name = f.stem.replace(".sandwich", "").replace(".aligned", "").replace(".pathb", "").replace(".digital", "")
            if name in jobs: jobs[name]["has_pdf"] = True
    if TEI_DIR.is_dir():
        for f in TEI_DIR.glob("*.tei.xml"):
            name = f.name.replace(".tei.xml", "")
            if name in jobs: jobs[name]["has_tei"] = True

    # Ergänze Vorläufe, Artefakt-Status und Job-Optionen (Zuordnung, Vorformulierung) für jeden Job
    for name, entry in jobs.items():
        entry["runs_count"] = len(_list_job_runs(name))
        entry["has_artifacts"] = _get_job_artifacts(name)["has_any"]

        opts = _get_job_options(name)
        entry["assigned_to"] = opts.get("assigned_to", "")
        entry["assigned_name"] = opts.get("assigned_name", "")
        entry["job_title"] = opts.get("job_title", "")
        entry["target_edition"] = opts.get("target_edition", "original")
        entry["options"] = opts

        # Vorformulierungs-Erkennung (Staged)
        is_staged = bool(opts.get("is_staged")) or (entry.get("input_pages", 0) > 0 and not entry.get("has_report"))
        entry["is_staged"] = is_staged
        if is_staged and entry.get("status") in {"-", "FAIL", None}:
            entry["status"] = opts.get("status") or "VORBEREITET"

    return sorted(jobs.values(), key=lambda j: j.get("modified", ""), reverse=True)


def _trigger_n8n(
    job,
    lang="deu+eng",
    threshold=100,
    limit=0,
    no_mistral=False,
    skip_preprocess=False,
    no_unpaper=False,
    typeset_mode="",
    paper="",
):
    payload = {
        "job": job,
        "pull": False,
        "push": False,
        "lang": lang,
        "threshold": threshold,
        "limit": limit,
        "no_mistral": no_mistral,
        "skip_preprocess": skip_preprocess,
        "no_unpaper": no_unpaper,
        "typeset_mode": typeset_mode,
        "paper": paper,
    }
    urls_to_try = [N8N_WEBHOOK_URL]
    if FALLBACK_N8N_URL and FALLBACK_N8N_URL != N8N_WEBHOOK_URL:
        urls_to_try.append(FALLBACK_N8N_URL)

    last_err = ""
    for target_url in urls_to_try:
        try:
            resp = httpx.post(target_url, json=payload, timeout=N8N_WEBHOOK_TIMEOUT)
            try:
                data = resp.json()
                if target_url != N8N_WEBHOOK_URL:
                    data["via_fallback"] = target_url
                return data
            except Exception:
                last_err = f"n8n returned HTTP {resp.status_code}: {resp.text[:500]}"
        except Exception as e:
            last_err = str(e)
            continue
    return {"ok": False, "error": last_err}


def _probe_system_status() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    now_local = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. UI Host
    ui_status = {
        "id": "ui",
        "name": f"{SITE_NAME} Web Portal (FastAPI)",
        "role": "Upload-Ingress, Job-Verwaltung & Status-Dashboard",
        "status": "healthy",
        "badge": "ONLINE",
        "port": 8080,
        "runtime": f"Python {platform.python_version()}",
        "os": f"{platform.system()} {platform.release()}",
        "hostname": platform.node(),
        "pid": os.getpid(),
        "ingress": INGRESS_LABEL,
    }

    # 2. n8n Engine Probe
    def _check_n8n_endpoint(url: str):
        if not url:
            return False, None, "Keine URL konfiguriert"
        try:
            p = urlparse(url)
            health_url = f"{p.scheme}://{p.netloc}/healthz"
            t0 = time.time()
            resp = httpx.get(health_url, timeout=2.0)
            lat = round((time.time() - t0) * 1000, 1)
            if resp.status_code == 200:
                return True, lat, f"HTTP 200 ({lat} ms)"
            return False, lat, f"HTTP {resp.status_code}"
        except Exception as exc:
            err_str = str(exc)
            if "Name or service not known" in err_str or "Errno -2" in err_str:
                return False, None, "DNS-Fehler: Hostname nicht auflösbar"
            elif "Connection refused" in err_str or "Errno 61" in err_str or "Errno 111" in err_str:
                return False, None, "Verbindung abgelehnt (Port 5678 nicht erreichbar)"
            return False, None, f"Fehler: {err_str[:60]}"

    n8n_ok, n8n_lat, n8n_msg = _check_n8n_endpoint(N8N_WEBHOOK_URL)
    fallback_ok, fallback_lat, fallback_msg = _check_n8n_endpoint(FALLBACK_N8N_URL) if not n8n_ok else (None, None, None)

    n8n_state = "healthy" if n8n_ok else ("warning" if fallback_ok else "error")
    n8n_badge = "ONLINE" if n8n_ok else ("FALLBACK BEREIT" if fallback_ok else "OFFLINE")
    remedy = None
    if not n8n_ok:
        if fallback_ok:
            remedy = f"Primäre URL '{N8N_WEBHOOK_URL}' schlägt fehl, Fallback '{FALLBACK_N8N_URL}' antwortet ({fallback_lat} ms). N8N_WEBHOOK_URL in Docker anpassen."
        else:
            remedy = f"n8n unter weder '{N8N_WEBHOOK_URL}' noch '{FALLBACK_N8N_URL}' erreichbar. Prüfe, ob n8n auf alex.local läuft."

    n8n_status = {
        "id": "n8n",
        "name": "Workflow-Engine (n8n Orchestrator)",
        "role": "Asynchrone Pipeline-Steuerung & Worker-Ausführung",
        "status": n8n_state,
        "badge": n8n_badge,
        "primary_url": N8N_WEBHOOK_URL,
        "primary_ok": n8n_ok,
        "primary_latency_ms": n8n_lat,
        "primary_message": n8n_msg,
        "fallback_url": FALLBACK_N8N_URL,
        "fallback_ok": fallback_ok,
        "fallback_latency_ms": fallback_lat,
        "fallback_message": fallback_msg,
        "workflow_id": "alexandria-pipeline",
        "remedy": remedy
    }

    # 3. Compute Worker (alexandria_worker)
    worker_script = (BASE_DIR / "scripts" / "run_pipeline.sh") if (BASE_DIR / "scripts" / "run_pipeline.sh").exists() else Path("/opt/alexandria/scripts/run_pipeline.sh")
    worker_status = {
        "id": "worker",
        "name": "OCR Compute Worker (alexandria_worker)",
        "role": "Bildvorverarbeitung, OCR-Durchführung, Typst-Neusatz & TEI/EPUB Assembly",
        "status": "healthy" if (n8n_ok or fallback_ok) else "warning",
        "badge": "BEREIT" if (n8n_ok or fallback_ok) else "STANDBY",
        "target": "alex.local (Proxmox Compute Node)",
        "pipeline_script": str(worker_script) if worker_script.exists() else "/opt/alexandria/scripts/run_pipeline.sh",
        "trigger_mechanism": "docker exec via n8n (n8n_run_job.sh)",
        "mode": "On-Demand Container Execution"
    }

    # 4. Storage Subsystem (/data)
    total_b, used_b, free_b = (0, 0, 0)
    try:
        total_b, used_b, free_b = shutil.disk_usage(DATA_DIR)
    except Exception:
        pass

    total_gb = round(total_b / (1024**3), 1)
    used_gb = round(used_b / (1024**3), 1)
    free_gb = round(free_b / (1024**3), 1)
    used_pct = round((used_b / total_b * 100), 1) if total_b > 0 else 0.0

    in_jobs_count = len([d for d in INPUT_DIR.iterdir() if d.is_dir()]) if INPUT_DIR.is_dir() else 0
    in_files_count = len([p for p in INPUT_DIR.glob("*/*.*") if p.suffix.lower() in VALID_IMG_EXTS]) if INPUT_DIR.is_dir() else 0
    proc_prep_count = len(list(PROC_DIR.glob("preprocessed/*/*.png"))) if PROC_DIR.is_dir() else 0
    proc_qc_count = len(list(PROC_DIR.glob("quality/*/*.json"))) if PROC_DIR.is_dir() else 0
    out_rep_count = len(list(REPORTS_DIR.glob("*.pipeline.json"))) if REPORTS_DIR.is_dir() else 0
    out_pdf_count = len(list(PDF_DIR.glob("*.pdf"))) if PDF_DIR.is_dir() else 0
    out_tei_count = len(list(TEI_DIR.glob("*.tei.xml"))) if TEI_DIR.is_dir() else 0
    out_epub_count = len(list(BOOKS_DIR.glob("**/*.epub"))) if BOOKS_DIR.is_dir() else 0
    out_runs_count = sum(len([p for p in d.iterdir() if p.is_dir() and p.name.startswith("run_")]) for d in RUNS_DIR.iterdir() if d.is_dir()) if RUNS_DIR.is_dir() else 0

    storage_status = {
        "id": "storage",
        "name": "Speicher-Subsystem (/data)",
        "role": "Eingangsdaten, Vorverarbeitung, Berichte & Zielformate",
        "status": "healthy" if free_gb > 2.0 else "warning",
        "badge": "ONLINE",
        "base_path": str(DATA_DIR),
        "total_gb": total_gb,
        "used_gb": used_gb,
        "free_gb": free_gb,
        "used_pct": used_pct,
        "counts": {
            "input_jobs": in_jobs_count,
            "input_pages": in_files_count,
            "preprocessed_pages": proc_prep_count,
            "quality_files": proc_qc_count,
            "reports": out_rep_count,
            "pdfs": out_pdf_count,
            "tei_xmls": out_tei_count,
            "epubs": out_epub_count,
            "archived_runs": out_runs_count
        }
    }

    # 5. Tools (Poppler, Typst, Tesseract)
    poppler_which = shutil.which("pdftoppm")
    typst_which = shutil.which("typst")
    tess_which = shutil.which("tesseract")
    tools_status = {
        "id": "tools",
        "name": "Lokale Hilfswerkzeuge & Renderer",
        "role": "PDF-Seitenextraktion, Lokales OCR & Typst-Kompilierung",
        "poppler": {
            "present": bool(poppler_which),
            "path": poppler_which or "poppler-utils im UI-Container",
            "status": "healthy" if poppler_which else "warning"
        },
        "typst": {
            "present": bool(typst_which),
            "path": typst_which or "Im Worker-Container integriert",
            "status": "healthy"
        },
        "tesseract": {
            "present": bool(tess_which),
            "path": tess_which or "Im Worker-Container integriert",
            "status": "healthy"
        }
    }

    # 6. Mistral AI Document OCR
    mistral_key = os.getenv("MISTRAL_API_KEY", "")
    mistral_configured = bool(mistral_key and len(mistral_key) > 5)
    mistral_masked = f"{mistral_key[:4]}...{mistral_key[-4:]}" if mistral_configured else "Nicht konfiguriert"
    mistral_ok = False
    mistral_lat = None
    mistral_msg = "Nicht konfiguriert"
    if mistral_configured:
        try:
            t0 = time.time()
            m_resp = httpx.get("https://api.mistral.ai/v1/models", headers={"Authorization": f"Bearer {mistral_key}"}, timeout=2.5)
            mistral_lat = round((time.time() - t0) * 1000, 1)
            if m_resp.status_code == 200:
                mistral_ok = True
                mistral_msg = f"API autorisiert & erreichbar ({mistral_lat} ms)"
            else:
                mistral_msg = f"HTTP {m_resp.status_code}"
        except Exception as exc:
            mistral_msg = f"Verbindungsfehler: {str(exc)[:60]}"
    mistral_status = {
        "id": "mistral",
        "name": "Cloud Vision AI (Mistral Document AI)",
        "role": "Multimodale Layout-Analyse & Hochpräzisions-OCR (Devanāgarī, Fraktur)",
        "status": "healthy" if mistral_ok else ("warning" if mistral_configured else "offline"),
        "badge": "ONLINE" if mistral_ok else ("KONFIGURIERT" if mistral_configured else "FEHLT"),
        "key_present": mistral_configured,
        "key_masked": mistral_masked,
        "latency_ms": mistral_lat,
        "message": mistral_msg,
        "cost_rate": "0,004 $ pro Seite",
        "model": "mistral-ocr-latest"
    }

    # 7. Stalled Jobs Detection
    stalled_jobs = []
    if INPUT_DIR.is_dir():
        for d in sorted(INPUT_DIR.iterdir()):
            if not d.is_dir():
                continue
            rep = REPORTS_DIR / f"{d.name}.pipeline.json"
            if not rep.exists():
                img_count = len([p for p in d.iterdir() if p.suffix.lower() in VALID_IMG_EXTS])
                if img_count > 0:
                    stalled_jobs.append({
                        "name": d.name,
                        "pages": img_count,
                        "folder": str(d),
                        "modified": datetime.fromtimestamp(d.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    })

    # Overall Status Calculation
    if not n8n_ok and not fallback_ok:
        overall_status = "critical"
        overall_text = "Kritische Störung: Orchestrator nicht erreichbar"
    elif not n8n_ok and fallback_ok:
        overall_status = "warning"
        overall_text = "Beeinträchtigt: n8n nur über Fallback-IP erreichbar"
    elif not mistral_configured:
        overall_status = "warning"
        overall_text = "Warnung: Mistral API Key fehlt"
    elif len(stalled_jobs) > 0:
        overall_status = "warning"
        overall_text = f"Achtung: {len(stalled_jobs)} Job(s) mit ausstehendem Trigger"
    else:
        overall_status = "healthy"
        overall_text = "Alle Systeme betriebsbereit"

    recent_jobs = _list_jobs()[:6]
    featured_job = None
    if stalled_jobs:
        featured_job = stalled_jobs[0]["name"]
    elif recent_jobs:
        featured_job = recent_jobs[0]["name"]

    featured_progress = _get_job_progress(featured_job) if featured_job else None
    all_jobs_progress = {j["name"]: _get_job_progress(j["name"]) for j in recent_jobs}
    if stalled_jobs and stalled_jobs[0]["name"] not in all_jobs_progress:
        all_jobs_progress[stalled_jobs[0]["name"]] = _get_job_progress(stalled_jobs[0]["name"])

    return {
        "timestamp_utc": now.isoformat(),
        "timestamp_local": now_local,
        "overall_status": overall_status,
        "overall_text": overall_text,
        "host": ui_status,
        "ui": ui_status,
        "n8n": n8n_status,
        "worker": worker_status,
        "storage": storage_status,
        "tools": tools_status,
        "mistral": mistral_status,
        "stalled_jobs": stalled_jobs,
        "recent_jobs": recent_jobs,
        "featured_job": featured_job,
        "featured_progress": featured_progress,
        "all_jobs_progress": all_jobs_progress
    }


def _get_job_progress(job: str) -> dict[str, Any]:
    job = _validate_job(job)
    in_dir = INPUT_DIR / job
    pre_dir = PROC_DIR / "preprocessed" / job
    qc_dir = PROC_DIR / "quality" / job
    md_dir = OUT_DIR / "markdown" / job
    rep_file = REPORTS_DIR / f"{job}.pipeline.json"

    rep_data = {}
    if rep_file.exists():
        try:
            rep_data = json.loads(rep_file.read_text())
        except Exception:
            pass

    in_files = [p for p in in_dir.iterdir() if p.suffix.lower() in VALID_IMG_EXTS] if in_dir.is_dir() else []
    pre_files = list(pre_dir.glob("*.png")) if pre_dir.is_dir() else []
    qc_files = list(qc_dir.glob("*.quality.json")) if qc_dir.is_dir() else []
    md_files = list(md_dir.glob("*.md")) if md_dir.is_dir() else []
    sandwich_pdf = PDF_DIR / f"{job}.sandwich.pdf"
    digital_pdf = PDF_DIR / f"{job}.digital.pdf"
    aligned_pdf = PDF_DIR / f"{job}.aligned.pdf"
    if not aligned_pdf.exists():
        aligned_pdf = PDF_DIR / f"{job}.pathb.pdf"
    tei_file = TEI_DIR / f"{job}.tei.xml"
    epub_file = BOOKS_DIR / job / f"{job}.epub"
    if not epub_file.exists():
        epub_alt = OUT_DIR / "books" / f"{job}.epub"
        if epub_alt.exists():
            epub_file = epub_alt

    pages_total = rep_data.get("pages_total") or len(in_files) or len(pre_files) or 1
    mistral_ok = rep_data.get("mistral_ok", len(md_files))
    pass_n = rep_data.get("pass", 0)
    fail_n = rep_data.get("fail", 0)
    has_report = rep_file.exists()

    stages = []

    # 1. Ingress & Seitenbereitstellung
    s1_done = len(in_files) > 0 or has_report
    s1_dur = round(max(1.0, len(in_files) * 0.25), 1)
    stages.append({
        "id": 1,
        "name": "Ingress & Seitenextraktion",
        "tool": "pdftoppm (Poppler)",
        "status": "completed" if s1_done else "pending",
        "progress": 100 if s1_done else 0,
        "info": f"{len(in_files) or pages_total} Einzelseite(n) bereitgestellt (300 DPI)",
        "duration_str": f"{s1_dur} s" if s1_done else f"~{s1_dur} s",
        "seconds": s1_dur
    })

    # 2. Bildvorverarbeitung
    s2_done = has_report or (len(pre_files) >= pages_total and pages_total > 0)
    s2_running = not s2_done and len(pre_files) > 0
    s2_prog = 100 if s2_done else (round((len(pre_files) / pages_total) * 100) if pages_total else 0)
    s2_dur = round(max(1.0, pages_total * 0.8), 1)
    stages.append({
        "id": 2,
        "name": "Bildvorverarbeitung (Entzerrung)",
        "tool": "ImageMagick & Unpaper",
        "status": "completed" if s2_done else ("running" if s2_running else "pending"),
        "progress": s2_prog,
        "info": f"{len(pre_files)} von {pages_total} Seiten entzerrt" if (s2_running or len(pre_files) > 0) else f"{pages_total} Seiten eingeplant (Deskew/Binarisierung)",
        "duration_str": f"{s2_dur} s" if s2_done else f"~{s2_dur} s",
        "seconds": s2_dur
    })

    # 3. Tesseract OCR & Quality-Gate
    s3_done = has_report or (len(qc_files) >= pages_total and pages_total > 0)
    s3_running = not s3_done and len(qc_files) > 0
    s3_prog = 100 if s3_done else (round((len(qc_files) / pages_total) * 100) if pages_total else 0)
    s3_dur = round(max(1.5, pages_total * 1.0), 1)
    threshold = rep_data.get("threshold", 100)
    stages.append({
        "id": 3,
        "name": "Tesseract OCR & Konfidenz-Gate",
        "tool": "Tesseract 5 (deu+eng+san)",
        "status": "completed" if s3_done else ("running" if s3_running else "pending"),
        "progress": s3_prog,
        "info": f"PASS: {pass_n}, FAIL: {fail_n} (Schwellenwert {threshold} %)" if has_report else f"{len(qc_files)} von {pages_total} Seiten ausgewertet",
        "duration_str": f"{s3_dur} s" if s3_done else f"~{s3_dur} s",
        "seconds": s3_dur
    })

    # 4. Mistral Document AI Cloud Fallback
    s4_done = has_report or (len(md_files) >= mistral_ok and mistral_ok > 0)
    s4_running = not s4_done and len(md_files) > 0
    s4_prog = 100 if s4_done else (round((len(md_files) / max(1, mistral_ok)) * 100) if mistral_ok else 0)
    s4_dur = round(max(1.5, (mistral_ok or pages_total) * 1.8), 1)
    cost_usd = round((mistral_ok or 0) * 0.004, 4)
    stages.append({
        "id": 4,
        "name": "Cloud Vision AI (Mistral OCR)",
        "tool": "mistral-ocr-latest",
        "status": "completed" if s4_done else ("running" if s4_running else "pending"),
        "progress": s4_prog,
        "info": f"{mistral_ok} Seiten erfasst (Fremdkosten: ${cost_usd})" if has_report else f"{len(md_files)} Seiten hochauflösend analysiert",
        "duration_str": f"{s4_dur} s" if s4_done else f"~{s4_dur} s",
        "seconds": s4_dur
    })

    # 5. Sandwich-PDF Assembly
    s5_done = sandwich_pdf.exists() or has_report
    s5_dur = round(max(2.0, min(15.0, pages_total * 0.4 + 3.0)), 1)
    pdf_kb = round(sandwich_pdf.stat().st_size / 1024, 1) if sandwich_pdf.exists() else 0
    stages.append({
        "id": 5,
        "name": "Sandwich-PDF & Sidecar Assembly",
        "tool": "PyMuPDF / assemble_sandwich.py",
        "status": "completed" if s5_done else "pending",
        "progress": 100 if s5_done else 0,
        "info": f"Doppellagiges PDF ({pdf_kb} KB) & Text-Sidecar" if sandwich_pdf.exists() else "Unsichtbare OCR-Textebene über Faksimile",
        "duration_str": f"{s5_dur} s" if s5_done else f"~{s5_dur} s",
        "seconds": s5_dur
    })

    # 6. Typst Digital-Neusatz & TEI-P5
    s6_done = digital_pdf.exists() or tei_file.exists() or has_report
    s6_dur = round(max(2.0, min(10.0, pages_total * 0.2 + 2.0)), 1)
    digi_kb = round(digital_pdf.stat().st_size / 1024, 1) if digital_pdf.exists() else 0
    stages.append({
        "id": 6,
        "name": "Typst Neusatz & TEI-P5 XML",
        "tool": "Typst CLI & TEI-P5 Generator",
        "status": "completed" if s6_done else "pending",
        "progress": 100 if s6_done else 0,
        "info": f"Typst PDF ({digi_kb} KB) & TEI-XML Schema" if s6_done else "Semantischer Neusatz mit Garamond & Devanāgarī",
        "duration_str": f"{s6_dur} s" if s6_done else f"~{s6_dur} s",
        "seconds": s6_dur
    })

    # 7. Post-Assembly Textlayer-Korrektur (In-PDF)
    s7_done = aligned_pdf.exists() or has_report
    s7_dur = round(max(2.0, min(12.0, pages_total * 0.3 + 3.0)), 1)
    aligned_kb = round(aligned_pdf.stat().st_size / 1024, 1) if aligned_pdf.exists() else 0
    stages.append({
        "id": 7,
        "name": "Post-Assembly Textlayer-Korrektur (In-PDF)",
        "tool": "align_mistral_pdf.py",
        "status": "completed" if s7_done else "pending",
        "progress": 100 if s7_done else 0,
        "info": f"KI-synchronisiertes Faksimile ({aligned_kb} KB)" if aligned_pdf.exists() else "Präzisions-Token-Austausch im PDF Content-Stream",
        "duration_str": f"{s7_dur} s" if s7_done else f"~{s7_dur} s",
        "seconds": s7_dur
    })

    # 8. EPUB 3 & Report
    s8_done = has_report
    s8_dur = round(max(1.0, min(8.0, pages_total * 0.1 + 1.5)), 1)
    epub_name = epub_file.name if epub_file.exists() else f"{job}.epub"
    stages.append({
        "id": 8,
        "name": "EPUB 3 & Pipeline-Auditbericht",
        "tool": "export_epub.py & Pipeline Logger",
        "status": "completed" if s8_done else "pending",
        "progress": 100 if s8_done else 0,
        "info": f"Erfolgreich abgeschlossen ({epub_name})" if has_report else "Archiv-E-Book & JSON-Qualitätsaudit",
        "duration_str": f"{s8_dur} s" if s8_done else f"~{s8_dur} s",
        "seconds": s8_dur
    })

    total_sec = sum(s["seconds"] for s in stages)
    completed_stages = sum(1 for s in stages if s["status"] == "completed")
    overall_progress = round((completed_stages / len(stages)) * 100)

    current_stage = "Vollständig abgeschlossen"
    status_type = "completed"
    if not has_report:
        if s1_done and not s2_running and not s2_done:
            current_stage = "Wartet auf Pipeline-Trigger (Bereitgestellt)"
            status_type = "waiting"
        else:
            status_type = "running"
            for s in stages:
                if s["status"] in ("running", "pending"):
                    current_stage = f"Stufe {s['id']}: {s['name']}"
                    break

    art = _get_job_artifacts(job)
    runs = _list_job_runs(job)

    return {
        "job": job,
        "status_type": status_type,
        "has_report": has_report,
        "pages_total": pages_total,
        "overall_progress": overall_progress,
        "completed_stages": completed_stages,
        "total_stages": len(stages),
        "current_stage": current_stage,
        "current_threshold": rep_data.get("threshold", 100),
        "current_lang": rep_data.get("lang", "deu+eng"),
        "current_pass": pass_n,
        "current_fail": fail_n,
        "current_mistral_ok": mistral_ok,
        "estimated_total_seconds": total_sec,
        "estimated_total_str": f"{int(total_sec // 60)} Min. {int(total_sec % 60)} s" if total_sec >= 60 else f"{round(total_sec, 1)} s",
        "stages": stages,
        "artifacts": art,
        "runs": runs,
        "runs_count": len(runs),
        "zip_download_url": f"/jobs/{job}/download-zip"
    }


def _safe_path(base: Path, user_path: Path | str) -> Path:
    """Verifiziert, dass der aufgelöste Pfad innerhalb der angegebenen Basis liegt."""
    base_res = base.resolve()
    resolved = (base_res / user_path).resolve()
    if not resolved.is_relative_to(base_res):
        raise ValueError("path traversal blocked")
    return resolved


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def landing(request: Request):
    user = _get_current_user(request)
    if user.get("is_authenticated"):
        return RedirectResponse(url="/dashboard", status_code=302)
    jobs = _list_jobs()
    total_pages = sum(j.get("pages_total", j.get("input_pages", 0)) for j in jobs)
    total_mistral = sum(j.get("mistral_ok", 0) for j in jobs)
    return _render_template(request, "landing.html", {
        "jobs": jobs[:6],
        "total_jobs": len(jobs),
        "total_pages": total_pages,
        "total_mistral": total_mistral
    })


@app.api_route("/landing", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def landing_direct(request: Request):
    jobs = _list_jobs()
    total_pages = sum(j.get("pages_total", j.get("input_pages", 0)) for j in jobs)
    total_mistral = sum(j.get("mistral_ok", 0) for j in jobs)
    return _render_template(request, "landing.html", {
        "jobs": jobs[:6],
        "total_jobs": len(jobs),
        "total_pages": total_pages,
        "total_mistral": total_mistral
    })


@app.api_route("/dashboard", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def dashboard(request: Request):
    current_user = _get_current_user(request)
    all_jobs = _list_jobs()

    # Rollenbasierte Sichtbarkeit:
    # Administratoren sehen alle Aufträge.
    # Reguläre Benutzer sehen ihre zugewiesenen Aufträge sowie unzugewiesene Vorlagen.
    if current_user.get("is_admin"):
        visible_jobs = all_jobs
    else:
        u_user = current_user.get("user", "").strip().lower()
        u_email = current_user.get("email", "").strip().lower()
        visible_jobs = [
            j for j in all_jobs
            if not j.get("assigned_to") or j.get("assigned_to", "").strip().lower() in {u_user, u_email}
        ]

    staged_jobs = [j for j in visible_jobs if j.get("is_staged")]
    completed_jobs = [j for j in visible_jobs if not j.get("is_staged")]

    return _render_template(request, "dashboard.html", {
        "jobs": visible_jobs,
        "staged_jobs": staged_jobs,
        "completed_jobs": completed_jobs,
        "current_user": current_user,
    })


@app.api_route("/status", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def status_page(request: Request):
    data = await asyncio.to_thread(_probe_system_status)
    requested_job = request.query_params.get("job")
    if requested_job and requested_job in data.get("all_jobs_progress", {}):
        data["featured_job"] = requested_job
        data["featured_progress"] = data["all_jobs_progress"][requested_job]
    return _render_template(request, "status.html", {
        "status_data": data
    })


@app.api_route("/api/system/status", methods=["GET", "HEAD"])
async def api_system_status():
    data = await asyncio.to_thread(_probe_system_status)
    return JSONResponse(data)


@app.api_route("/api/jobs/{job}/progress", methods=["GET", "HEAD"])
async def api_job_progress(job: str):
    job = _validate_job(job)
    prog = await asyncio.to_thread(_get_job_progress, job)
    return JSONResponse(prog)


@app.api_route("/portal", methods=["GET", "HEAD"])
async def portal_redirect():
    return RedirectResponse(url="/dashboard", status_code=302)


@app.api_route("/login", methods=["GET", "HEAD"])
async def login_redirect():
    if AUTH_LOGIN_URL:
        return RedirectResponse(url=AUTH_LOGIN_URL, status_code=302)
    return RedirectResponse(url="/upload", status_code=302)


@app.api_route("/logout", methods=["GET", "HEAD"])
async def logout_redirect():
    if AUTH_LOGIN_URL:
        logout_base = AUTH_LOGIN_URL.split("?")[0].rstrip("/")
        if not logout_base.endswith("/logout"):
            logout_base = logout_base + "/logout"
        return RedirectResponse(url=f"{logout_base}?rd={PUBLIC_URL}/", status_code=302)
    return RedirectResponse(url="/", status_code=302)


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    data = await asyncio.to_thread(_probe_system_status)
    return {
        "status": data["overall_status"],
        "service": SITE_NAME,
        "timestamp": data["timestamp_utc"],
        "n8n": data["n8n"]["badge"],
        "storage_free_gb": data["storage"]["free_gb"],
        "stalled_jobs": len(data["stalled_jobs"]),
        "data_dir": str(DATA_DIR),
        "n8n_url": N8N_WEBHOOK_URL,
    }


logger = logging.getLogger("alexandria_ui")


def _extract_pdf(pdf_path: Path, target_dir: Path, stem: str, dpi: int = 300) -> list[str]:
    """Extrahiert Seiten eines Multi-Page PDFs als PNG via pdftoppm mit Timeout."""
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", stem).strip("_") or "page"
    prefix = target_dir / clean_stem
    cmd = ["pdftoppm", "-png", "-r", str(dpi), str(pdf_path), str(prefix)]
    try:
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise RuntimeError("pdftoppm Zeitüberschreitung (120 s)")
    if res.returncode != 0:
        err = res.stderr.strip() or res.stdout.strip()
        logger.error(f"pdftoppm fehlgeschlagen: {err}")
        raise RuntimeError(f"pdftoppm Fehler: {err}")
    pages = sorted([p.name for p in target_dir.glob(f"{clean_stem}-*.png")])
    return pages


def _extract_zip(zip_path: Path, target_dir: Path, dpi: int = 300) -> list[str]:
    """Entpackt Bilddateien und PDFs aus einem ZIP-Archiv mit Schutz gegen ZIP-Bomben."""
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        infolist = zf.infolist()
        if len(infolist) > MAX_ZIP_ENTRIES:
            raise ValueError(f"ZIP-Archiv enthält zu viele Einträge ({len(infolist)} > {MAX_ZIP_ENTRIES})")
        total_uncompressed = sum(m.file_size for m in infolist)
        if total_uncompressed > MAX_ZIP_UNCOMPRESSED:
            raise ValueError(f"ZIP-Archiv entpackt überschreitet Limit ({total_uncompressed // (1024*1024)} MB > 1024 MB)")

        for member in infolist:
            if member.is_dir():
                continue
            fname = Path(member.filename).name
            if not fname or fname.startswith(".") or fname.startswith("__MACOSX"):
                continue
            ext = Path(fname).suffix.lower()
            if ext in VALID_IMG_EXTS:
                dest = target_dir / fname
                with zf.open(member) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                extracted.append(dest.name)
            elif ext == ".pdf":
                temp_pdf = target_dir / f"_temp_{fname}"
                with zf.open(member) as src, open(temp_pdf, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    pdf_pages = _extract_pdf(temp_pdf, target_dir, stem=Path(fname).stem, dpi=dpi)
                    extracted.extend(pdf_pages)
                finally:
                    temp_pdf.unlink(missing_ok=True)
    return sorted(extracted)


def parse_toc_content(raw: str) -> list[list[Any]]:
    """Parse hierarchical TOC from JSON or indented/bulleted/dot-leader text."""
    raw = (raw or "").strip()
    if not raw:
        return []

    # 1. Try JSON with silent trailing-comma auto-repair
    if raw.startswith("["):
        try:
            cleaned = re.sub(r",\s*([\]}])", r"\1", raw)
            data = json.loads(cleaned)
            valid = []
            for item in data:
                if isinstance(item, (list, tuple)) and len(item) >= 3:
                    lvl = int(item[0])
                    title = str(item[1]).strip()
                    page = int(item[2])
                    if title and page >= 1:
                        valid.append([lvl, title, page])
            if valid:
                return valid
        except Exception:
            pass

    # 2. Line-by-line smart parser (Plaintext, Tabs, Dot-leaders, Markdown #)
    entries = []
    lines = raw.splitlines()
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("//") or (s.startswith("#") and not re.search(r"\d+$", s)):
            continue

        # Format A: Markdown header style "# Title 1" or "## Title ... 15"
        m_md = re.match(r"^(#+)\s*(.*?)[.\s\t]+(\d+)$", s)
        if m_md:
            lvl = len(m_md.group(1))
            title = m_md.group(2).strip(". \t-")
            page = int(m_md.group(3))
            if title and page >= 1:
                entries.append([lvl, title, page])
            continue

        # Determine level based on indentation (2 spaces or 1 tab = 1 level deeper)
        leading_spaces = len(line) - len(line.lstrip(" "))
        leading_tabs = len(line) - len(line.lstrip("\t"))
        indent_lvl = 1 + max(leading_spaces // 2, leading_tabs)

        # Format B: Numbered section prefix e.g. "1.2.3 Title 45" or "1. Einleitung 1"
        m_num = re.match(r"^(\d+(?:\.\d+)*\.?)\s*(.*?)[.\s\t]+(\d+)$", s)
        if m_num:
            prefix_dots = m_num.group(1).rstrip(".").count(".")
            lvl = max(indent_lvl, prefix_dots + 1)
            title = f"{m_num.group(1)} {m_num.group(2)}".strip(". \t-")
            page = int(m_num.group(3))
            if title and page >= 1:
                entries.append([lvl, title, page])
            continue

        # Format C: General "Title ... Page" or "Title [tab] Page"
        m_gen = re.match(r"^(.*?)[.\s\t_-]+(\d+)$", s)
        if m_gen:
            title = m_gen.group(1).strip(". \t-")
            page = int(m_gen.group(2))
            if title and page >= 1:
                entries.append([indent_lvl, title, page])
            continue

    return entries


@app.api_route("/scan", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def scan_portal_redirect():
    """Weiterleitung auf das Scan-Portal."""
    return RedirectResponse(url="/upload", status_code=302)


@app.api_route("/toc", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def toc_studio_page(request: Request):
    """Dedizierte Subpage: PDF TOC & Outline Studio (100% lokal, 0 Fremdkosten)."""
    return _render_template(request, "toc_studio.html", {})


def _inspect_pdf_bytes(content: bytes) -> dict[str, Any]:
    """Synchronously inspect a PDF buffer and detect a TOC structure suggestion."""
    with pymupdf.open(stream=content, filetype="pdf") as doc:
        total_pages = len(doc)
        meta = dict(doc.metadata or {})
        detected_toc, toc_source = detect_pdf_toc_structure(doc)
    formatted_text = format_toc_entries(detected_toc)
    return {
        "total_pages": total_pages,
        "title": meta.get("title") or "",
        "author": meta.get("author") or "",
        "subject": meta.get("subject") or "",
        "keywords": meta.get("keywords") or "",
        "toc_source": toc_source,
        "formatted_text": formatted_text,
        "toc_count": len(detected_toc),
    }


@app.post("/toc/inspect")
async def toc_inspect_pdf(pdf_file: UploadFile = File(...)):
    """Liest ein PDF und extrahiert Metadaten, Seitenzahl und erkannte Gliederungsstruktur."""
    if not pymupdf or detect_pdf_toc_structure is None or format_toc_entries is None:
        return JSONResponse({"ok": False, "error": "PyMuPDF ist auf diesem Server nicht verfügbar."}, status_code=500)
    try:
        content = await pdf_file.read()
        if not content:
            return JSONResponse({"ok": False, "error": "Leere Datei empfangen."}, status_code=400)
        info = await asyncio.to_thread(_inspect_pdf_bytes, content)

        return JSONResponse({
            "ok": True,
            "filename": pdf_file.filename,
            "size_bytes": len(content),
            "size_mb": round(len(content) / (1024 * 1024), 2),
            **info,
        })
    except Exception as e:
        logger.exception("Fehler beim Inspizieren des PDFs")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)


@app.post("/toc/inject")
async def toc_inject_pdf(
    pdf_file: UploadFile = File(...),
    toc_content: str = Form(""),
    title: str = Form(""),
    author: str = Form(""),
    subject: str = Form(""),
    keywords: str = Form(""),
    roman_end: str = Form(""),
    arabic_start: str = Form(""),
):
    """Injiziert hierarchische Lesezeichen, Metadaten und Paginierung in ein PDF (100% lokal, 0 Fremdkosten)."""
    if not pymupdf:
        return JSONResponse({"ok": False, "error": "PyMuPDF ist auf diesem Server nicht verfügbar."}, status_code=500)

    t0 = time.time()
    try:
        content = await pdf_file.read()
        if not content:
            return JSONResponse({"ok": False, "error": "Leere PDF-Datei erhalten."}, status_code=400)

        toc_entries = parse_toc_content(toc_content)

        doc = pymupdf.open(stream=content, filetype="pdf")
        total_pages = len(doc)

        # 1. Metadaten aktualisieren
        meta = doc.metadata or {}
        if title.strip():
            meta["title"] = title.strip()
        if author.strip():
            meta["author"] = author.strip()
        if subject.strip():
            meta["subject"] = subject.strip()
        if keywords.strip():
            meta["keywords"] = keywords.strip()
        meta["producer"] = "AlexandriaSandwich TOC Studio (PyMuPDF - 100% local, zero cost)"
        doc.set_metadata(meta)

        # 2. Paginierung / Page Labels
        r_end = int(roman_end) if roman_end.strip().isdigit() else None
        a_start = int(arabic_start) if arabic_start.strip().isdigit() else None
        if r_end is not None and a_start is not None:
            labels = [
                {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                {"startpage": max(0, a_start - 1), "prefix": "", "style": "D", "firstpagenum": 1},
            ]
            doc.set_page_labels(labels)

        # 3. Lesezeichen validieren & setzen
        valid_toc = []
        for entry in toc_entries:
            lvl, name, page_num = entry[0], entry[1], entry[2]
            if 1 <= page_num <= total_pages:
                valid_toc.append([lvl, name, page_num])
            else:
                logger.warning(f"TOC Eintrag '{name}' p.{page_num} liegt außerhalb [1..{total_pages}]")

        valid_toc = normalize_toc_hierarchy(valid_toc)
        doc.set_toc(valid_toc)

        # 4. Speichern in sicherem Session-Verzeichnis
        token = uuid.uuid4().hex[:12]
        session_dir = TOC_STUDIO_DIR / token
        session_dir.mkdir(parents=True, exist_ok=True)

        orig_stem = Path(pdf_file.filename or "document").stem
        clean_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", orig_stem).strip("_") or "document"
        out_name = f"{clean_stem}_outline.pdf"
        out_file = session_dir / out_name

        doc.save(
            str(out_file),
            deflate=True,
            garbage=3,
            clean=True,
        )
        doc.close()

        duration_ms = round((time.time() - t0) * 1000)
        file_size_mb = round(out_file.stat().st_size / (1024 * 1024), 2)

        return JSONResponse({
            "ok": True,
            "token": token,
            "filename": out_name,
            "download_url": f"/toc/download/{token}/{out_name}",
            "total_pages": total_pages,
            "toc_count": len(valid_toc),
            "file_size_mb": file_size_mb,
            "duration_ms": duration_ms
        })
    except Exception as e:
        logger.exception("Fehler bei TOC-Injektion")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/toc/download/{token}/{filename}")
async def toc_download_file(token: str, filename: str):
    """Liefert das injizierte PDF zum Download aus."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", token):
        raise HTTPException(status_code=400, detail="Ungültiger Token")
    clean_filename = Path(filename).name
    if not clean_filename or clean_filename != filename:
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname")
    target_dir = TOC_STUDIO_DIR / token
    try:
        target_file = _safe_path(target_dir, clean_filename)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal blocked")
    if not target_file.is_file():
        return HTMLResponse("<h1>Datei nicht gefunden oder abgelaufen.</h1>", status_code=404)
    return FileResponse(
        str(target_file),
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition("attachment", clean_filename)}
    )


@app.get("/upload", response_class=HTMLResponse)
async def upload_form(request: Request):
    jobs = _list_jobs()
    total_cost = sum(j.get("mistral_cost_usd", 0.0) for j in jobs)
    return _render_template(request, "upload.html", {
        "result": None,
        "recent_jobs": jobs[:6],
        "total_mistral_cost": round(total_cost, 4),
    })


@app.post("/upload")
async def upload_submit(
    request: Request,
    job: str = Form(...),
    job_title: str = Form(""),
    author: str = Form(""),
    assigned_to: str = Form(""),
    stage_only: bool = Form(False),
    lang: str = Form("deu+eng"),
    threshold: int = Form(100),
    limit: int = Form(0),
    dpi: int = Form(300),
    no_mistral: bool = Form(False),
    no_unpaper: bool = Form(False),
    skip_preprocess: bool = Form(False),
    trigger: bool = Form(False),
    typeset_mode: str = Form("reconstructed_1to1"),
    paper: str = Form(""),
    target_edition: str = Form("all"),
    despeckle_mode: str = Form("safe_philological"),
    spread_mode: str = Form("auto"),
    font_family: str = Form("stix"),
    body_start_page: int = Form(1),
    title_page_style: str = Form("birchville"),
    colophon_blank: bool = Form(False),
    files: list[UploadFile] = File(...),
):
    _check_csrf_origin(request)
    job = _validate_job(job)
    lang = _validate_lang(lang)
    typeset_mode = _validate_typeset_mode(typeset_mode)
    paper = _validate_paper(paper)
    job_dir = INPUT_DIR / job
    job_dir.mkdir(parents=True, exist_ok=True)

    current_user = _get_current_user(request)
    eff_assigned = assigned_to.strip()
    if not eff_assigned and not current_user.get("is_admin"):
        eff_assigned = current_user.get("user") or current_user.get("email") or ""

    if stage_only:
        trigger = False

    # Save job configuration options
    job_options = {
        "job": job,
        "job_title": job_title.strip() or job,
        "author": author.strip(),
        "assigned_to": eff_assigned,
        "is_staged": stage_only or not trigger,
        "status": "VORBEREITET" if (stage_only or not trigger) else "IN_ARBEIT",
        "created_by": current_user.get("user", "admin"),
        "lang": lang,
        "threshold": threshold,
        "limit": limit,
        "dpi": dpi,
        "no_mistral": no_mistral,
        "no_unpaper": no_unpaper,
        "skip_preprocess": skip_preprocess,
        "typeset_mode": typeset_mode,
        "paper": paper,
        "target_edition": target_edition,
        "despeckle_mode": despeckle_mode,
        "spread_mode": spread_mode,
        "font_family": font_family,
        "body_start_page": body_start_page,
        "title_page_style": title_page_style,
        "colophon_blank": colophon_blank,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        (job_dir / "job_options.json").write_text(json.dumps(job_options, indent=2, ensure_ascii=False))
    except Exception as e:
        logging.warning("Could not write job_options.json: %s", e)
    _write_job_config(job_dir, job_options)

    saved = []
    notes = []

    for f in files:
        if not f.filename:
            continue
        clean_name = Path(f.filename).name
        ext = Path(clean_name).suffix.lower()
        if ext == ".pdf":
            # Originales PDF als Quelle sichern
            pdf_path = job_dir / f"source_{clean_name}"
            await _save_upload_file(f, pdf_path)
            try:
                pages = await asyncio.to_thread(_extract_pdf, pdf_path, job_dir, Path(clean_name).stem, dpi)
                saved.extend(pages)
                notes.append(f"PDF '{clean_name}' zerlegt in {len(pages)} Einzelseite(n) ({dpi} DPI)")
            except Exception as e:
                notes.append(f"Fehler bei PDF-Extraktion von '{clean_name}': {e}")
        elif ext == ".zip":
            zip_path = job_dir / f"_temp_{uuid.uuid4().hex[:8]}_{clean_name}"
            await _save_upload_file(f, zip_path)
            try:
                items = await asyncio.to_thread(_extract_zip, zip_path, job_dir, dpi)
                saved.extend(items)
                notes.append(f"ZIP-Archiv '{clean_name}' entpackt: {len(items)} Seite(n) bereitgestellt")
            except Exception as e:
                notes.append(f"Fehler bei ZIP-Entpacken von '{clean_name}': {e}")
            finally:
                zip_path.unlink(missing_ok=True)
        elif ext in VALID_IMG_EXTS:
            dest = job_dir / clean_name
            await _save_upload_file(f, dest)
            saved.append(dest.name)
        else:
            notes.append(f"Format nicht unterstützt und übersprungen: '{clean_name}'")

    result = {
        "saved": saved,
        "notes": notes,
        "job": job,
        "triggered": False,
        "has_report": False,
        "mistral_pages": 0,
        "mistral_cost_usd": 0.0,
        "cost_per_page_usd": 0.004,
        "tesseract_pass": 0,
        "tesseract_fail": 0,
        "pages_total": len(saved),
    }

    if trigger and len(saved) > 0:
        n8n_resp = _trigger_n8n(
            job,
            lang=lang,
            threshold=threshold,
            limit=limit,
            no_mistral=no_mistral,
            skip_preprocess=skip_preprocess,
            no_unpaper=no_unpaper,
            typeset_mode=typeset_mode,
            paper=paper,
        )
        result["triggered"] = True
        result["n8n_response"] = n8n_resp

        # Check ob Report unmittelbar vorliegt (z. B. synchrone Pipeline)
        report_path = (OUT_DIR / job / f"{job}.pipeline.json") if (OUT_DIR / job / f"{job}.pipeline.json").exists() else (REPORTS_DIR / f"{job}.pipeline.json")
        if report_path.exists():
            try:
                rep = json.loads(report_path.read_text())
                result["has_report"] = True
                result["pages_total"] = rep.get("pages_total", len(saved))
                result["tesseract_pass"] = rep.get("pass", 0)
                result["tesseract_fail"] = rep.get("fail", 0)
                m_ok = rep.get("mistral_ok", 0)
                result["mistral_pages"] = m_ok
                result["mistral_cost_usd"] = round(m_ok * 0.004, 4)
            except Exception:
                pass

    jobs = _list_jobs()
    total_cost = sum(j.get("mistral_cost_usd", 0.0) for j in jobs)
    return _render_template(request, "upload.html", {
        "result": result,
        "recent_jobs": jobs[:6],
        "total_mistral_cost": round(total_cost, 4),
    })


@app.get("/api/jobs/{job}/status")
async def job_status_api(job: str):
    job = _validate_job(job)
    report_path = (OUT_DIR / job / f"{job}.pipeline.json") if (OUT_DIR / job / f"{job}.pipeline.json").exists() else (REPORTS_DIR / f"{job}.pipeline.json")
    in_dir = INPUT_DIR / job
    input_pages = len([p for p in in_dir.iterdir() if p.suffix.lower() in VALID_IMG_EXTS]) if in_dir.is_dir() else 0
    if not report_path.exists():
        return {
            "job": job,
            "status": "PROCESSING",
            "has_report": False,
            "input_pages": input_pages,
            "tesseract_pass": 0,
            "tesseract_fail": 0,
            "mistral_pages": 0,
            "mistral_cost_usd": 0.0,
            "cost_per_page_usd": 0.004,
        }
    try:
        report = json.loads(report_path.read_text())
    except Exception as e:
        return {"job": job, "status": "ERROR", "error": str(e)}

    mistral_pages = report.get("mistral_ok", 0)
    cost_usd = round(mistral_pages * 0.004, 4)
    pages_total = report.get("pages_total", input_pages)
    pass_pages = report.get("pass", 0)
    fail_pages = report.get("fail", 0)

    return {
        "job": job,
        "status": "COMPLETED",
        "has_report": True,
        "pages_total": pages_total,
        "tesseract_pass": pass_pages,
        "tesseract_fail": fail_pages,
        "mistral_pages": mistral_pages,
        "mistral_cost_usd": cost_usd,
        "cost_per_page_usd": 0.004,
        "modified": datetime.fromtimestamp(report_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }


@app.post("/jobs/{job}/trigger")
async def trigger_job(request: Request, job: str):
    _check_csrf_origin(request)
    job = _validate_job(job)
    current_user = _get_current_user(request)
    saved_opts = _get_job_options(job)

    if not _check_job_access(saved_opts, current_user, action="trigger"):
        assigned = saved_opts.get("assigned_to") or "einem anderen Benutzer"
        raise HTTPException(
            status_code=403,
            detail=f"Zugriff verweigert: Auftrag '{job}' ist {assigned} zugeordnet.",
        )

    if not await _acquire_job_lock(job):
        raise HTTPException(
            status_code=409,
            detail=f"Job '{job}' wird bereits ausgeführt. Bitte warten Sie auf den Abschluss.",
        )

    try:
        lang = "deu+eng"
        threshold = 100
        limit = 0
        no_mistral = False
        no_unpaper = False
        skip_preprocess = False
        typeset_mode = ""
        paper = ""

        # Parse from Query Params, Form or JSON Body uniformly
        raw_params: dict[str, Any] = dict(request.query_params)
        ct = request.headers.get("content-type", "")
        if "application/json" in ct:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    raw_params.update(body)
            except Exception:
                pass
        elif "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
            try:
                form = await request.form()
                raw_params.update(dict(form))
            except Exception:
                pass

        if "lang" in raw_params:
            lang = _validate_lang(str(raw_params["lang"]))
        elif saved_opts.get("lang"):
            lang = _validate_lang(str(saved_opts["lang"]))

        if "threshold" in raw_params:
            threshold = _validate_threshold(raw_params["threshold"])
        elif "threshold" in saved_opts:
            threshold = _validate_threshold(saved_opts["threshold"])

        if "limit" in raw_params:
            limit = _validate_limit(raw_params["limit"])
        elif "limit" in saved_opts:
            limit = _validate_limit(saved_opts["limit"])

        from_ui = "_from_ui" in raw_params

        if "no_mistral" in raw_params:
            no_mistral = str(raw_params["no_mistral"]).lower() in ("1", "true", "yes", "on")
        elif not from_ui and "no_mistral" in saved_opts:
            no_mistral = bool(saved_opts["no_mistral"])

        if "no_unpaper" in raw_params:
            no_unpaper = str(raw_params["no_unpaper"]).lower() in ("1", "true", "yes", "on")
        elif not from_ui and "no_unpaper" in saved_opts:
            no_unpaper = bool(saved_opts["no_unpaper"])

        if "skip_preprocess" in raw_params:
            skip_preprocess = str(raw_params["skip_preprocess"]).lower() in ("1", "true", "yes", "on")
        elif not from_ui and "skip_preprocess" in saved_opts:
            skip_preprocess = bool(saved_opts["skip_preprocess"])

        if "typeset_mode" in raw_params:
            typeset_mode = _validate_typeset_mode(raw_params["typeset_mode"])
        elif saved_opts.get("typeset_mode"):
            typeset_mode = _validate_typeset_mode(saved_opts["typeset_mode"])

        if "paper" in raw_params:
            paper = _validate_paper(raw_params["paper"])
        elif saved_opts.get("paper"):
            paper = _validate_paper(saved_opts["paper"])

        # Update job options with execution metadata
        opt_path = (INPUT_DIR / job / "job_options.json") if (INPUT_DIR / job).is_dir() else (OUT_DIR / job / "job_options.json")
        if saved_opts:
            saved_opts["lang"] = lang
            saved_opts["threshold"] = threshold
            saved_opts["limit"] = limit
            saved_opts["no_mistral"] = no_mistral
            saved_opts["no_unpaper"] = no_unpaper
            saved_opts["skip_preprocess"] = skip_preprocess
            saved_opts["typeset_mode"] = typeset_mode
            saved_opts["paper"] = paper
            saved_opts["triggered_by"] = current_user.get("user") or "anonymous"
            saved_opts["triggered_by_email"] = current_user.get("email") or ""
            saved_opts["triggered_at"] = datetime.now(timezone.utc).isoformat()
            saved_opts["status"] = "IN_ARBEIT"
            saved_opts["is_staged"] = False
            try:
                opt_path.write_text(json.dumps(saved_opts, indent=2, ensure_ascii=False))
            except Exception:
                pass
            _write_job_config(INPUT_DIR / job, saved_opts)

        # Vor Re-Run: bisherigen Lauf automatisch archivieren, falls Artefakte vorhanden sind
        current_art = _get_job_artifacts(job)
        if current_art.get("has_any"):
            archived_id = _archive_current_run(
                job,
                note=f"Snapshot vor Re-Run (Threshold {threshold}%, {lang})"
            )
            logging.info(f"Job '{job}': Aktueller Stand archiviert als '{archived_id}'")

        resp = await asyncio.to_thread(
            _trigger_n8n,
            job,
            lang=lang,
            threshold=threshold,
            limit=limit,
            no_mistral=no_mistral,
            skip_preprocess=skip_preprocess,
            no_unpaper=no_unpaper,
            typeset_mode=typeset_mode,
            paper=paper,
        )
    finally:
        await _release_job_lock(job)

    redirect_target = request.query_params.get("redirect", "")
    if redirect_target and (not redirect_target.startswith("/") or redirect_target.startswith("//")):
        redirect_target = ""

    if not redirect_target:
        ref = request.headers.get("referer", "")
        if ref:
            parsed_ref = urlparse(ref)
            if "/status" in parsed_ref.path:
                redirect_target = f"/status?job={job}"
            elif f"/jobs/{job}" in parsed_ref.path:
                redirect_target = f"/jobs/{job}"
        if not redirect_target:
            redirect_target = f"/jobs/{job}"

    accept = request.headers.get("accept", "")
    if "text/html" in accept or redirect_target:
        return RedirectResponse(url=redirect_target, status_code=303)
    return JSONResponse(resp)


@app.get("/jobs/{job}", response_class=HTMLResponse)
async def job_detail(job: str, request: Request):
    job = _validate_job(job)
    current_user = _get_current_user(request)
    job_opts = _get_job_options(job)
    if not _check_job_access(job_opts, current_user, action="view"):
        assigned = job_opts.get("assigned_to") or "einem anderen Benutzer"
        raise HTTPException(
            status_code=403,
            detail=f"Zugriff verweigert: Auftrag '{job}' ist {assigned} zugeordnet.",
        )

    info = {"name": job}
    report_path = (OUT_DIR / job / f"{job}.pipeline.json") if (OUT_DIR / job / f"{job}.pipeline.json").exists() else (REPORTS_DIR / f"{job}.pipeline.json")
    info["report"] = json.loads(report_path.read_text()) if report_path.exists() else None
    in_dir = INPUT_DIR / job
    info["input_pages"] = sorted([p.name for p in in_dir.iterdir() if p.suffix.lower() in {".png", ".jpg", ".tif", ".jpeg"}]) if in_dir.is_dir() else []
    pre_dir = PROC_DIR / "preprocessed" / job
    info["preprocessed_pages"] = sorted([p.name for p in pre_dir.iterdir() if p.suffix.lower() == ".png"]) if pre_dir.is_dir() else []
    qc_dir = PROC_DIR / "quality" / job
    info["quality_files"] = sorted([p.name for p in qc_dir.glob("*.quality.json")]) if qc_dir.is_dir() else []
    md_dir = OUT_DIR / "markdown" / job
    info["markdown_files"] = sorted([p.name for p in md_dir.glob("*.md")]) if md_dir.is_dir() else []
    info["pdfs"] = []
    if PDF_DIR.is_dir():
        for pattern in [f"{job}.sandwich.pdf", f"{job}.aligned.pdf", f"{job}.pathb.pdf", f"{job}.digital.pdf"]:
            p = PDF_DIR / pattern
            if p.exists():
                kind = "digital" if "digital" in p.name else ("sandwich" if "sandwich" in p.name else "aligned")
                if not any(x["name"] == p.name or (kind == "aligned" and x.get("kind") == "aligned") for x in info["pdfs"]):
                    info["pdfs"].append({"name": p.name, "size_kb": round(p.stat().st_size / 1024, 1), "kind": kind})
    
    tei_file = TEI_DIR / f"{job}.tei.xml"
    info["tei_xml"] = {"name": tei_file.name, "size_kb": round(tei_file.stat().st_size / 1024, 1)} if tei_file.exists() else None

    book_dir = BOOKS_DIR / job
    epub_file = book_dir / f"{job}.epub"
    if not epub_file.exists():
        epub_alt = OUT_DIR / "books" / f"{job}.epub"
        if epub_alt.exists():
            epub_file = epub_alt
    info["epub"] = {"name": epub_file.name, "size_kb": round(epub_file.stat().st_size / 1024, 1)} if epub_file.exists() else None

    b_json = book_dir / "book.json"
    info["book_json"] = {"name": b_json.name, "size_kb": round(b_json.stat().st_size / 1024, 1)} if b_json.exists() else None

    b_md = book_dir / "book.md"
    info["book_md"] = {"name": b_md.name, "size_kb": round(b_md.stat().st_size / 1024, 1)} if b_md.exists() else None

    info["book_files"] = sorted([p.name for p in book_dir.iterdir()]) if book_dir.is_dir() else []

    sidecar = PDF_DIR / f"{job}.sidecar.txt"
    info["sidecar"] = sidecar.name if sidecar.exists() else None
    rep_md_path = (OUT_DIR / job / f"{job}.report.md") if (OUT_DIR / job / f"{job}.report.md").is_file() else (REPORTS_DIR / f"{job}.report.md")
    info["report_md"] = None
    info["report_file"] = None
    if rep_md_path.is_file():
        info["report_file"] = {"name": rep_md_path.name, "size_kb": round(rep_md_path.stat().st_size / 1024, 1)}
        try:
            info["report_md"] = rep_md_path.read_text(encoding="utf-8")
        except Exception:
            pass

    # Artefakte und vorangegangene Läufe
    info["artifacts"] = _get_job_artifacts(job)
    info["runs"] = _list_job_runs(job)
    info["options"] = job_opts
    info["is_staged"] = bool(job_opts.get("is_staged")) or (len(info["input_pages"]) > 0 and not info["report"])
    info["assigned_to"] = job_opts.get("assigned_to", "")
    info["assigned_name"] = job_opts.get("assigned_name", "")

    return _render_template(request, "job_detail.html", {"job": job, "info": info, "job_opts": job_opts})


@app.post("/jobs/{job}/assign")
async def assign_job(request: Request, job: str, assigned_to: str = Form(""), assigned_name: str = Form("")):
    _check_csrf_origin(request)
    job = _validate_job(job)
    current_user = _get_current_user(request)
    if not current_user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Nur Administratoren können Aufträge zuweisen.")

    opt_path = (INPUT_DIR / job / "job_options.json") if (INPUT_DIR / job).is_dir() else (OUT_DIR / job / "job_options.json")
    opts = _get_job_options(job)
    opts["job"] = job
    opts["assigned_to"] = assigned_to.strip()
    opts["assigned_name"] = assigned_name.strip()
    opts["assigned_by"] = current_user.get("user")
    opts["assigned_at"] = datetime.now(timezone.utc).isoformat()
    opt_path.parent.mkdir(parents=True, exist_ok=True)
    opt_path.write_text(json.dumps(opts, indent=2, ensure_ascii=False))
    return RedirectResponse(url=f"/jobs/{job}", status_code=303)


@app.get("/jobs/{job}/download-zip")
@app.get("/download/zip/{job}")
async def job_download_zip(job: str):
    job = _validate_job(job)
    return _build_zip_response(job)


@app.get("/jobs/{job}/runs/{run_id}/download-zip")
async def run_download_zip(job: str, run_id: str):
    job = _validate_job(job)
    run_id = _validate_run_id(run_id)
    return _build_zip_response(job, run_id=run_id)


@app.get("/jobs/{job}/runs/{run_id}/download/{filename}")
async def run_download_file(job: str, run_id: str, filename: str):
    job = _validate_job(job)
    run_id = _validate_run_id(run_id)
    clean_filename = Path(filename).name
    if not clean_filename or clean_filename != filename:
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname")
    try:
        run_dir = _safe_path(RUNS_DIR / job, run_id)
        path = _safe_path(run_dir, clean_filename)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal blocked")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return StreamingResponse(
        open(path, "rb"),
        media_type="application/octet-stream",
        headers={"Content-Disposition": _content_disposition("attachment", path.name)},
    )


@app.get("/jobs/{job}/runs/{run_id}/browse/{filename}")
async def run_browse_file(job: str, run_id: str, filename: str):
    job = _validate_job(job)
    run_id = _validate_run_id(run_id)
    clean_filename = Path(filename).name
    if not clean_filename or clean_filename != filename:
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname")
    try:
        run_dir = _safe_path(RUNS_DIR / job, run_id)
        path = _safe_path(run_dir, clean_filename)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal blocked")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")

    ext = path.suffix.lower()
    if ext in {".png", ".jpg", ".jpeg"}:
        media_type = "image/png" if ext == ".png" else "image/jpeg"
        return StreamingResponse(open(path, "rb"), media_type=media_type)
    elif ext == ".json":
        return JSONResponse(json.loads(path.read_text()))
    elif ext in {".xml", ".tei.xml"}:
        return HTMLResponse(f"<pre style='white-space:pre-wrap;word-break:break-all;'>{html.escape(path.read_text(errors='replace'))}</pre>")
    elif ext in {".txt", ".md", ".hocr", ".tsv", ".typ"}:
        return HTMLResponse(f"<pre style='white-space:pre-wrap;word-break:break-all;'>{html.escape(path.read_text(errors='replace'))}</pre>")
    elif ext == ".pdf":
        return StreamingResponse(
            open(path, "rb"),
            media_type="application/pdf",
            headers={"Content-Disposition": _content_disposition("inline", path.name)},
        )
    elif ext == ".epub":
        return StreamingResponse(
            open(path, "rb"),
            media_type="application/epub+zip",
            headers={"Content-Disposition": _content_disposition("attachment", path.name)},
        )
    raise HTTPException(status_code=400, detail="Dateiformat wird nicht unterstützt")


@app.post("/jobs/{job}/runs/archive")
async def run_archive_current(job: str, request: Request):
    _check_csrf_origin(request)
    job = _validate_job(job)
    note = "Manuell archivierter Vorlauf"
    ct = request.headers.get("content-type", "")
    if "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
        try:
            form = await request.form()
            if "note" in form and str(form["note"]).strip():
                note = str(form["note"]).strip()
        except Exception:
            pass
    elif "application/json" in ct:
        try:
            body = await request.json()
            if "note" in body and str(body["note"]).strip():
                note = str(body["note"]).strip()
        except Exception:
            pass

    run_id = _archive_current_run(job, note=note)
    ref = request.headers.get("referer", "")
    redirect_target = f"/jobs/{job}"
    if ref:
        parsed_ref = urlparse(ref)
        if parsed_ref.path.startswith(f"/jobs/{job}"):
            redirect_target = parsed_ref.path
    accept = request.headers.get("accept", "")
    if "text/html" in accept or redirect_target:
        return RedirectResponse(url=redirect_target, status_code=303)
    return JSONResponse({"ok": bool(run_id), "run_id": run_id})


@app.post("/jobs/{job}/runs/{run_id}/delete")
async def run_delete_single(job: str, run_id: str, request: Request):
    _check_csrf_origin(request)
    job = _validate_job(job)
    run_id = _validate_run_id(run_id)
    ok = _delete_job_run(job, run_id)
    ref = request.headers.get("referer", "")
    redirect_target = f"/jobs/{job}"
    if ref:
        parsed_ref = urlparse(ref)
        if parsed_ref.path.startswith(f"/jobs/{job}"):
            redirect_target = parsed_ref.path
    accept = request.headers.get("accept", "")
    if "text/html" in accept or redirect_target:
        return RedirectResponse(url=redirect_target, status_code=303)
    return JSONResponse({"ok": ok, "job": job, "run_id": run_id})


@app.post("/jobs/{job}/runs/clear")
async def run_clear_all(job: str, request: Request):
    _check_csrf_origin(request)
    job = _validate_job(job)
    deleted_count = _clear_all_runs(job)
    ref = request.headers.get("referer", "")
    redirect_target = f"/jobs/{job}"
    if ref:
        parsed_ref = urlparse(ref)
        if parsed_ref.path.startswith(f"/jobs/{job}"):
            redirect_target = parsed_ref.path
    accept = request.headers.get("accept", "")
    if "text/html" in accept or redirect_target:
        return RedirectResponse(url=redirect_target, status_code=303)
    return JSONResponse({"ok": True, "job": job, "deleted_runs": deleted_count})


@app.post("/jobs/{job}/delete")
async def job_delete_entire(job: str, request: Request):
    _check_csrf_origin(request)
    job = _validate_job(job)
    ok = _delete_entire_job(job)
    accept = request.headers.get("accept", "")
    if "text/html" in accept or request.headers.get("referer"):
        return RedirectResponse(url="/dashboard", status_code=303)
    return JSONResponse({"ok": ok, "job": job})


@app.get("/api/jobs/{job}/artifacts")
async def api_job_artifacts(job: str):
    job = _validate_job(job)
    return JSONResponse(_get_job_artifacts(job))


@app.get("/api/jobs/{job}/runs")
async def api_job_runs(job: str):
    job = _validate_job(job)
    return JSONResponse(_list_job_runs(job))


@app.get("/browse/{kind}/{job}/{filename}")
async def browse_file(kind: str, job: str, filename: str):
    job = _validate_job(job)
    clean_filename = Path(filename).name
    if not clean_filename or clean_filename != filename:
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname")
    base_map = {
        "input": INPUT_DIR, "preprocessed": PROC_DIR / "preprocessed",
        "quality": PROC_DIR / "quality", "markdown": OUT_DIR / "markdown",
        "pdf": PDF_DIR, "reports": REPORTS_DIR, "tei": TEI_DIR, "books": BOOKS_DIR, "epub": BOOKS_DIR
    }
    base = base_map.get(kind)
    if base is None:
        raise HTTPException(status_code=400, detail="Ungültige Kategorie")
    try:
        job_dir = OUT_DIR / job
        if (job_dir / clean_filename).is_file():
            path = _safe_path(job_dir, clean_filename)
        elif (job_dir / kind / clean_filename).is_file():
            path = _safe_path(job_dir / kind, clean_filename)
        elif (base / clean_filename).is_file():
            path = _safe_path(base, clean_filename)
        elif (base / job / clean_filename).is_file():
            path = _safe_path(base / job, clean_filename)
        else:
            path = _safe_path(base, clean_filename)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal blocked")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")

    ext = path.suffix.lower()
    if ext in {".png", ".jpg", ".jpeg"}:
        media_type = "image/png" if ext == ".png" else "image/jpeg"
        return StreamingResponse(open(path, "rb"), media_type=media_type)
    elif ext == ".json":
        return JSONResponse(json.loads(path.read_text()))
    elif ext in {".xml", ".tei.xml"}:
        return HTMLResponse(f"<pre style='white-space:pre-wrap;word-break:break-all;'>{html.escape(path.read_text(errors='replace'))}</pre>")
    elif ext in {".txt", ".md", ".hocr", ".tsv", ".typ"}:
        return HTMLResponse(f"<pre style='white-space:pre-wrap;word-break:break-all;'>{html.escape(path.read_text(errors='replace'))}</pre>")
    elif ext == ".pdf":
        return StreamingResponse(
            open(path, "rb"),
            media_type="application/pdf",
            headers={"Content-Disposition": _content_disposition("inline", path.name)},
        )
    elif ext == ".epub":
        return StreamingResponse(
            open(path, "rb"),
            media_type="application/epub+zip",
            headers={"Content-Disposition": _content_disposition("attachment", path.name)},
        )
    raise HTTPException(status_code=400, detail="Dateiformat wird nicht unterstützt")


@app.get("/download/{kind}/{job}/{filename}")
async def download_file(kind: str, job: str, filename: str):
    job = _validate_job(job)
    clean_filename = Path(filename).name
    if not clean_filename or clean_filename != filename:
        raise HTTPException(status_code=400, detail="Ungültiger Dateiname")
    base_map = {
        "pdf": PDF_DIR, "reports": REPORTS_DIR, "markdown": OUT_DIR / "markdown",
        "preprocessed": PROC_DIR / "preprocessed", "quality": PROC_DIR / "quality",
        "input": INPUT_DIR, "tei": TEI_DIR, "books": BOOKS_DIR
    }
    base = base_map.get(kind)
    if base is None:
        raise HTTPException(status_code=400, detail="Ungültige Kategorie")
    try:
        job_dir = OUT_DIR / job
        if (job_dir / clean_filename).is_file():
            path = _safe_path(job_dir, clean_filename)
        elif (job_dir / kind / clean_filename).is_file():
            path = _safe_path(job_dir / kind, clean_filename)
        elif (base / clean_filename).is_file():
            path = _safe_path(base, clean_filename)
        elif (base / job / clean_filename).is_file():
            path = _safe_path(base / job, clean_filename)
        else:
            path = _safe_path(base, clean_filename)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal blocked")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    return StreamingResponse(
        open(path, "rb"),
        media_type="application/octet-stream",
        headers={"Content-Disposition": _content_disposition("attachment", path.name)},
    )


# ── PDF Textlayer-Editor: text extraction, preview, correction ────────────────
for _sdir in [BASE_DIR / "scripts", BASE_DIR.parent / "scripts"]:
    if _sdir.is_dir() and str(_sdir) not in sys.path:
        sys.path.insert(0, str(_sdir))

try:
    from pdf_text_correct import replace_in_pdf as _replace_in_pdf, pdftotext as _pdftotext
    _HAS_PATHB = True
except Exception as _e:
    _HAS_PATHB = False
    _PATHB_ERR = str(_e)


def _get_sandwich_pdf(job: str) -> Path | None:
    job = _validate_job(job)
    for name in [
        f"{job}.perfect_sandwich.pdf",
        f"{job}.sandwich.pdf",
        f"{job}.aligned.pdf",
        f"{job}.pathb.pdf",
    ]:
        p = OUT_DIR / job / name
        if p.is_file():
            return p
        p_legacy = PDF_DIR / name
        if p_legacy.is_file():
            return p_legacy
    return None


@app.get("/jobs/{job}/edit", response_class=HTMLResponse)
async def job_edit(job: str, request: Request):
    job = _validate_job(job)
    pdf = _get_sandwich_pdf(job)
    if pdf is None:
        return _render_template(request, "editor.html", {
            "job": job, "error": "Kein Sandwich-PDF gefunden. Starte zuerst die Pipeline.", "pages": [], "corrections_template": {}, "info": None
        })
    if not _HAS_PATHB:
        return _render_template(request, "editor.html", {
            "job": job, "error": f"PDF-Textlayer-Modul nicht verfügbar: {_PATHB_ERR}", "pages": [], "corrections_template": {}, "info": None
        })
    try:
        text = _pdftotext(pdf)
    except Exception as e:
        return _render_template(request, "editor.html", {
            "job": job, "error": f"Text-Extraktion fehlgeschlagen: {e}", "pages": [], "corrections_template": {}, "info": None
        })

    # Split into pages by form-feed
    raw_pages = text.split("\f")
    pages = []
    for i, page_text in enumerate(raw_pages):
        tokens = page_text.split()
        pages.append({"page_num": i + 1, "tokens": tokens, "raw": page_text})

    # Build corrections template (token -> same token, ready for user edits)
    all_tokens = set()
    for p in pages:
        for t in p["tokens"]:
            if len(t) >= 3:
                all_tokens.add(t)
    corrections_template = {t: t for t in sorted(all_tokens)[:100]}

    return _render_template(request, "editor.html", {
        "job": job, "pages": pages, "corrections_template": corrections_template,
        "error": None, "info": {"sandwich_pdf": str(pdf), "total_pages": len(pages)}
    })


def _render_page_png(pdf_path: Path, page: int, dpi: int = 150) -> bytes:
    """Rendert eine einzelne PDF-Seite determiniert via pdftoppm -singlefile."""
    with tempfile.TemporaryDirectory() as td:
        out_stem = Path(td) / "page"
        cmd = [
            "pdftoppm",
            "-png",
            "-r", str(dpi),
            "-f", str(page),
            "-singlefile",
            str(pdf_path),
            str(out_stem),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace")[:200]
            raise RuntimeError(f"pdftoppm fehlgeschlagen (code {proc.returncode}): {err}")
        out_png = Path(td) / "page.png"
        if not out_png.is_file():
            raise FileNotFoundError("pdftoppm erzeugte keine Bilddatei")
        return out_png.read_bytes()


@app.get("/jobs/{job}/preview/{page}")
async def job_preview_page(job: str, page: int):
    job = _validate_job(job)
    if page < 1:
        raise HTTPException(status_code=400, detail="Ungültige Seitennummer")
    pdf = _get_sandwich_pdf(job)
    if pdf is None:
        raise HTTPException(status_code=404, detail="Kein Sandwich-PDF gefunden")
    try:
        img_bytes = await asyncio.to_thread(_render_page_png, pdf, page, 150)
        return StreamingResponse(
            io.BytesIO(img_bytes),
            media_type="image/png",
            headers={
                "Cache-Control": "public, max-age=300",
                "Content-Disposition": _content_disposition("inline", f"{job}_p{page}.png"),
            },
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Seite konnte nicht gerendert werden")
    except Exception as e:
        logger.exception(f"Vorschau-Fehler für {job} p.{page}")
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/jobs/{job}/correct")
async def job_correct(request: Request, job: str, body: dict = None):
    _check_csrf_origin(request)
    job = _validate_job(job)
    if not await _acquire_job_lock(job):
        return JSONResponse(
            {"ok": False, "error": f"Job '{job}' wird gerade ausgeführt oder korrigiert."},
            status_code=409,
        )

    try:
        pdf = _get_sandwich_pdf(job)
        if pdf is None:
            return JSONResponse({"ok": False, "error": "no sandwich PDF"}, status_code=404)
        if not _HAS_PATHB:
            return JSONResponse({"ok": False, "error": f"PDF-Textlayer-Modul nicht verfügbar: {_PATHB_ERR}"}, status_code=500)

        corrections = (body or {}).get("corrections", {})
        if not isinstance(corrections, dict):
            return JSONResponse({"ok": False, "error": "corrections must be an object"}, status_code=400)

        # Filter to non-identity mappings
        mapping = {str(k): str(v) for k, v in corrections.items() if k and str(k) != str(v)}
        if not mapping:
            return JSONResponse({"ok": False, "error": "no non-identity corrections provided"}, status_code=400)

        # Save corrections for audit trail
        qc_dir = PROC_DIR / "quality" / job
        qc_dir.mkdir(parents=True, exist_ok=True)
        corr_file = qc_dir / "aligned_corrections.json"
        corr_file.write_text(json.dumps({"corrections": mapping}, ensure_ascii=False, indent=2))

        # Apply corrections (generate .aligned.pdf and update .pathb.pdf link for compatibility)
        out_pdf = PDF_DIR / f"{job}.aligned.pdf"
        pathb_pdf = PDF_DIR / f"{job}.pathb.pdf"
        try:
            summary = _replace_in_pdf(pdf, out_pdf, mapping)
            try:
                if pathb_pdf.exists() or pathb_pdf.is_symlink():
                    pathb_pdf.unlink()
                os.link(out_pdf, pathb_pdf)
            except Exception:
                try:
                    shutil.copy2(out_pdf, pathb_pdf)
                except Exception:
                    pass
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

        # Extract text after correction for verification
        try:
            text_after = _pdftotext(out_pdf)
        except Exception:
            text_after = ""

        return JSONResponse({
            "ok": True,
            "hits": summary.get("replacement_hits", 0),
            "streams_touched": len(summary.get("streams_touched", [])),
            "output": str(out_pdf),
            "text_after": text_after[:2000],
        })
    finally:
        await _release_job_lock(job)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.getenv("UI_HOST", "127.0.0.1"), port=int(os.getenv("PORT_UI", "8080")))
