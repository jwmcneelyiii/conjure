"""
Lightweight GitHub webhook listener for auto-deploying Conjure.
Listens for push events on the production branch and triggers a deploy.
Runs as a separate systemd service so it can restart Conjure without killing itself.
"""

import hashlib
import hmac
import os
import subprocess
import sys
from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = int(os.environ.get("DEPLOY_PORT", "9000"))
SECRET = os.environ.get("DEPLOY_SECRET", "")
DEPLOY_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy.sh")
BRANCH = os.environ.get("DEPLOY_BRANCH", "production")


class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/deploy":
            self.send_response(404)
            self.end_headers()
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        # Verify GitHub signature
        if SECRET:
            signature = self.headers.get("X-Hub-Signature-256", "")
            expected = "sha256=" + hmac.new(
                SECRET.encode(), body, hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(signature, expected):
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b"Invalid signature")
                print("Rejected: invalid signature")
                return

        # Check that this is a push to the target branch
        import json
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return

        ref = payload.get("ref", "")
        if ref != f"refs/heads/{BRANCH}":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(f"Ignored: push to {ref}, not {BRANCH}".encode())
            return

        # Trigger deploy
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Deploying...")
        print(f"Deploy triggered by push to {BRANCH}")

        try:
            result = subprocess.run(
                ["bash", DEPLOY_SCRIPT],
                capture_output=True, text=True, timeout=120
            )
            print(f"Deploy stdout: {result.stdout}")
            if result.returncode != 0:
                print(f"Deploy stderr: {result.stderr}")
        except subprocess.TimeoutExpired:
            print("Deploy timed out after 120s")

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format, *args):
        print(f"[webhook] {args[0]}")


if __name__ == "__main__":
    if not SECRET:
        print("WARNING: DEPLOY_SECRET not set — signature verification disabled!", file=sys.stderr)
    print(f"Listening on port {PORT} for pushes to {BRANCH}")
    server = HTTPServer(("0.0.0.0", PORT), WebhookHandler)
    server.serve_forever()
