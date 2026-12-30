"""AI metadata generation.

Reads the first pages of a document (which contain the unit code) plus web
search results for that unit code, and returns the metadata Docsity needs:
university, subject, title, description, document type and typology.

Supports OpenAI, Anthropic and Google Gemini — pick one in the settings and
paste your API key. A cheap/fast model is recommended (thousands of calls).
"""
import json
import re

DOC_TYPES = [
    "Notes", "Summaries", "Exercises", "Past exams", "Essays",
    "Projects", "Presentations", "Guides", "Others",
]
TYPOLOGIES = [
    "Exercises", "Exams", "Quizzes", "Notes", "Summaries",
    "Past exams", "Essays", "Projects", "Presentations", "Guides",
]

SYSTEM_PROMPT = """You prepare study documents for sale on Docsity. You are given the first pages of a document and optional web search results about its unit code. Return ONLY a JSON object (no markdown fences, no commentary) with these fields:
- "unit_code": the course/unit code found in the document (e.g. "NURS 6531"), or null
- "university": the university this document belongs to. Use the web search results when available; otherwise use your best knowledge, or null if unknown.
- "subject": the short subject name as it would appear on Docsity (e.g. "Nursing")
- "title": a catchy, searchable title, MAXIMUM 90 characters, include the unit code when known
- "description": 2-4 useful sentences describing the content and topics covered from the supplied pages and unit code, MAXIMUM 1000 characters
- "filename": a clean descriptive PDF filename stem without an extension, preferably unit code, subject, document type and year separated by underscores (example: NURS_6531_Nursing_Exam_Prep_2026)
- "doc_type": exactly one of: {doc_types}
- "typology": exactly one of: {typologies}
- "academic_year": e.g. "2026/2027" if stated or clearly guessable, else null
""".format(doc_types=", ".join(DOC_TYPES), typologies=", ".join(TYPOLOGIES))


def analyze_document(text: str, filename: str, provider: str, api_key: str,
                     model: str, search_results: str = "") -> dict:
    """Call the configured AI provider and return sanitized metadata dict."""
    user_msg = f"File name: {filename}\n\nFirst pages text:\n---\n{text[:6000]}\n---\n"
    if search_results:
        user_msg += f"\nWeb search results for the unit code:\n---\n{search_results[:3000]}\n---\n"

    raw = _call_provider(provider, api_key, model, user_msg)
    data = _parse_json(raw)

    data["title"] = str(data.get("title") or filename).strip()[:90]
    data["description"] = str(data.get("description") or "").strip()[:1000]
    data["filename"] = str(data.get("filename") or data.get("file_name") or "").strip()
    data["university"] = (data.get("university") or "").strip()
    data["subject"] = (data.get("subject") or "").strip()
    data["doc_type"] = (data.get("doc_type") or "Notes").strip()
    data["typology"] = (data.get("typology") or "Notes").strip()
    data["academic_year"] = (data.get("academic_year") or "").strip()
    data["unit_code"] = (data.get("unit_code") or "").strip()
    return data


def _call_provider(provider: str, api_key: str, model: str, user_msg: str) -> str:
    provider = (provider or "openai").lower()
    if provider == "openai":
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.2,
        )
        return resp.choices[0].message.content or ""
    if provider == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model=model,
            max_tokens=1000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_msg}],
        )
        return "".join(b.text for b in resp.content if hasattr(b, "text"))
    if provider == "gemini":
        import google.generativeai as genai
        genai.configure(api_key=api_key)
        m = genai.GenerativeModel(model)
        resp = m.generate_content(SYSTEM_PROMPT + "\n\n" + user_msg)
        return resp.text or ""
    raise ValueError(f"Unknown AI provider: {provider!r} (use openai, anthropic or gemini)")


def _parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"AI did not return JSON: {raw[:200]!r}")
    return json.loads(text[start:end + 1])
