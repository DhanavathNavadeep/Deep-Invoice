import re
import time

from flask import current_app
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token


_GOOGLE_TRANSPORT_REQ = google_requests.Request()


def normalize_phone_e164(raw_phone: str, default_country_code: str = "+91") -> str:
    """Normalize a user-entered mobile/phone number into E.164 format when valid.

    Returns '' when empty or shorter than 8 digits.
    """
    text = (raw_phone or "").strip()
    if not text:
        return ""
    digits = re.sub(r"\D", "", text)
    if len(digits) < 8 or len(digits) > 15:
        return ""
    if text.startswith("+"):
        return f"+{digits}"
    if len(digits) == 10 and default_country_code.startswith("+"):
        return f"{default_country_code}{digits}"
    return f"+{digits}"


def verify_firebase_id_token(token: str) -> dict:
    """Cryptographically verify a Firebase ID token against Google's public x509 certs.

    Returns decoded token claims dict with normalized uid, provider, email, and phone_number.
    Raises ValueError on invalid, expired, or mismatched tokens.
    """
    clean_tok = (token or "").strip()
    if not clean_tok or len(clean_tok) > 8192:
        raise ValueError("Missing or malformed Firebase ID token.")

    fb_cfg = current_app.config.get("FIREBASE_CONFIG") or {}
    project_id = (fb_cfg.get("projectId") or "").strip()
    if not project_id:
        raise ValueError("Firebase Project ID is not configured on the server.")

    try:
        claims = google_id_token.verify_firebase_token(
            clean_tok,
            _GOOGLE_TRANSPORT_REQ,
            audience=project_id,
        )
    except Exception as exc:
        raise ValueError(f"Firebase token verification failed: {exc}") from exc

    if not isinstance(claims, dict):
        raise ValueError("Invalid token claims.")

    expected_iss = f"https://securetoken.google.com/{project_id}"
    if claims.get("iss") != expected_iss:
        raise ValueError("Invalid Firebase token issuer.")
    if claims.get("aud") != project_id:
        raise ValueError("Invalid Firebase token audience.")

    uid = (claims.get("sub") or claims.get("user_id") or "").strip()
    if not uid:
        raise ValueError("Firebase token missing subject user ID.")

    now = int(time.time())
    if int(claims.get("exp") or 0) <= now:
        raise ValueError("Firebase token has expired.")

    fb_meta = claims.get("firebase") or {}
    provider = (fb_meta.get("sign_in_provider") or "firebase").strip()

    return {
        "uid": uid,
        "provider": provider,
        "email": (claims.get("email") or "").strip().lower(),
        "email_verified": bool(claims.get("email_verified")),
        "phone_number": normalize_phone_e164(claims.get("phone_number") or ""),
        "name": (claims.get("name") or "").strip(),
    }
