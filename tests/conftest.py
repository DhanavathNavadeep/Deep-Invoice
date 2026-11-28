import re
import pytest

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import Business, User


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.drop_all()
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def extract_csrf(html_bytes: bytes) -> str:
    text = html_bytes.decode("utf-8", errors="ignore")
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', text)
    assert m, "CSRF token not found in HTML response"
    return m.group(1)


def register_user(client, full_name: str, business_name: str, email: str, password: str = "StrongPass123!"):
    resp = client.get("/register")
    token = extract_csrf(resp.data)
    return client.post(
        "/register",
        data={
            "csrf_token": token,
            "full_name": full_name,
            "business_name": business_name,
            "email": email,
            "currency": "INR",
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=True,
    )


def login_user(client, email: str, password: str = "StrongPass123!"):
    resp = client.get("/login")
    token = extract_csrf(resp.data)
    return client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": email,
            "password": password,
        },
        follow_redirects=True,
    )


def logout_user(client):
    resp = client.get("/dashboard")
    token = extract_csrf(resp.data)
    return client.post("/logout", data={"csrf_token": token}, follow_redirects=True)
