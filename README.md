# Paper Explorer

Paper Explorer is a lightweight research paper reading assistant that searches **arXiv** by topic, displays the embedded PDF, generates a structured LLM summary using **Groq (`openai/gpt-oss-20b`)**, verifies each concept's evidence quote verbatim against the extracted PDF text, and renders an interactive mind map.

---

## Features

- **arXiv Topic Search**: Search via the arXiv Atom API with Enter key support, clickable example topic chips, loading skeletons, clear error states, and empty-result handling with a **Retry** button.
- **Full-Screen Reading View**: Responsive split layout with the PDF viewer on the left (framed in warm parchment) and **Summary**, **Concepts**, and **Mind Map** tabs on the right.
- **Structured LLM Summary**: Extracts `problem`, `method`, `results`, `limitations`, and `5` key concepts using Groq's `openai/gpt-oss-20b` model in JSON mode.
- **Verbatim Evidence Verification**: Normalizes both the paper text and each LLM quote (`NFKC`, lowercase, alphanumeric-only) and marks every concept **Verified** or **Unverified** based on an exact substring check.
- **Interactive Mind Map**: Expandable/collapsible horizontal SVG tree showing `Paper` → `Problem`, `Method`, `Results`, `Limitations`, `Concepts` → individual concepts. Supports zoom (`+`/`−` and scroll wheel), drag-to-pan, **Reset** (auto-fit), **Expand All**, **Collapse All**, and node inspection (explanation + evidence quote).
- **Working Action Buttons**: **← Back**, **Copy summary**, **Export .md**, **Regenerate**, **Copy citation**, **Open PDF**, **Download PDF**, and **Light / Dark theme toggle**.
- **Warm Editorial Theme**: Light mode uses a warm parchment cream canvas, sand PDF framing, italic serif headings, pill-shaped buttons, warm amber quote highlights, and burnt terracotta accents; dark mode uses a matching warm espresso palette (persisted in `localStorage`).

---

## Stack

- **Backend**: Python, FastAPI, Uvicorn
- **Search**: `requests`, `feedparser` (arXiv Atom API)
- **PDF Processing**: `pymupdf` (PyMuPDF)
- **LLM**: `groq` Python SDK (`openai/gpt-oss-20b`, `temperature=0`, `response_format={"type": "json_object"}`)
- **Frontend**: Vanilla HTML, CSS, JavaScript, self-contained interactive SVG mind map (no external JS/CSS dependencies)

---

## Architecture

```mermaid
flowchart LR
    U["Browser (index.html)"] -->|"GET /search?topic=..."| S["search.py"]
    S -->|"Atom XML query"| AX["export.arxiv.org"]
    U -->|"GET /pdf?pdf_url=..."| E["extract.py"]
    U -->|"GET /paper?pdf_url=..."| A["app.py"]
    A --> E
    E -->|"Single-flight PDF fetch"| AP["arxiv.org/pdf/..."]
    E -->|"PyMuPDF text + clean"| A
    A -->|"summarize(text)"| L["summarize.py"]
    L -->|"Groq API"| G["openai/gpt-oss-20b"]
    L -->|"verify(result, text)"| A
    U -.->|"Poll GET /status"| A
```

---

## Project Files

| File | Responsibility |
| --- | --- |
| `app.py` | FastAPI server, routes (`/`, `/search`, `/pdf`, `/status`, `/paper`), structured exception handlers, thread-safe LRU summary cache (max 50), per-URL in-flight locks, and real-time stage status tracking. |
| `search.py` | Queries `https://export.arxiv.org/api/query`, builds multi-word `AND` queries (preserving exact quoted phrases), normalizes `http://` PDF URLs to `https://`, extracts title, authors, publication year, abstract, and arXiv ID. |
| `extract.py` | Validates arXiv PDF URLs (prevents invalid/non-arXiv URLs), downloads PDFs with single-flight locking, `User-Agent`, wall-clock timeout (60s), size limit (50 MB), and `%PDF-` magic-byte check; extracts text via PyMuPDF; strips trailing references safely; rejects scanned/empty PDFs (`< 100` chars). |
| `summarize.py` | Lazy-initializes the Groq client from `GROQ_API_KEY` (so the server starts cleanly even if the key is missing), maps timeout/rate-limit/auth/connection errors to clear messages, strips optional markdown code fences, validates JSON schema, and verifies evidence quotes verbatim. |
| `index.html` | Single-page responsive frontend with warm parchment/terracotta light theme and warm espresso dark mode, search view, split PDF + analysis view, loading skeletons, live progress stage polling, all action buttons, and the interactive SVG mind map. |
| `result.json` | Example JSON output matching the summary/concept verification schema. |
| `README.md` | This full project documentation. |

