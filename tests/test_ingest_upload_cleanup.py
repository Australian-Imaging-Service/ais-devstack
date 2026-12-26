"""Run the retention job against a fake SeaweedFS filer."""

import json
import os
import subprocess
import sys
import textwrap
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

MANIFEST = Path(__file__).parents[1] / "manifests/ingest-uploaded-retention.yaml"
UPLOADS = "/buckets/ingest-bucket/.uploads"


def retention_script():
    text = MANIFEST.read_text()
    body = text.split("  retention.py: |\n", 1)[1].split("\n---\n", 1)[0]
    return textwrap.dedent(body)


def entry(path, hours_old):
    when = datetime.now(timezone.utc) - timedelta(hours=hours_old)
    return {"FullPath": path, "Mtime": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "Mode": 0}


class UploadCleanupTest(unittest.TestCase):
    def run_job(self, uploads):
        """uploads: name -> (directory age, [part ages]). Return deleted names."""
        tree = {UPLOADS: [entry(f"{UPLOADS}/{n}", age) for n, (age, _) in sorted(uploads.items())]}
        for name, (_, parts) in uploads.items():
            tree[f"{UPLOADS}/{name}"] = [
                entry(f"{UPLOADS}/{name}/{i:05d}.part", age) for i, age in enumerate(parts)
            ]
        deleted = []

        class Filer(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlparse(self.path)
                query = parse_qs(url.query)
                last = query.get("lastFileName", [""])[0]
                entries = [e for e in tree.get(unquote(url.path).rstrip("/"), [])
                           if e["FullPath"].rsplit("/", 1)[-1] > last]
                body = json.dumps({"Entries": entries[: int(query["limit"][0])] or None}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                deleted.append(unquote(urlparse(self.path).path).rsplit("/", 1)[-1])
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Filer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            env = dict(os.environ, FILER_URL=f"http://127.0.0.1:{server.server_port}")
            subprocess.run([sys.executable, "-c", retention_script()], env=env, check=True,
                           capture_output=True, timeout=60)
        finally:
            server.shutdown()
            server.server_close()
        return deleted

    def test_removes_only_idle_uploads(self):
        self.assertEqual(
            self.run_job({
                "failed": (10, [10, 9, 4]),
                "long-running": (10, [10, 5, 0.1]),
                "just-started": (0.1, []),
                "abandoned-empty": (4, []),
            }),
            ["abandoned-empty", "failed"],
        )

    def test_recent_part_on_second_page_counts(self):
        self.assertEqual(self.run_job({"big": (10, [10] * 1000 + [0.1])}), [])


if __name__ == "__main__":
    unittest.main()
