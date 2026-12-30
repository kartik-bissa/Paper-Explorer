import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

from extract import ExtractionError, clean_text, get_pdf, get_text, normalize_arxiv_pdf_url
from search import SearchError, search_papers
from summarize import SummaryError, summarize, verify

BASE_DIR = Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "index.html"
MAX_SUMMARY_CACHE = 50

app = FastAPI(title="Paper Explorer")

_summary_cache: OrderedDict[str, dict] = OrderedDict()
_summary_cache_lock = threading.Lock()
_paper_locks: dict[str, threading.Lock] = {}
_paper_locks_guard = threading.Lock()
_status_map: dict[str, dict] = {}
_status_lock = threading.Lock()


def _error_response(message: str, status_code: int, code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": message, "code": code},
    )


def _get_paper_lock(url: str) -> threading.Lock:
    with _paper_locks_guard:
        lock = _paper_locks.get(url)
        if lock is None:
            lock = threading.Lock()
            _paper_locks[url] = lock
        return lock


def _set_status(url: str, stage: str, active: bool, started_at: float | None = None) -> None:
    with _status_lock:
        if active:
            _status_map[url] = {
                "stage": stage,
                "active": True,
                "started_at": started_at if started_at is not None else time.time(),
            }
        else:
            _status_map[url] = {
                "stage": stage,
                "active": False,
                "started_at": None,
            }


def _safe_filename(name: str, fallback: str = "paper") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (name or "").strip()).strip("-._")
    if not cleaned:
        cleaned = fallback
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned[:100]


@app.exception_handler(SearchError)
def handle_search_error(_, exc: SearchError):
    return _error_response(exc.message, exc.status_code, exc.code)


@app.exception_handler(ExtractionError)
def handle_extraction_error(_, exc: ExtractionError):
    return _error_response(exc.message, exc.status_code, exc.code)


@app.exception_handler(SummaryError)
def handle_summary_error(_, exc: SummaryError):
    return _error_response(exc.message, exc.status_code, exc.code)


@app.get("/")
def home():
    return FileResponse(INDEX_PATH)


@app.get("/search")
def search(topic: str = ""):
    papers = search_papers(topic)
    return {"topic": topic.strip(), "papers": papers}


@app.get("/pdf")
def pdf(pdf_url: str, download: bool = False, filename: str = ""):
    url = normalize_arxiv_pdf_url(pdf_url)
    content = get_pdf(url)
    headers = {}
    if download:
        arxiv_slug = url.rsplit("/", 1)[-1].replace(".pdf", "")
        dl_name = _safe_filename(filename or arxiv_slug)
        headers["Content-Disposition"] = f'attachment; filename="{dl_name}"'
    else:
        headers["Content-Disposition"] = "inline"
    return Response(content=content, media_type="application/pdf", headers=headers)


@app.get("/status")
def paper_status(pdf_url: str):
    url = normalize_arxiv_pdf_url(pdf_url)
    with _status_lock:
        info = _status_map.get(url)
    if not info:
        return {"stage": "", "active": False, "started_at": None}
    return info


@app.get("/paper")
def paper(pdf_url: str, refresh: bool = False):
    url = normalize_arxiv_pdf_url(pdf_url)

    if not refresh:
        with _summary_cache_lock:
            cached = _summary_cache.get(url)
            if cached is not None:
                _summary_cache.move_to_end(url)
                return {**cached, "cached": True}

    url_lock = _get_paper_lock(url)
    with url_lock:
        if not refresh:
            with _summary_cache_lock:
                cached = _summary_cache.get(url)
                if cached is not None:
                    _summary_cache.move_to_end(url)
                    return {**cached, "cached": True}

        started_at = time.time()
        try:
            _set_status(url, "Downloading PDF from arXiv...", True, started_at)
            print(f"[paper] 1. Downloading PDF: {url}", flush=True)
            pdf_bytes = get_pdf(url)

            _set_status(url, "Extracting text from PDF...", True, started_at)
            print("[paper] 2. Extracting text", flush=True)
            text = clean_text(get_text(pdf_bytes))

            _set_status(url, "Generating summary with LLM...", True, started_at)
            print("[paper] 3. Calling Groq LLM", flush=True)
            raw_summary = summarize(text)

            _set_status(url, "Verifying evidence quotes...", True, started_at)
            print("[paper] 4. Verifying evidence quotes", flush=True)
            result = verify(raw_summary, text)
            print("[paper] 5. Done", flush=True)
        except (ExtractionError, SummaryError):
            _set_status(url, "Failed", False)
            raise
        except HTTPException:
            _set_status(url, "Failed", False)
            raise
        except Exception as exc:
            _set_status(url, "Failed", False)
            print(f"[paper] ERROR: {repr(exc)}", flush=True)
            return _error_response(
                "An unexpected server error occurred while analyzing this paper. Please retry.",
                500,
                "server_error",
            )

        with _summary_cache_lock:
            _summary_cache[url] = result
            _summary_cache.move_to_end(url)
            while len(_summary_cache) > MAX_SUMMARY_CACHE:
                _summary_cache.popitem(last=False)

        _set_status(url, "Done", False)
        return {**result, "cached": False}
