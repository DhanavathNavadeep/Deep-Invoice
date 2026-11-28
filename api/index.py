"""Vercel Python WSGI entrypoint for DEEP INVOICE."""

from app import create_app

app = create_app()
