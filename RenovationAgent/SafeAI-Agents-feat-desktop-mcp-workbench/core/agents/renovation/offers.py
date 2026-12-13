"""Reading sizes, delivery costs and the customer's conditions out of text (no model here)."""

from __future__ import annotations

import re

PRICE_RE = re.compile(
    r"(?:₪\s*(?P<a>\d[\d,]*(?:\.\d+)?))"
    r"|(?:(?P<b>\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח|ש״ח|ש''ח|שח|שקלים|שקל|ILS|NIS))")

_NUM = r"\d{1,4}(?:\.\d+)?"
_UNIT = r"(?:ס\"מ|ס״מ|ס''מ|סמ|סנטימטרים|סנטימטר|מ\"מ|מ״מ|ממ|cm|mm)"
_SIZE_RE = re.compile(
    rf"(?<![\d.,])({_NUM})\s*(?:{_UNIT})?\s*(?:[xX×*/]|על)\s*({_NUM})(?![\d.,]*\d)\s*({_UNIT})?")
_ONE_RE = re.compile(rf"(?<![\d.,])({_NUM})\s*({_UNIT})")
_SIZE_WORD_RE = re.compile(r"מידות|מידה|רוחב|אורך|גודל")
_DELIVERY_RE = re.compile(r"משלוח|הובל|shipping|delivery", re.IGNORECASE)
_FREE_RE = re.compile(r"חינם|ללא עלות|ללא תשלום|כולל\s+(?:ה?משלוח|הובלה)|free", re.IGNORECASE)


def to_number(raw) -> float | None:
    try:
        return float(str(raw).replace(",", "").replace("₪", "").strip())
    except (TypeError, ValueError):
        return None


def prices_in(text: str) -> list[float]:
    found = (to_number(m.group("a") or m.group("b")) for m in PRICE_RE.finditer(text or ""))
    return [n for n in found if n is not None]


# ------------------------------------------------------------------------------ sizes

def _cm(value: str, unit: str | None) -> float:
    n = float(value)
    if unit and unit[0] + unit[-1] in ("ממ", "mm"):
        return n / 10
    return n * 100 if n < 5 and not unit else n          # "1.2x2.6" is written in metres


def sizes_in(text: str) -> list[tuple[float, ...]]:
    """Two-sided sizes in cm, small side first, so 150x70 and 70x150 are the same size."""
    return [tuple(sorted((_cm(a, unit), _cm(b, unit))))
            for a, b, unit in _SIZE_RE.findall(text or "")]


def size_of(text: str) -> tuple[float, ...]:
    """The first size in a text: two sides if it has them, else a single side, else ()."""
    both = sizes_in(text)
    if both:
        return both[0]
    # a lone small number is a thickness or a pipe size, not the size of the product
    singles = [n for m in _ONE_RE.finditer(text or "") if (n := _cm(*m.groups())) >= 20]
    return (singles[0],) if singles else ()


def size_match(wanted: tuple[float, ...], found: tuple[float, ...]) -> str:
    """exact | different | unknown. "" when the customer asked for no size."""
    if not wanted:
        return ""
    if not found:
        return "unknown"
    missing = [w for w in wanted if not any(abs(w - f) < 0.6 for f in found)]
    if len(found) < len(wanted):                        # only one side is published
        single_fits = any(abs(w - f) < 0.6 for w in wanted for f in found)
        return "unknown" if single_fits else "different"
    return "different" if missing else "exact"


def format_size(size: tuple[float, ...]) -> str:
    return "×".join(f"{s:g}" for s in size)


def size_lines(text: str, limit: int = 3) -> list[str]:
    lines = [x for x in (text or "").split("\n") if _SIZE_WORD_RE.search(x) and re.search(r"\d", x)]
    return [x[:90] for x in lines[:limit]]


# --------------------------------------------------------------------------- delivery

def delivery_lines(text: str, limit: int = 4) -> list[str]:
    """The parts of a page that talk about delivery and state a price or 'free'."""
    out: list[str] = []
    for line in (text or "").split("\n"):
        for m in _DELIVERY_RE.finditer(line):
            start = max(0, m.start() - 25)
            part = line[start:m.end() + 85].strip()
            if (prices_in(part) or _FREE_RE.search(part)) and not any(
                    part[25:60] in seen for seen in out):
                out.append(part)
    # a line with a stated price says more than a general "free delivery" banner
    return sorted(out, key=lambda p: not prices_in(p))[:limit]


def supports_delivery(fee: float, lines: list[str]) -> str:
    """The line that states this fee, or "" when none does."""
    for line in lines:
        if (fee == 0 and _FREE_RE.search(line)) or (fee > 0 and fee in prices_in(line)):
            return line
    return ""


# ------------------------------------------------------------- what the customer asked

def wants_delivery(text: str) -> bool:
    return bool(_DELIVERY_RE.search(text)) and not re.search(
        r"(?:בלי|ללא|לא כולל)\s+(?:ה?משלוח|ה?הובלה)", text)


def budget_in(text: str) -> float | None:
    found = [p for p in prices_in(text) if p >= 20]
    return max(found) if found else None
