"""Input validation and information extraction helpers."""

import re
from datetime import date


_NAME_RE = re.compile(r"^[^\W\d_]+\.?(?:[ '-][^\W\d_]+\.?)*$", re.UNICODE)
_PHONE_RE = re.compile(r"^[6-9]\d{9}$")
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
_RATING_RE = re.compile(r"(?<!\d)([1-5])\s*(?:/\s*5|stars?\b)", re.IGNORECASE)
_DATE_PATTERNS = (
    (re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"), "%Y-%m-%d"),
    (re.compile(r"(?<!\d)\d{1,2}[/-]\d{1,2}[/-]\d{4}(?!\d)"), None),
)
_ORDER_ID_RE = re.compile(r"\bORD\d+\b", re.IGNORECASE)
_COMPLAINT_KEYWORDS = (
    "cold",
    "late",
    "stale",
    "rude",
    "unclean",
    "dirty",
    "overpriced",
    "undercooked",
    "overcooked",
    "wrong",
    "missing",
    "spoiled",
    "terrible",
    "bad",
)


def validate_name(value: object) -> bool:
    """Return whether a name contains only letters and common name separators."""
    return isinstance(value, str) and bool(_NAME_RE.fullmatch(value.strip()))


def validate_phone(value: object) -> bool:
    """Return whether value is an Indian ten-digit mobile number starting 6-9."""
    return isinstance(value, str) and bool(_PHONE_RE.fullmatch(value))


def validate_email(value: object) -> bool:
    """Return whether value has a basic, conventional email-address structure."""
    return isinstance(value, str) and bool(_EMAIL_RE.fullmatch(value))


def extract_rating(text: str) -> int | None:
    """Extract the first rating from formats such as ``4/5`` or ``4 stars``."""
    if not isinstance(text, str):
        return None
    match = _RATING_RE.search(text)
    return int(match.group(1)) if match else None


def extract_food_items(text: str, menu_items: list[str]) -> list[str]:
    """Return distinct menu names mentioned in text, ordered by first mention."""
    if not isinstance(text, str):
        return []

    mentions: list[tuple[int, int, int, str]] = []
    for menu_index, item in enumerate(menu_items):
        if not isinstance(item, str) or not item:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(item)}(?!\w)", re.IGNORECASE)
        for match in pattern.finditer(text):
            mentions.append((match.start(), -len(item), menu_index, item))

    mentions.sort(key=lambda mention: (mention[0], mention[1], mention[2]))
    selected_spans: list[tuple[int, int]] = []
    selected_items: list[str] = []
    seen_items: set[str] = set()
    for start, negative_length, _, item in mentions:
        end = start - negative_length
        if item.casefold() in seen_items:
            continue
        if any(start < selected_end and end > selected_start
               for selected_start, selected_end in selected_spans):
            continue
        selected_spans.append((start, end))
        selected_items.append(item)
        seen_items.add(item.casefold())

    return selected_items


def extract_dates(text: str) -> list[str]:
    """Extract valid ISO, DD/MM/YYYY, or DD-MM-YYYY dates from text."""
    if not isinstance(text, str):
        return []

    found: list[tuple[int, str]] = []
    for pattern, date_format in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            candidate = match.group()
            try:
                if date_format:
                    date.fromisoformat(candidate)
                else:
                    separator = "/" if "/" in candidate else "-"
                    day, month, year = candidate.split(separator)
                    date(int(year), int(month), int(day))
            except ValueError:
                continue
            found.append((match.start(), candidate))

    found.sort(key=lambda item: item[0])
    return [candidate for _, candidate in found]


def extract_order_ids(text: str) -> list[str]:
    """Extract order IDs such as ``ORD123``, returning them in uppercase."""
    if not isinstance(text, str):
        return []
    return [match.group().upper() for match in _ORDER_ID_RE.finditer(text)]


def extract_complaint_keywords(text: str) -> list[str]:
    """Return complaint keywords found in text, in their configured order."""
    if not isinstance(text, str):
        return []
    return [
        keyword
        for keyword in _COMPLAINT_KEYWORDS
        if re.search(rf"\b{re.escape(keyword)}\b", text, re.IGNORECASE)
    ]
