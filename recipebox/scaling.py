"""Parse the leading quantity of an ingredient line and scale it.

Handles: 2 | 1.5 | .5 | 1/2 | 1 1/2 | ½ | 1½ | 1 ½ | 2-3 | 2 to 3 | 2–3.
The parsed numbers are emitted into the HTML as data attributes so the static
site can rescale in the browser without re-parsing (see static/app.js).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

UNICODE_FRACTIONS = {
    "½": Fraction(1, 2), "⅓": Fraction(1, 3), "⅔": Fraction(2, 3), "¼": Fraction(1, 4),
    "¾": Fraction(3, 4), "⅕": Fraction(1, 5), "⅖": Fraction(2, 5), "⅗": Fraction(3, 5),
    "⅘": Fraction(4, 5), "⅙": Fraction(1, 6), "⅚": Fraction(5, 6), "⅛": Fraction(1, 8),
    "⅜": Fraction(3, 8), "⅝": Fraction(5, 8), "⅞": Fraction(7, 8),
}
_UF = "".join(UNICODE_FRACTIONS)

# one number: mixed "1 1/2", "1½", "1 ½", fraction, unicode fraction, decimal, int
_NUM = (
    rf"(?:\d+\s+\d+\s*/\s*\d+"      # 1 1/2
    rf"|\d+\s*[{_UF}]"              # 1½ / 1 ½
    rf"|\d+\s*/\s*\d+"              # 1/2
    rf"|[{_UF}]"                    # ½
    rf"|\d*\.\d+|\d+)"              # .5 1.5 2
)
_QTY_RE = re.compile(rf"^\s*(?P<a>{_NUM})(?:\s*(?:-|–|—|to)\s*(?P<b>{_NUM}))?(?![\d/])")


def parse_number(s: str) -> Fraction:
    s = s.strip()
    total = Fraction(0)
    # trailing unicode fraction
    if s and s[-1] in UNICODE_FRACTIONS:
        total += UNICODE_FRACTIONS[s[-1]]
        s = s[:-1].strip()
        if not s:
            return total
    parts = s.split()
    if len(parts) == 2:  # mixed number "1 1/2"
        return total + Fraction(parts[0]) + Fraction(parts[1].replace(" ", ""))
    return total + Fraction(s.replace(" ", ""))


@dataclass
class Quantity:
    low: Fraction
    high: Fraction | None
    text: str   # the matched text, as written
    rest: str   # remainder of the line


def parse_quantity(line: str) -> Quantity | None:
    m = _QTY_RE.match(line)
    if not m:
        return None
    try:
        low = parse_number(m.group("a"))
        high = parse_number(m.group("b")) if m.group("b") else None
    except (ValueError, ZeroDivisionError):
        return None
    return Quantity(low, high, m.group(0).strip(), line[m.end():])


_NICE = [(f, ch) for ch, f in UNICODE_FRACTIONS.items() if f.denominator in (2, 3, 4, 6, 8)]


def format_number(x: float | Fraction) -> str:
    """Format as a friendly cook's number: 1½, ⅓, 2.4 (falls back to 1-2 decimals)."""
    x = float(x)
    if x <= 0:
        return "0"
    whole = int(x)
    frac = x - whole
    if frac < 0.04:
        return str(whole)
    if frac > 0.96:
        return str(whole + 1)
    best = min(_NICE, key=lambda p: abs(float(p[0]) - frac))
    if abs(float(best[0]) - frac) < 0.02:
        return f"{whole}{best[1]}" if whole else best[1]
    return f"{x:.2f}".rstrip("0").rstrip(".") if x < 10 else f"{x:.1f}".rstrip("0").rstrip(".")


def scale_line(line: str, factor: float) -> str:
    q = parse_quantity(line)
    if not q or factor == 1:
        return line
    text = format_number(q.low * Fraction(factor).limit_denominator(1000))
    if q.high is not None:
        text += "–" + format_number(q.high * Fraction(factor).limit_denominator(1000))
    return text + q.rest


def scale_factor(base_servings: float | None, servings: float | None, scale: float | None) -> float:
    if scale:
        return float(scale)
    if servings and base_servings:
        return float(servings) / float(base_servings)
    return 1.0
