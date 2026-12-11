"""Substring search patterns with LIKE wildcards escaped, so '%' and '_' in a query match themselves."""
LIKE_ESCAPE = "\\"


def contains_pattern(q: str) -> str:
    escaped = q.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", LIKE_ESCAPE + "%").replace("_", LIKE_ESCAPE + "_")
    return f"%{escaped}%"
