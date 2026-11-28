import re


INDIAN_STATES = [
    ("37", "Andhra Pradesh"),
    ("12", "Arunachal Pradesh"),
    ("18", "Assam"),
    ("10", "Bihar"),
    ("22", "Chhattisgarh"),
    ("30", "Goa"),
    ("24", "Gujarat"),
    ("06", "Haryana"),
    ("02", "Himachal Pradesh"),
    ("20", "Jharkhand"),
    ("29", "Karnataka"),
    ("32", "Kerala"),
    ("23", "Madhya Pradesh"),
    ("27", "Maharashtra"),
    ("14", "Manipur"),
    ("17", "Meghalaya"),
    ("15", "Mizoram"),
    ("13", "Nagaland"),
    ("21", "Odisha"),
    ("03", "Punjab"),
    ("08", "Rajasthan"),
    ("11", "Sikkim"),
    ("33", "Tamil Nadu"),
    ("36", "Telangana"),
    ("16", "Tripura"),
    ("09", "Uttar Pradesh"),
    ("05", "Uttarakhand"),
    ("19", "West Bengal"),
    ("35", "Andaman and Nicobar Islands"),
    ("04", "Chandigarh"),
    ("26", "Dadra and Nagar Haveli and Daman and Diu"),
    ("07", "Delhi"),
    ("01", "Jammu and Kashmir"),
    ("38", "Ladakh"),
    ("31", "Lakshadweep"),
    ("34", "Puducherry"),
    ("97", "Other Territory"),
]

STATE_NAMES = [name for _, name in INDIAN_STATES]
STATE_CODE_BY_NAME = {name.lower(): code for code, name in INDIAN_STATES}
STATE_NAME_BY_CODE = {code: name for code, name in INDIAN_STATES}

GSTIN_REGEX = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$")


def is_valid_gstin(gstin: str) -> bool:
    if not gstin:
        return True
    return bool(GSTIN_REGEX.match(gstin.strip().upper()))


def extract_state_from_gstin(gstin: str) -> str:
    if not gstin or len(gstin) < 2:
        return ""
    return STATE_NAME_BY_CODE.get(gstin[:2], "")


def determine_gst_supply_type(
    is_gst_enabled: bool,
    seller_state: str,
    place_of_supply: str,
    seller_gstin: str = "",
    buyer_gstin: str = "",
) -> str:
    """Return 'non_gst', 'intra_state' (CGST+SGST), or 'inter_state' (IGST)."""
    if not is_gst_enabled:
        return "non_gst"

    s_state = (seller_state or "").strip().lower()
    if not s_state and seller_gstin:
        s_state = extract_state_from_gstin(seller_gstin).lower()

    p_state = (place_of_supply or "").strip().lower()
    if not p_state and buyer_gstin:
        p_state = extract_state_from_gstin(buyer_gstin).lower()

    if s_state and p_state and s_state != p_state:
        return "inter_state"
    return "intra_state"
