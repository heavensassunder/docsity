"""Web search for a unit/course code to identify its university.

Uses DuckDuckGo (no API key needed). Returns formatted snippets that are
passed to the AI, which decides the university from them. Returns "" on any
failure so the pipeline can continue with the AI's own knowledge.
"""


def search_unit_code(unit_code: str, max_results: int = 5) -> str:
    if not unit_code:
        return ""
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS

        query = f'"{unit_code}" university course'
        lines = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                title = (r.get("title") or "").strip()
                body = (r.get("body") or "").strip()
                if title or body:
                    lines.append(f"- {title}: {body}")
        return "\n".join(lines)
    except Exception:
        return ""