---

## API Endpoints

| Endpoint | Method | Query Params | Description |
| --- | --- | --- | --- |
| `/` | `GET` | — | Serves `index.html`. |
| `/search` | `GET` | `topic` | Searches arXiv and returns `{ "topic": "...", "papers": [...] }`. |
| `/pdf` | `GET` | `pdf_url`, `download` (`bool`), `filename` | Proxies the arXiv PDF inline (viewer) or as an attachment (download). |
| `/status` | `GET` | `pdf_url` | Returns the real active processing stage (`{ "stage", "active", "started_at" }`). |
| `/paper` | `GET` | `pdf_url`, `refresh` (`bool`) | Downloads PDF, extracts text, runs Groq summary, verifies quotes, caches result. Pass `refresh=true` to bypass cache. |

### `/paper` Response Schema

```json
{
  "problem": "...",
  "method": "...",
  "results": "...",
  "limitations": "...",
  "concepts": [
    {
      "name": "...",
      "explanation": "...",
      "evidence": "Verbatim sentence copied from the paper.",
      "verified": true
    }
  ],
  "verified_count": 5,
  "total_concepts": 5,
  "cached": false
}
```

---

## Error Handling

All API errors return JSON with `{ "detail": "<user-friendly message>", "code": "<error_code>" }`:

| Scenario | HTTP Status | Code |
| --- | --- | --- |
| Empty search query | `400` | `empty_topic` |
| Invalid / non-arXiv PDF URL | `400` | `invalid_url` |
| arXiv search timeout | `504` | `search_timeout` |
| arXiv search / PDF rate limit | `429` | `search_rate_limit` / `pdf_rate_limit` |
| PDF download timeout | `504` | `pdf_timeout` |
| PDF not found on arXiv | `404` | `pdf_not_found` |
| Non-PDF / HTML response from arXiv | `502` | `invalid_pdf` |
| PDF over 50 MB | `413` | `pdf_too_large` |
| Encrypted PDF | `422` | `pdf_encrypted` |
| Scanned / image-only PDF (no extractable text) | `422` | `no_text` |
| Missing `GROQ_API_KEY` env var | `503` | `missing_api_key` |
| Rejected `GROQ_API_KEY` | `401` | `auth_error` |
| Groq API timeout | `504` | `llm_timeout` |
| Groq API rate limit | `429` | `llm_rate_limit` |
| Invalid, empty, or incomplete LLM JSON | `502` | `invalid_json` |

Frontend requests also enforce `AbortController` timeouts (`35s` for search, `100s` for paper analysis) so the UI cannot remain stuck on loading indefinitely.

---

## Key Bug Fixes Implemented

1. **Infinite loading state**: Added `AbortController` timeouts on both `/search` and `/paper`, `try/catch` + `response.ok` checks on search, safe JSON parsing for non-JSON error responses, and proper clearing of loading indicators on error.
2. **Duplicate PDF downloads**: Replaced `@lru_cache` with a thread-safe LRU cache plus per-URL single-flight locks so simultaneous `/pdf` and `/paper` requests only download the PDF once.
3. **Import-time crash when API key is missing**: Moved `Groq(...)` initialization into a lazy `get_client()` helper.
4. **Strict `https://` rejection**: Normalized `http://arxiv.org/pdf/...` links returned by arXiv's Atom feed to `https://` while strictly rejecting non-arXiv hosts.
5. **Stale summaries when switching papers**: Clicking a second paper aborts the previous request, stops status polling, increments `activeRequestId`, resets the PDF frame to `about:blank`, and immediately renders fresh loading skeletons.
6. **Hardened LLM & PDF parsing**: Added `%PDF-` magic-byte checks, CRLF-safe reference trimming, empty/scanned PDF rejection, markdown fence stripping, schema validation, and safe `verify()` guards.
7. **Interactive mind map reliability**: Replaced static Mermaid output (which lacked native collapse/expand, smooth pan/zoom, and click inspectors, and could break on special characters) with a DOM-based SVG tree using `textContent`.

