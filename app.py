import os
import socket
from app import create_app


app = create_app()


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return ""


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_ENV", "development").lower() == "development"
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5000"))
    use_https_dev = os.environ.get("ENABLE_HTTPS_DEV", "false").lower() == "true"
    ssl_ctx = "adhoc" if use_https_dev else None
    scheme = "https" if ssl_ctx else "http"
    lan_ip = _detect_lan_ip()

    print(f"DEEP INVOICE listening on {scheme}://127.0.0.1:{port} (PC/Laptop)")
    if host == "0.0.0.0" and lan_ip:
        print(f"Mobile / LAN access URL: {scheme}://{lan_ip}:{port}")

    app.run(host=host, port=port, debug=debug_mode, ssl_context=ssl_ctx)
