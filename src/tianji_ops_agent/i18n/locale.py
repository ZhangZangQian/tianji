"""Accept-Language parsing and locale normalization for API requests."""

from __future__ import annotations

_SUPPORTED = ("en-US", "zh-CN")


def normalize_locale(accept_language: str | None) -> str:
    """Pick the best supported locale from an Accept-Language header value."""
    if not accept_language:
        return "en-US"
    for raw_range in accept_language.split(","):
        tag, _, _quality = raw_range.partition(";")
        tag = tag.strip()
        if not tag:
            continue
        if tag.lower().startswith("zh"):
            return "zh-CN"
        if tag.lower().startswith("en"):
            return "en-US"
    return "en-US"
