import os
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from PIL import Image, UnidentifiedImageError


EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HEX_COLOR_REGEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def clean_str(val, max_len: int = 500) -> str:
    if val is None:
        return ""
    text = str(val).strip()
    if len(text) > max_len:
        text = text[:max_len]
    return text


def sanitize_hex_color(val: str, fallback: str = "#2563EB") -> str:
    c = clean_str(val, 16)
    if HEX_COLOR_REGEX.match(c):
        return c.upper()
    return fallback


def is_valid_email(email: str) -> bool:
    if not email:
        return False
    return bool(EMAIL_REGEX.match(email.strip()))


def parse_decimal(val, default: str = "0.00", min_val=None, max_val=None) -> Decimal:
    try:
        raw = str(val).strip().replace(",", "")
        dec = Decimal(raw) if raw else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        dec = Decimal(default)
    if min_val is not None and dec < Decimal(str(min_val)):
        dec = Decimal(str(min_val))
    if max_val is not None and dec > Decimal(str(max_val)):
        dec = Decimal(str(max_val))
    return dec


def parse_date(val, fallback: date | None = None) -> date:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if not val:
        return fallback or date.today()
    try:
        return datetime.strptime(str(val).strip(), "%Y-%m-%d").date()
    except ValueError:
        return fallback or date.today()


def save_uploaded_logo(file_storage, upload_folder: str, allowed_extensions: set[str]) -> tuple[str | None, str | None]:
    """Validate an uploaded image via Pillow and save with a randomized UUID filename."""
    if not file_storage or not file_storage.filename:
        return None, None
    filename = file_storage.filename.strip()
    if "." not in filename:
        return None, "Logo file must have a valid image extension (.png, .jpg, .webp)."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return None, "Unsupported image format. Please upload PNG, JPG, or WEBP."

    os.makedirs(upload_folder, exist_ok=True)
    try:
        img = Image.open(file_storage.stream)
        img.verify()
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if ext == "png" else "RGB")
        img.thumbnail((600, 300))
        out_name = f"logo_{uuid.uuid4().hex}.png"
        out_path = os.path.join(upload_folder, out_name)
        img.save(out_path, format="PNG", optimize=True)
        return out_name, None
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "The uploaded file is not a valid image."


def save_uploaded_receipt(file_storage, receipt_folder: str, allowed_extensions: set[str]) -> tuple[str | None, str | None]:
    """Validate an uploaded expense receipt (PNG, JPG, WEBP, or PDF) and save safely outside static execution."""
    if not file_storage or not file_storage.filename:
        return None, None
    filename = file_storage.filename.strip()
    if "." not in filename:
        return None, "Receipt file must have a valid extension (.png, .jpg, .webp, .pdf)."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in allowed_extensions:
        return None, "Unsupported receipt format. Allowed: PNG, JPG, WEBP, PDF."

    os.makedirs(receipt_folder, exist_ok=True)
    if ext == "pdf":
        header = file_storage.stream.read(5)
        file_storage.stream.seek(0)
        if header != b"%PDF-":
            return None, "The uploaded PDF receipt does not have a valid PDF signature."
        out_name = f"receipt_{uuid.uuid4().hex}.pdf"
        out_path = os.path.join(receipt_folder, out_name)
        file_storage.save(out_path)
        return out_name, None

    try:
        img = Image.open(file_storage.stream)
        img.verify()
        file_storage.stream.seek(0)
        img = Image.open(file_storage.stream)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if ext == "png" else "RGB")
        img.thumbnail((1600, 1600))
        out_name = f"receipt_{uuid.uuid4().hex}.png"
        out_path = os.path.join(receipt_folder, out_name)
        img.save(out_path, format="PNG", optimize=True)
        return out_name, None
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "The uploaded receipt image is invalid."
