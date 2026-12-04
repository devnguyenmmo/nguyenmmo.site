"""Production Waitress WSGI launcher for the Comment Verification microservice."""

import os
import sys

SERVICE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(os.path.dirname(SERVICE_DIR))
for _p in (PROJECT_ROOT, SERVICE_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from waitress import serve
from services.check_service.app import app as flask_app, bootstrap_cookie_pool, start_cookie_manager


def main():
    host = os.environ.get("CHECK_SERVICE_HOST", "0.0.0.0")
    port = int(os.environ.get("CHECK_SERVICE_PORT", "5000"))
    threads = int(os.environ.get("CHECK_SERVICE_THREADS", "100"))

    print(" * Bootstrapping cookie pool...", flush=True)
    bootstrap_cookie_pool()
    start_cookie_manager()
    print(" * Cookie pool ready!", flush=True)
    print(f" * Serving Check Service on http://{host}:{port} (waitress, {threads} threads)", flush=True)
    serve(flask_app, host=host, port=port, threads=threads, channel_timeout=300)


if __name__ == "__main__":
    main()
