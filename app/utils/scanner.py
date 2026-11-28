import os
import re
import secrets
import uuid
from PIL import Image, UnidentifiedImageError


BARCODE_FORMATS = ["EAN-13", "EAN-8", "UPC-A", "UPC-E", "Code 128", "Code 39", "Custom"]
UNITS_OF_MEASUREMENT = ["pcs", "box", "pack", "kg", "g", "ltr", "ml", "mtr", "hrs", "session", "project", "month"]

UNSAFE_CODE_RE = re.compile(r"(<script|javascript:|data:text/html|vbscript:|onerror=|onload=)", re.IGNORECASE)
CODE39_RE = re.compile(r"^[A-Z0-9\-\.\ \$\/\+%]+$")
CODE128_RE = re.compile(r"^[\x20-\x7E]+$")


def generate_qr_identifier(item_type: str = "product") -> str:
    prefix = "DI-SRV" if item_type == "service" else "DI-PRD"
    return f"{prefix}-{secrets.token_hex(5).upper()}"


def _ean_upc_check_digit_valid(digits: str) -> bool:
    """Validate GS1 modulo-10 check digit for EAN-8, UPC-A (12), and EAN-13."""
    if not digits.isdigit():
        return False
    body = digits[:-1]
    check = int(digits[-1])
    total = 0
    # Alternating weight 3 and 1 starting from rightmost body digit
    for idx, ch in enumerate(reversed(body)):
        weight = 3 if idx % 2 == 0 else 1
        total += int(ch) * weight
    expected = (10 - (total % 10)) % 10
    return check == expected


def validate_barcode(barcode_number: str, barcode_format: str = "") -> tuple[bool, str, str]:
    """Validate user-entered retail barcode number against selected or inferred format.

    Returns (is_valid, normalized_code, resolved_format_or_error).
    """
    code = (barcode_number or "").strip()
    if not code:
        return True, "", ""
    if len(code) > 64 or UNSAFE_CODE_RE.search(code):
        return False, code, "Barcode contains invalid or unsafe characters."

    fmt = (barcode_format or "").strip()
    if fmt == "EAN-13":
        if not (len(code) == 13 and _ean_upc_check_digit_valid(code)):
            return False, code, "Invalid EAN-13 barcode (must be 13 digits with valid check digit)."
        return True, code, "EAN-13"
    if fmt == "EAN-8":
        if not (len(code) == 8 and _ean_upc_check_digit_valid(code)):
            return False, code, "Invalid EAN-8 barcode (must be 8 digits with valid check digit)."
        return True, code, "EAN-8"
    if fmt == "UPC-A":
        if not (len(code) == 12 and _ean_upc_check_digit_valid(code)):
            return False, code, "Invalid UPC-A barcode (must be 12 digits with valid check digit)."
        return True, code, "UPC-A"
    if fmt == "UPC-E":
        if not (code.isdigit() and len(code) in (6, 7, 8)):
            return False, code, "Invalid UPC-E barcode (must be 6-8 digits)."
        return True, code, "UPC-E"
    if fmt == "Code 39":
        norm = code.upper()
        if not CODE39_RE.match(norm):
            return False, code, "Invalid Code 39 barcode characters."
        return True, norm, "Code 39"
    if fmt == "Code 128":
        if not CODE128_RE.match(code):
            return False, code, "Invalid Code 128 ASCII characters."
        return True, code, "Code 128"

    # Auto-detect if format not explicitly forced
    if code.isdigit():
        if len(code) == 13 and _ean_upc_check_digit_valid(code):
            return True, code, "EAN-13"
        if len(code) == 12 and _ean_upc_check_digit_valid(code):
            return True, code, "UPC-A"
        if len(code) == 8 and _ean_upc_check_digit_valid(code):
            return True, code, "EAN-8"
    if CODE128_RE.match(code):
        return True, code, fmt or "Code 128"
    return False, code, "Unsupported barcode format or characters."


def parse_scanned_code(raw_code: str) -> tuple[bool, str, str]:
    """Sanitize scanned QR/barcode text and extract safe identifier without executing contents.

    Returns (is_valid, extracted_token, error_message).
    """
    text = (raw_code or "").strip()
    if not text:
        return False, "", "Empty code."
    if len(text) > 250 or any(ord(c) < 32 for c in text) or UNSAFE_CODE_RE.search(text):
        return False, "", "Invalid or unsafe code payload rejected."

    # Support DEEP INVOICE QR payload formats:
    # 1) DEEPINVOICE:ITEM:<qr_identifier>
    if text.upper().startswith("DEEPINVOICE:ITEM:"):
        ident = text.split(":", 2)[2].strip()
        if not ident or len(ident) > 80 or not re.match(r"^[A-Za-z0-9._-]+$", ident):
            return False, "", "Malformed DEEP INVOICE QR identifier."
        return True, ident, ""

    # 2) App lookup URL ending in /scanner/item/<qr_identifier> (optional query string)
    m = re.search(r"/scanner/item/([A-Za-z0-9._-]+?)/?(?:\?.*)?$", text)
    if m:
        return True, m.group(1), ""

    # Reject arbitrary external http(s) URLs not matching our item path
    if text.lower().startswith(("http://", "https://")):
        return False, "", "External URLs are not valid product or service codes."

    if len(text) > 80 or not re.match(r"^[A-Za-z0-9._\-\/\+\$% ]+$", text):
        return False, "", "Unsupported characters in scanned code."
    return True, text, ""


def save_uploaded_product_image(file_storage, upload_folder: str, allowed_extensions: set[str]) -> tuple[str | None, str | None]:
    if not file_storage or not file_storage.filename:
        return None, None
    filename = file_storage.filename.strip()
    if "." not in filename:
        return None, "Product image must have a valid extension (.png, .jpg, .webp)."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return None, "Unsupported product image format. Allowed: PNG, JPG, WEBP."

    os.makedirs(upload_folder, exist_ok=True)
    try:
        img = Image.open(file_storage.stream)
        img.verify()
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if ext == "png" else "RGB")
        img.thumbnail((600, 600))
        out_name = f"prod_{uuid.uuid4().hex}.png"
        img.save(os.path.join(upload_folder, out_name), format="PNG", optimize=True)
        return out_name, None
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "Uploaded product image is invalid."
