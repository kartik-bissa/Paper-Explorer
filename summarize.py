import json
import os
import re
import unicodedata

from groq import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    Groq,
    RateLimitError,
)

MODEL = "openai/gpt-oss-20b"
MAX_CHARS = 15000
LLM_TIMEOUT_SECONDS = 60

PROMPT = """You explain research papers to students.
Return only JSON in this format:
{"problem": "", "method": "", "results": "", "limitations": "",
 "concepts": [{"name": "", "explanation": "", "evidence": ""}]}
"evidence" must be ONE short sentence copied word for word from the paper.
Do not rephrase, shorten or join sentences.
"limitations" must contain only weaknesses of the study that the authors state.
If none are stated, write "Not stated in the paper". Never guess.
Give exactly 5 concepts."""

_client = None
_client_key = None


class SummaryError(Exception):
    def __init__(self, message: str, status_code: int = 502, code: str = "summary_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def get_client() -> Groq:
    global _client, _client_key
    api_key = (os.environ.get("GROQ_API_KEY") or "").strip()
    if not api_key:
        raise SummaryError(
            "GROQ_API_KEY is not set in the server environment. Set it and retry.",
            status_code=503,
            code="missing_api_key",
        )
    if _client is None or _client_key != api_key:
        _client = Groq(api_key=api_key, timeout=LLM_TIMEOUT_SECONDS, max_retries=0)
        _client_key = api_key
    return _client


def _parse_json_content(raw_content) -> dict:
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise SummaryError(
            "The LLM returned an empty response. Please retry.",
            status_code=502,
            code="invalid_json",
        )

    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise SummaryError(
            "The LLM returned invalid JSON. Please click Retry to generate again.",
            status_code=502,
            code="invalid_json",
        ) from exc

    if not isinstance(data, dict):
        raise SummaryError(
            "The LLM response was not a JSON object. Please retry.",
            status_code=502,
            code="invalid_json",
        )

    return _validate_schema(data)


def _validate_schema(data: dict) -> dict:
    required_sections = ("problem", "method", "results", "limitations")
    validated = {}
    for key in required_sections:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise SummaryError(
                f"The LLM returned incomplete JSON (missing '{key}'). Please retry.",
                status_code=502,
                code="invalid_json",
            )
        validated[key] = value.strip()

    raw_concepts = data.get("concepts")
    if not isinstance(raw_concepts, list) or len(raw_concepts) == 0:
        raise SummaryError(
            "The LLM returned incomplete JSON (missing 'concepts'). Please retry.",
            status_code=502,
            code="invalid_json",
        )

    concepts = []
    for item in raw_concepts:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        explanation = item.get("explanation")
        evidence = item.get("evidence", "")
        if not isinstance(name, str) or not name.strip():
            continue
        concepts.append(
            {
                "name": name.strip(),
                "explanation": explanation.strip() if isinstance(explanation, str) else "",
                "evidence": evidence.strip() if isinstance(evidence, str) else "",
            }
        )

    if not concepts:
        raise SummaryError(
            "The LLM returned incomplete JSON (no valid concepts). Please retry.",
            status_code=502,
            code="invalid_json",
        )

    validated["concepts"] = concepts
    return validated


def summarize(text: str) -> dict:
    client = get_client()

    try:
        response = client.chat.completions.create(
            model=MODEL,
            temperature=0,
            max_completion_tokens=4096,
            messages=[
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": text[:MAX_CHARS]},
            ],
            response_format={"type": "json_object"},
        )
    except APITimeoutError as exc:
        raise SummaryError(
            "The LLM request timed out before finishing. Please click Retry.",
            status_code=504,
            code="llm_timeout",
        ) from exc
    except RateLimitError as exc:
        raise SummaryError(
            "Groq API rate limit reached. Please wait a moment and click Retry.",
            status_code=429,
            code="llm_rate_limit",
        ) from exc
    except AuthenticationError as exc:
        raise SummaryError(
            "Groq API key was rejected. Check GROQ_API_KEY and retry.",
            status_code=401,
            code="auth_error",
        ) from exc
    except APIConnectionError as exc:
        raise SummaryError(
            "Could not connect to Groq API. Check your internet connection and retry.",
            status_code=502,
            code="llm_connection_error",
        ) from exc
    except APIStatusError as exc:
        code = getattr(exc, "status_code", 502) or 502
        if code == 429:
            raise SummaryError(
                "Groq API rate limit reached. Please wait a moment and click Retry.",
                status_code=429,
                code="llm_rate_limit",
            ) from exc
        raise SummaryError(
            f"Groq API returned an error (HTTP {code}). Please retry.",
            status_code=502,
            code="llm_api_error",
        ) from exc

    if not getattr(response, "choices", None):
        raise SummaryError(
            "The LLM returned no choices. Please retry.",
            status_code=502,
            code="invalid_json",
        )

    message = response.choices[0].message
    return _parse_json_content(getattr(message, "content", None))


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[^a-z0-9]", "", s)


def verify(result: dict, text: str) -> dict:
    paper = normalize(text)
    verified_count = 0
    concepts = result.get("concepts", [])
    for concept in concepts:
        quote = normalize(concept.get("evidence", ""))
        is_verified = quote != "" and quote in paper
        concept["verified"] = is_verified
        if is_verified:
            verified_count += 1

    result["verified_count"] = verified_count
    result["total_concepts"] = len(concepts)
    return result
