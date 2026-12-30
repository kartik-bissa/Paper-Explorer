import re
import threading
import time
from collections import OrderedDict
from urllib.parse import urlparse

import pymupdf
import requests

HEADERS = {"User-Agent": "PaperExplorer/1.0 (arXiv student research viewer)"}
MAX_PDF_CACHE = 20
MAX_PDF_BYTES = 50 * 1024 * 1024  # 50 MB safety limit
TOTAL_DOWNLOAD_TIMEOUT = 60  # hard wall-clock limit across chunks
MIN_TEXT_CHARS = 100

_pdf_cache: OrderedDict[str, bytes] = OrderedDict()
_pdf_cache_lock = threading.Lock()
_pdf_inflight_locks: dict[str, threading.Lock] = {}
_pdf_inflight_guard = threading.Lock()


class ExtractionError(Exception):
    def __init__(self, message: str, status_code: int = 502, code: str = "extract_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def normalize_arxiv_pdf_url(pdf_url: str) -> str:
    raw = (pdf_url or "").strip()
    if not raw:
        raise ExtractionError("Missing arXiv PDF link.", status_code=400, code="invalid_url")

    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise ExtractionError("Only arXiv PDF links are allowed.", status_code=400, code="invalid_url")

    host = (parsed.hostname or "").lower()
    if host not in ("arxiv.org", "www.arxiv.org"):
        raise ExtractionError("Only arXiv PDF links are allowed.", status_code=400, code="invalid_url")

    if not parsed.path.startswith("/pdf/") or len(parsed.path) <= len("/pdf/"):
        raise ExtractionError("Only arXiv PDF links are allowed.", status_code=400, code="invalid_url")

    return f"https://arxiv.org{parsed.path}"


def _get_url_lock(url: str) -> threading.Lock:
    with _pdf_inflight_guard:
        lock = _pdf_inflight_locks.get(url)
        if lock is None:
            lock = threading.Lock()
            _pdf_inflight_locks[url] = lock
        return lock


def get_pdf(pdf_url: str) -> bytes:
    url = normalize_arxiv_pdf_url(pdf_url)

    with _pdf_cache_lock:
        if url in _pdf_cache:
            _pdf_cache.move_to_end(url)
            return _pdf_cache[url]

    # Single-flight lock so simultaneous /pdf and /paper requests only download once.
    url_lock = _get_url_lock(url)
    with url_lock:
        with _pdf_cache_lock:
            if url in _pdf_cache:
                _pdf_cache.move_to_end(url)
                return _pdf_cache[url]

        start = time.monotonic()
        chunks: list[bytes] = []
        total_size = 0

        try:
            with requests.get(
                url,
                headers=HEADERS,
                timeout=(10, 30),
                stream=True,
                allow_redirects=True,
            ) as response:
                if response.status_code in (429, 503):
                    raise ExtractionError(
                        "arXiv is temporarily rate-limiting PDF downloads. Wait a moment and retry.",
                        status_code=429,
                        code="pdf_rate_limit",
                    )
                if response.status_code == 404:
                    raise ExtractionError(
                        "This PDF was not found on arXiv.",
                        status_code=404,
                        code="pdf_not_found",
                    )
                if response.status_code >= 400:
                    raise ExtractionError(
                        f"arXiv returned an error while downloading the PDF (HTTP {response.status_code}).",
                        status_code=502,
                        code="pdf_http_error",
                    )

                for chunk in response.iter_content(chunk_size=65536):
                    if time.monotonic() - start > TOTAL_DOWNLOAD_TIMEOUT:
                        raise ExtractionError(
                            "Downloading the PDF from arXiv timed out. Please retry.",
                            status_code=504,
                            code="pdf_timeout",
                        )
                    if not chunk:
                        continue
                    total_size += len(chunk)
                    if total_size > MAX_PDF_BYTES:
                        raise ExtractionError(
                            "This PDF is too large to process (over 50 MB).",
                            status_code=413,
                            code="pdf_too_large",
                        )
                    chunks.append(chunk)
        except ExtractionError:
            raise
        except requests.Timeout as exc:
            raise ExtractionError(
                "Downloading the PDF from arXiv timed out. Please retry.",
                status_code=504,
                code="pdf_timeout",
            ) from exc
        except requests.RequestException as exc:
            raise ExtractionError(
                "Could not download the PDF from arXiv. Check your connection and retry.",
                status_code=502,
                code="pdf_network_error",
            ) from exc

        pdf_bytes = b"".join(chunks)
        if not pdf_bytes.lstrip()[:5].startswith(b"%PDF-"):
            raise ExtractionError(
                "arXiv did not return a valid PDF file (it may be temporarily blocked or unavailable). Please retry.",
                status_code=502,
                code="invalid_pdf",
            )

        with _pdf_cache_lock:
            _pdf_cache[url] = pdf_bytes
            _pdf_cache.move_to_end(url)
            while len(_pdf_cache) > MAX_PDF_CACHE:
                _pdf_cache.popitem(last=False)

        return pdf_bytes


def get_text(pdf_bytes: bytes) -> str:
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
            if doc.is_encrypted:
                raise ExtractionError(
                    "This PDF is encrypted and its text cannot be extracted.",
                    status_code=422,
                    code="pdf_encrypted",
                )
            return "\n".join(page.get_text("text") for page in doc)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(
            "Could not read text from this PDF file.",
            status_code=422,
            code="pdf_parse_error",
        ) from exc


def clean_text(text: str) -> str:
    if not text:
        return ""
    matches = list(re.finditer(r"\r?\n\s*references\s*\r?\n", text, flags=re.IGNORECASE))
    if matches:
        trimmed = text[: matches[-1].start()]
        if len(trimmed.strip()) >= 300:
            text = trimmed
    text = re.sub(r"-\r?\n(?=[a-z])", "", text)
    text = re.sub(r"\s+", " ", text)
    cleaned = text.strip()
    if len(cleaned) < MIN_TEXT_CHARS:
        raise ExtractionError(
            "This paper has no extractable text (it may be scanned or image-only), so a summary cannot be generated.",
            status_code=422,
            code="no_text",
        )
    return cleaned
