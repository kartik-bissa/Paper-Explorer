import re

import feedparser
import requests

ARXIV_API_URL = "https://export.arxiv.org/api/query"
HEADERS = {"User-Agent": "PaperExplorer/1.0 (arXiv student research viewer)"}


class SearchError(Exception):
    def __init__(self, message: str, status_code: int = 502, code: str = "search_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def _clean_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _normalize_pdf_url(url: str) -> str:
    if not url:
        return ""
    if url.startswith("http://arxiv.org/pdf/"):
        return "https://" + url[len("http://"):]
    return url


def _build_query(topic: str) -> str:
    cleaned = _clean_whitespace(topic)
    if cleaned.startswith('"') and cleaned.endswith('"') and len(cleaned) > 2:
        phrase = cleaned[1:-1].strip()
        return f'all:"{phrase}"'
    words = re.findall(r"[A-Za-z0-9\-]+", cleaned)
    if not words:
        return f'all:"{cleaned}"'
    if len(words) == 1:
        return f"all:{words[0]}"
    return " AND ".join(f"all:{w}" for w in words)


def _extract_year(entry) -> str:
    published = getattr(entry, "published", "") or getattr(entry, "updated", "")
    match = re.match(r"(\d{4})", published)
    return match.group(1) if match else ""


def _extract_arxiv_id(entry_id: str, pdf_url: str) -> str:
    for candidate in (pdf_url, entry_id):
        match = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+?)(?:\.pdf)?$", candidate or "")
        if match:
            return match.group(1)
    return ""


def search_papers(topic: str, max_results: int = 10) -> list[dict]:
    cleaned_topic = _clean_whitespace(topic)
    if not cleaned_topic:
        raise SearchError("Please enter a research topic to search.", status_code=400, code="empty_topic")

    params = {
        "search_query": _build_query(cleaned_topic),
        "max_results": max_results,
        "sortBy": "relevance",
        "sortOrder": "descending",
    }

    try:
        response = requests.get(
            ARXIV_API_URL,
            params=params,
            headers=HEADERS,
            timeout=(10, 25),
        )
    except requests.Timeout as exc:
        raise SearchError(
            "arXiv search timed out. Please try again.",
            status_code=504,
            code="search_timeout",
        ) from exc
    except requests.RequestException as exc:
        raise SearchError(
            "Could not reach arXiv right now. Check your internet connection and retry.",
            status_code=502,
            code="search_network_error",
        ) from exc

    if response.status_code in (429, 503):
        raise SearchError(
            "arXiv is temporarily rate-limiting requests. Wait a moment and retry.",
            status_code=429,
            code="search_rate_limit",
        )
    if response.status_code >= 400:
        raise SearchError(
            f"arXiv returned an error (HTTP {response.status_code}). Please retry.",
            status_code=502,
            code="search_http_error",
        )

    feed = feedparser.parse(response.text)
    if getattr(feed, "bozo", False) and not feed.entries:
        raise SearchError(
            "arXiv returned an unreadable response. Please retry.",
            status_code=502,
            code="search_parse_error",
        )

    papers = []
    for entry in feed.entries:
        pdf_url = ""
        abs_url = getattr(entry, "id", "") or ""
        for link in getattr(entry, "links", []):
            if link.get("type") == "application/pdf":
                pdf_url = _normalize_pdf_url(link.get("href", ""))
                break

        arxiv_id = _extract_arxiv_id(abs_url, pdf_url)
        if not pdf_url and arxiv_id:
            pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"

        if abs_url.startswith("http://arxiv.org/"):
            abs_url = "https://" + abs_url[len("http://"):]

        authors = [
            _clean_whitespace(author.get("name", ""))
            for author in getattr(entry, "authors", [])
            if _clean_whitespace(author.get("name", ""))
        ]

        papers.append(
            {
                "id": arxiv_id,
                "title": _clean_whitespace(getattr(entry, "title", "")),
                "authors": authors,
                "year": _extract_year(entry),
                "summary": _clean_whitespace(getattr(entry, "summary", "")),
                "pdf": pdf_url,
                "abs_url": abs_url,
            }
        )

    return papers
