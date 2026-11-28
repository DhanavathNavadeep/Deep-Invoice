from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from flask import has_request_context
from flask_login import current_user


CURRENCY_META = {
    "INR": {"symbol": "₹", "code": "INR", "name": "Indian Rupee", "pdf_symbol": "Rs. "},
    "USD": {"symbol": "$", "code": "USD", "name": "US Dollar", "pdf_symbol": "$"},
    "EUR": {"symbol": "€", "code": "EUR", "name": "Euro", "pdf_symbol": "EUR "},
    "GBP": {"symbol": "£", "code": "GBP", "name": "British Pound", "pdf_symbol": "GBP "},
}

ALLOWED_DATE_FORMATS = [
    ("%d %b %Y", "28 Nov 2026"),
    ("%Y-%m-%d", "2026-11-28"),
    ("%d/%m/%Y", "28/11/2026"),
    ("%m/%d/%Y", "11/28/2026"),
]


def get_currency_symbol(currency: str, for_pdf: bool = False) -> str:
    meta = CURRENCY_META.get((currency or "INR").upper(), CURRENCY_META["INR"])
    return meta["pdf_symbol"] if for_pdf else meta["symbol"]


def format_indian_number(value: Decimal) -> str:
    """Format number with Indian 2,2,3 comma grouping for INR."""
    quantized = Decimal(value or 0).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if quantized < 0 else ""
    quantized = abs(quantized)
    int_part, dec_part = f"{quantized:.2f}".split(".")
    if len(int_part) <= 3:
        grouped = int_part
    else:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        parts = []
        while len(rest) > 2:
            parts.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            parts.append(rest)
        grouped = ",".join(reversed(parts)) + "," + last3
    return f"{sign}{grouped}.{dec_part}"


def format_currency(amount, currency: str = "INR", for_pdf: bool = False) -> str:
    code = (currency or "INR").upper()
    dec = Decimal(str(amount or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    symbol = get_currency_symbol(code, for_pdf=for_pdf)
    if code == "INR":
        formatted = format_indian_number(dec)
    else:
        formatted = f"{dec:,.2f}"
    if dec < 0 and formatted.startswith("-"):
        return f"-{symbol}{formatted[1:]}"
    return f"{symbol}{formatted}"


def format_date(val, fmt: str | None = None) -> str:
    if not val:
        return "—"
    if not fmt and has_request_context():
        try:
            if current_user and current_user.is_authenticated:
                biz = current_user.get_active_business()
                if biz and biz.date_format:
                    fmt = biz.date_format
        except Exception:
            pass
    fmt = fmt or "%d %b %Y"
    if isinstance(val, (datetime, date)):
        return val.strftime(fmt)
    return str(val)


_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]
_TENS = [
    "", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"
]


def _two_digits(n: int) -> str:
    if n == 0:
        return ""
    if n < 20:
        return _ONES[n]
    return (_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")).strip()


def _three_digits(n: int) -> str:
    if n == 0:
        return ""
    if n < 100:
        return _two_digits(n)
    rem = n % 100
    return (_ONES[n // 100] + " Hundred" + (" " + _two_digits(rem) if rem else "")).strip()


def number_to_words_indian(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    crore = n // 10000000
    n %= 10000000
    lakh = n // 100000
    n %= 100000
    thousand = n // 1000
    n %= 1000
    if crore:
        parts.append(f"{number_to_words_indian(crore)} Crore")
    if lakh:
        parts.append(f"{_two_digits(lakh)} Lakh")
    if thousand:
        parts.append(f"{_two_digits(thousand)} Thousand")
    if n:
        parts.append(_three_digits(n))
    return " ".join(parts).strip()


def amount_in_words(amount, currency: str = "INR") -> str:
    dec = abs(Decimal(str(amount or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    whole = int(dec)
    frac = int((dec - whole) * 100)
    code = (currency or "INR").upper()
    unit_map = {
        "INR": ("Rupees", "Paise"),
        "USD": ("Dollars", "Cents"),
        "EUR": ("Euros", "Cents"),
        "GBP": ("Pounds", "Pence"),
    }
    major, minor = unit_map.get(code, (code, "Cents"))
    words = f"{major} {number_to_words_indian(whole)}"
    if frac:
        words += f" and {_two_digits(frac)} {minor}"
    return f"{words} Only"
