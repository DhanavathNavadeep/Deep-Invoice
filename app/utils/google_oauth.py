import time

from flask import current_app
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token


_GOOGLE_TRANSPORT_REQ = google_requests.Request()
_VALID_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


def verify_google_identity_token(credential: str) -> dict:
    """Cryptographically verify a Google Identity Services ID token (JWT).

    Validates Google's RSA signature, issuer, audience (GOOGLE_CLIENT_ID),
    expiration, and verified email status.
    """
    client_id = (current_app.config.get("GOOGLE_CLIENT_ID") or "").strip()
    if not client_id:
        raise ValueError("Google Sign-In is not configured (GOOGLE_CLIENT_ID is missing).")

    token = (credential or "").strip()
    if not token or len(token) > 8192:
        raise ValueError("Missing or malformed Google identity credential.")

    try:
        claims = google_id_token.verify_oauth2_token(
            token,
            _GOOGLE_TRANSPORT_REQ,
            audience=client_id,
        )
    except Exception as exc:
        raise ValueError(f"Google token verification failed: {exc}") from exc

    if not isinstance(claims, dict):
        raise ValueError("Invalid Google identity claims.")
    if claims.get("iss") not in _VALID_ISSUERS:
        raise ValueError("Invalid Google token issuer.")
    if claims.get("aud") != client_id:
        raise ValueError("Invalid Google token audience.")

    now = int(time.time())
    if int(claims.get("exp") or 0) <= now:
        raise ValueError("Google identity token has expired.")

    sub = (claims.get("sub") or "").strip()
    email = (claims.get("email") or "").strip().lower()
    if not sub or not email:
        raise ValueError("Google token is missing subject or email.")
    if not claims.get("email_verified"):
        raise ValueError("Google account email must be verified.")

    return {
        "sub": sub,
        "email": email,
        "name": (claims.get("name") or email.split("@")[0]).strip(),
    }