---

## Running Locally

### Windows PowerShell

```powershell
cd C:\Users\HP\paper-explorer
.\venv\Scripts\Activate.ps1
$env:GROQ_API_KEY = "your_groq_api_key_here"
.\venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

### macOS / Linux

```bash
cd paper-explorer
source venv/bin/activate
export GROQ_API_KEY="your_groq_api_key_here"
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` in your browser.

> **Security Note**: Always supply `GROQ_API_KEY` via an environment variable. Never hardcode it in source files or commit it to version control.

---

## UI Design System

| Token | Light Mode (Warm Parchment) | Dark Mode (Warm Espresso) |
| --- | --- | --- |
| Background (`--bg`) | `#faf6ef` | `#16120f` |
| Card Surface (`--surface`) | `#ffffff` | `#201a16` |
| PDF Surround (`--surface-2`) | `#ede5d5` | `#2b231d` |
| Inspector / Sand (`--surface-sand`) | `#f3ebdf` | `#2a221c` |
| Border (`--border`) | `#dfd4c2` | `#3d3229` |
| Accent Terracotta (`--accent`) | `#a63f17` | `#d96b3d` |
| Highlight Quote (`--highlight-bg`) | `#fff5c8` | `rgba(245, 200, 76, 0.14)` |
| Ink Text (`--text`) | `#241c16` | `#f3ece2` |

- **Typography**: Bold italic serif (`Georgia, Cambria, Times New Roman, serif`) for the *Paper Explorer* wordmark and editorial titles; system sans-serif for controls, body copy, and mind map labels; monospace for elapsed timer and zoom readout.
- **Shape Language**: Pill buttons (`999px`) for top actions, tabs, and mind map controls; rounded containers (`16px`) for split panes and cards; rounded mind map nodes (`10px`) with solid terracotta for `Paper` / `Concepts` and outlined terracotta for sections / concepts.

---

## Manual Test Checklist

- [ ] Search using **Enter key**, **Search button**, and **example topic chips**.
- [ ] Confirm loading skeletons appear and result cards show title, authors, year, and short abstract.
- [ ] Search a nonsense query (e.g. `zzzzqqqq1111`) to verify empty-state message and **Retry** button.
- [ ] Open a paper: verify PDF renders in the framed left pane and progress stage + elapsed seconds update on the right.
- [ ] Switch quickly from Paper A to Paper B: verify Paper A's summary never appears under Paper B.
- [ ] Inspect **Summary**, **Concepts** (Verified / Unverified badges + highlighted quotes), and **Mind Map**.
- [ ] In **Mind Map**: collapse/expand `Paper` and `Concepts`, scroll to zoom, click `Zoom +` / `Zoom −` / `Reset`, drag to pan, and click nodes to inspect explanation and evidence.
- [ ] Click every button: **← Back**, **Copy summary**, **Export .md**, **Regenerate**, **Copy citation**, **Open PDF**, **Download PDF**, and the light/dark theme toggle.
- [ ] Test error handling (missing `GROQ_API_KEY`, invalid PDF URL, or scanned PDF) and verify each shows a clear error card with a working **Retry** button.

---

## Known Limitations

- Only the first `15,000` characters of extracted paper text (`MAX_CHARS`) are sent to the LLM for summarization (evidence verification checks against the full cleaned text).
- Scanned or image-only PDFs without embedded text cannot be summarized (no OCR is performed).
- The summary cache (`50` papers) and PDF cache (`20` PDFs) live in memory and reset when the server restarts.
- Exact PDF-page yellow highlight overlays inside the embedded browser PDF iframe are not implemented because browsers render proxied PDFs inside their native viewer sandbox; verbatim evidence quotes are displayed and highlighted in the **Concepts** and **Mind Map** panels instead.
