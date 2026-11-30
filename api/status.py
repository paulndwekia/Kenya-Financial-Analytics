import os
from http.server import BaseHTTPRequestHandler

import psycopg


def check_database_connection():
    """Raise when the KFA API cannot reach its backing database."""
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not configured.")

    with psycopg.connect(database_url, connect_timeout=4) as conn:
        conn.execute("SELECT 1")


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            check_database_connection()
            status_code = 200
            payload = b"ONLINE"
        except Exception:
            # Keep internal connection details out of a public health endpoint.
            status_code = 503
            payload = b"OFFLINE"

        self.send_response(status_code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store, no-cache, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)
