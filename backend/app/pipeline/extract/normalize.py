"""Parsing and normalisation of amounts, dates, currencies and identifiers.

All money is handled as :class:`~decimal.Decimal` (never float). Number
parsing is locale-aware: ``1,234.56``, ``1.234,56``, ``1 234,56``, ``1'234.56``
and accounting negatives ``(123.45)`` are all understood; ambiguous inputs use
a document-level locale hint derived from the rest of the document.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

# --------------------------------------------------------------------------- #
# Numbers / amounts
# --------------------------------------------------------------------------- #
CURRENCY_CODES = {
    "USD", "EUR", "GBP", "INR", "BDT", "JPY", "CNY", "AUD", "CAD", "CHF", "SGD", "AED", "SAR",
    "ZAR", "SEK", "NOK", "DKK", "PLN", "NZD", "HKD", "MYR", "PKR", "LKR", "NPR", "THB", "IDR",
    "PHP", "KRW", "BRL", "MXN", "TRY", "RUB", "EGP", "NGN", "KES", "QAR", "KWD", "BHD", "OMR",
    "CZK", "HUF", "RON", "ILS", "VND", "TWD", "ARS", "CLP", "COP", "PEN", "MAD", "GHS", "UAH",
}
ZERO_DECIMAL = {"JPY", "KRW", "VND", "CLP", "IDR"}

# longest first so "US$" wins over "$"
SYMBOLS: list[tuple[str, str, float]] = [
    ("US$", "USD", 0.95), ("USD$", "USD", 0.95), ("CA$", "CAD", 0.95), ("C$", "CAD", 0.85),
    ("AU$", "AUD", 0.95), ("A$", "AUD", 0.85), ("NZ$", "NZD", 0.95), ("HK$", "HKD", 0.95),
    ("S$", "SGD", 0.85), ("R$", "BRL", 0.9), ("€", "EUR", 0.95), ("£", "GBP", 0.95),
    ("₹", "INR", 0.95), ("Rs.", "INR", 0.7), ("৳", "BDT", 0.95), ("Tk.", "BDT", 0.85),
    ("Tk", "BDT", 0.75), ("¥", "JPY", 0.6), ("₩", "KRW", 0.95), ("₱", "PHP", 0.95),
    ("₺", "TRY", 0.95), ("zł", "PLN", 0.9), ("₦", "NGN", 0.95), ("₫", "VND", 0.95),
    ("$", "USD", 0.6),
]
_SYMBOL_CHARS = "$€£¥₹৳₩₱₺₦₫"

# "1 234,56" (space-grouped, comma decimals) | "1,234.56" / "1.234,56" / "1'234.56" | "1234.56"
_NUM_BODY = (
    r"\d{1,3}(?: \d{3})+,\d{2}(?!\d)"
    r"|\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d{1,2})?(?!\d)"  # Indian lakh grouping 2,50,000.00
    r"|\d{1,3}(?:[,.  '’]\d{3})+(?:[.,]\d{1,4})?"
    r"|\d+(?:[.,]\d{1,4})?"
)
AMOUNT_RE = re.compile(
    r"(?P<neg>[-−–](?=[\d$€£¥₹৳])|\(\s*)?"
    r"(?P<pre>(?:US|CA|AU|NZ|HK|S|R|C|A)?\$|[€£¥₹৳₩₱₺₦₫]|Rs\.?|Tk\.?|\b[A-Z]{3}\b)?\s?"
    r"(?P<num>" + _NUM_BODY + r")"
    r"(?!\s*%)"
    r"\s?(?P<post>[€£₹৳]|\b[A-Z]{3}\b|zł|kr)?"
    r"(?P<close>\s*\))?"
)


@dataclass(frozen=True)
class AmountMatch:
    value: Decimal
    raw: str
    start: int
    end: int
    currency_hint: str | None
    decimals: int
    num_start: int = 0  # span of the digits only (for x-position mapping)
    num_end: int = 0


def detect_decimal_comma(text: str) -> bool:
    """True when the document predominantly uses ',' as the decimal separator."""
    comma = len(re.findall(r"\d[.  ]\d{3},\d{2}\b|\b\d{1,3},\d{2}\b(?![.,]\d)", text))
    dot = len(re.findall(r"\d,\d{3}\.\d{2}\b|\b\d{1,3}\.\d{2}\b(?![.,]\d)", text))
    return comma > dot


def normalize_number(num: str, decimal_comma: bool | None = None) -> Decimal | None:
    s = num.strip().replace(" ", "").replace(" ", "").replace("'", "").replace("’", "")
    if not s:
        return None
    has_c, has_d = "," in s, "." in s
    if has_c and has_d:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_c:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            s = s.replace(",", ".")
        elif len(parts) == 2 and len(parts[1]) == 3 and decimal_comma is True and len(parts[0]) <= 3:
            s = s.replace(",", ".")  # e.g. 0,125 in a decimal-comma document
        else:
            s = s.replace(",", "")
    elif has_d:
        parts = s.split(".")
        if len(parts) > 2:
            s = s.replace(".", "")
        elif len(parts[1]) == 3 and decimal_comma:
            s = s.replace(".", "")  # 1.234 in a decimal-comma document = 1234
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _currency_of(token: str | None) -> str | None:
    if not token:
        return None
    token = token.strip()
    if token.upper() in CURRENCY_CODES:
        return token.upper()
    return symbol_to_code(token)


def find_amounts(text: str, decimal_comma: bool | None = None) -> list[AmountMatch]:
    """Find money-like numbers, skipping dates, times, percentages, ranges and
    digits embedded in identifiers (INV-2024-001, PO4411, 10:30, 12/05/2024)."""
    out: list[AmountMatch] = []
    n = len(text)
    for m in AMOUNT_RE.finditer(text):
        num = m.group("num").rstrip("  '’")
        ns, ne = m.start("num"), m.start("num") + len(num)
        before = text[ns - 1] if ns > 0 else " "
        after = text[ne] if ne < n else " "
        after2 = text[ne + 1] if ne + 1 < n else " "
        if before.isalnum() and not m.group("pre"):
            continue  # glued to letters/digits: identifier
        if before in "/.:#+" or (before in "-−–" and not m.group("neg")):
            continue
        if m.group("neg") and m.start() > 0 and text[m.start() - 1].isalnum():
            continue  # hyphenated identifier such as INV-2024-0012
        if after.isdigit() or (after in ".," and after2.isdigit()):
            continue  # partial match of a longer token ("10%" -> "1", "7.25%" -> "7")
        if after.isalpha() and not m.group("post"):
            continue
        if after in "/:" and after2.isdigit():
            continue  # date or time
        if after in "-−–" and after2.isdigit():
            continue  # date or numeric range
        val = normalize_number(num, decimal_comma)
        if val is None:
            continue
        pre, post = m.group("pre"), m.group("post")
        cur = _currency_of(pre) or _currency_of(post)
        start = m.start()
        raw = m.group(0).strip()
        if pre and not _currency_of(pre):
            # a word such as "INV" or "QTY" precedes the number: not a currency
            start = ns
            raw = num
        neg = m.group("neg")
        if neg and ((neg.strip().startswith("(") and m.group("close")) or neg.strip() in "-−–"):
            val = -val
        decimals = len(re.split(r"[.,]", num)[-1]) if re.search(r"[.,]\d{1,4}$", num) else 0
        end = m.end("close") if m.group("close") else (m.end("post") if m.group("post") else ne)
        out.append(AmountMatch(val, raw, start, end, cur, decimals, ns, ne))
    return out


def parse_amount(text: str, decimal_comma: bool | None = None) -> Decimal | None:
    """Parse a single money value from a short string (last amount wins)."""
    if text is None:
        return None
    if isinstance(text, (int, float, Decimal)):
        try:
            return Decimal(str(text))
        except InvalidOperation:
            return None
    found = find_amounts(str(text), decimal_comma)
    return found[-1].value if found else None


def money(v: Decimal | None, places: int = 2) -> Decimal | None:
    if v is None:
        return None
    try:
        return v.quantize(Decimal(1).scaleb(-places))
    except InvalidOperation:
        return v


# --------------------------------------------------------------------------- #
# Currency
# --------------------------------------------------------------------------- #
def symbol_to_code(token: str) -> str | None:
    t = token.strip()
    for sym, code, _conf in SYMBOLS:
        if t == sym or t.rstrip(".") == sym.rstrip("."):
            return code
    return None


@dataclass(frozen=True)
class CurrencyGuess:
    code: str
    confidence: float
    evidence: str
    inferred: bool  # True when derived from an ambiguous symbol such as "$"


def detect_currency(text: str) -> CurrencyGuess | None:
    codes: dict[str, int] = {}
    for m in re.finditer(r"\b([A-Z]{3})\b", text):
        c = m.group(1)
        if c in CURRENCY_CODES:
            codes[c] = codes.get(c, 0) + 1
    if codes:
        best = max(codes, key=codes.get)
        return CurrencyGuess(best, 0.95, best, False)
    if re.search(r"\b(RMB|CNY)\b|元", text):
        return CurrencyGuess("CNY", 0.85, "RMB", False)
    for sym, code, conf in SYMBOLS:
        if sym.isalpha() or sym.endswith("."):
            pattern = r"(?<![A-Za-z])" + re.escape(sym) + r"(?=\s?\d)"
        else:
            pattern = re.escape(sym)
        if re.search(pattern, text):
            if sym == "$" and re.search(r"(?<![A-Z])(US|CA|AU|NZ|HK|S|R|C|A)\$", text):
                continue
            if code in ZERO_DECIMAL and re.search(re.escape(sym) + r"\s?\d[\d,.\s]*[.,](?!00\b)\d{2}\b", text):
                continue  # "¥1,234.56": a zero-decimal currency with cents is an OCR misread (often of ₹)
            return CurrencyGuess(code, conf, sym, conf < 0.8)
    # context clues only (no code or symbol printed / readable): Indian GST identifiers
    m = re.search(r"\b(GSTIN|CGST|SGST|IGST|UTGST)\b", text)
    if m:
        return CurrencyGuess("INR", 0.55, m.group(1), True)
    return None


# --------------------------------------------------------------------------- #
# Dates
# --------------------------------------------------------------------------- #
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"

DATE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ymd", re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")),
    ("dmy_text", re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-./]+" + _MON + r",?[\s\-./]+(\d{4}|\d{2})\b", re.IGNORECASE)),
    ("mdy_text", re.compile(r"\b" + _MON + r"[\s\-./]+(\d{1,2})(?:st|nd|rd|th)?,?[\s\-./]+(\d{4})\b", re.IGNORECASE)),
    ("numeric", re.compile(r"\b(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})\b")),
]


@dataclass(frozen=True)
class DateMatch:
    value: date
    raw: str
    start: int
    end: int
    ambiguous: bool


def _year(y: str) -> int:
    n = int(y)
    if len(y) == 2:
        return 2000 + n if n < 70 else 1900 + n
    return n


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        if not 1900 <= y <= 2100:
            return None
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str, dayfirst: bool | None = None) -> list[DateMatch]:
    """Find all dates. ``dayfirst`` resolves 03/04/2024-style ambiguity."""
    out: list[DateMatch] = []
    taken: list[tuple[int, int]] = []

    def overlaps(a: int, b: int) -> bool:
        return any(a < e and b > s for s, e in taken)

    for kind, pat in DATE_PATTERNS:
        for m in pat.finditer(text):
            if overlaps(m.start(), m.end()):
                continue
            ambiguous = False
            if kind == "ymd":
                d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            elif kind == "dmy_text":
                mon = _month(m.group(2))
                d = _safe_date(_year(m.group(3)), mon, int(m.group(1))) if mon else None
            elif kind == "mdy_text":
                mon = _month(m.group(1))
                d = _safe_date(int(m.group(3)), mon, int(m.group(2))) if mon else None
            else:
                a, sep, b, y = int(m.group(1)), m.group(2), int(m.group(3)), _year(m.group(4))
                if a > 12 and b <= 12:
                    d = _safe_date(y, b, a)
                elif b > 12 and a <= 12:
                    d = _safe_date(y, a, b)
                elif a <= 12 and b <= 12:
                    ambiguous = a != b
                    df = dayfirst if dayfirst is not None else (sep == ".")
                    d = _safe_date(y, b, a) if df else _safe_date(y, a, b)
                else:
                    d = None
            if d:
                out.append(DateMatch(d, m.group(0), m.start(), m.end(), ambiguous))
                taken.append((m.start(), m.end()))
    out.sort(key=lambda dm: dm.start)
    return out


def _month(token: str) -> int | None:
    t = token.lower().rstrip(".")
    if t in MONTHS:
        return MONTHS[t]
    return MONTHS.get(t[:3])


def parse_date(text: str, dayfirst: bool | None = None) -> date | None:
    if not text:
        return None
    if isinstance(text, date):
        return text
    found = find_dates(str(text), dayfirst)
    return found[0].value if found else None


def all_date_interpretations(text: str) -> set[date]:
    """Every date a string could denote (both day/month orders) — used by the
    grounding check so a correct ISO value from the LLM is accepted."""
    vals = {dm.value for dm in find_dates(text, True)} | {dm.value for dm in find_dates(text, False)}
    return vals


def infer_dayfirst(text: str, currency: str | None = None) -> bool | None:
    """Infer day/month order from unambiguous dates in the same document."""
    votes_df = votes_mf = 0
    for m in DATE_PATTERNS[3][1].finditer(text):
        a, b = int(m.group(1)), int(m.group(3))
        if a > 12 >= b:
            votes_df += 1
        elif b > 12 >= a:
            votes_mf += 1
    if votes_df or votes_mf:
        return votes_df >= votes_mf
    if re.search(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", text):
        return True
    if currency == "USD":
        return False
    if currency in {"EUR", "GBP", "INR", "BDT", "AUD", "NZD", "SGD", "ZAR", "PKR", "AED"}:
        return True
    return None


# --------------------------------------------------------------------------- #
# Identifiers / names
# --------------------------------------------------------------------------- #
LEGAL_SUFFIXES = {
    "inc", "incorporated", "ltd", "limited", "llc", "llp", "lp", "plc", "gmbh", "ag", "sa", "sas",
    "sarl", "bv", "nv", "co", "company", "corp", "corporation", "pvt", "pte", "pty", "srl", "spa",
    "oy", "ab", "as", "kk", "kg", "kgaa", "ohg", "mbh", "se", "ek", "ug", "the",
}


def norm_space(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "")).strip()


def norm_invoice_number(s: str | None) -> str | None:
    if not s:
        return None
    out = re.sub(r"[^0-9A-Za-z]", "", unicodedata.normalize("NFKC", s)).upper()
    return out or None


def norm_company(s: str | None) -> str | None:
    if not s:
        return None
    t = unicodedata.normalize("NFKD", s)
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()  # Zänker == Zanker
    t = re.sub(r"&", " and ", t)
    t = re.sub(r"[^\w\s]", " ", t)
    words = [w for w in t.split() if w not in LEGAL_SUFFIXES]
    out = " ".join(words).strip()
    return out or None


def clean_party_name(s: str | None) -> str | None:
    if not s:
        return None
    s = norm_space(s)
    s = re.sub(r"^[\s:;,.\-|]+|[\s:;,\-|]+$", "", s)
    # OCR confusions inside legal suffixes ("Pvt Lid", "Co. 1td", "Acme lnc")
    s = re.sub(r"(?i)\b(pvt|co|private|pte|pty|company)(\.?)\s+(?:lid|itd|1td|l1d|ltd)\b", r"\1\2 Ltd", s)
    s = re.sub(r"\blnc\b(\.?)$", r"Inc\1", s)
    return s or None
