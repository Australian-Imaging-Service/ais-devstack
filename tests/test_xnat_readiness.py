import contextlib
import importlib.util
import io
import pathlib
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


path = pathlib.Path(__file__).parents[1] / "scripts" / "wait-for-xnat.py"
spec = importlib.util.spec_from_file_location("xnat_readiness", path)
readiness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(readiness)


class ReadinessTest(unittest.TestCase):
    @contextlib.contextmanager
    def server(self, statuses, redirect=None):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                status = statuses[min(len(requests) - 1, len(statuses) - 1)]
                self.send_response(status)
                if redirect:
                    self.send_header("Location", redirect)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_waits_through_restart(self):
        with self.server([503, 503, 200]) as (url, requests):
            self.assertTrue(readiness.wait_for_xnat(url, timeout=2, interval=0.01))
            self.assertEqual(requests, ["/app/template/Login.vm"] * 3)

    def test_persistent_outage_fails_within_budget(self):
        with self.server([503]) as (url, requests):
            self.assertFalse(readiness.wait_for_xnat(url, timeout=0.1, interval=0.02))
            self.assertGreater(len(requests), 1)

    def test_redirect_is_not_mistaken_for_ready(self):
        with self.server([200]) as (target, target_requests):
            with self.server([302], redirect=target) as (url, requests):
                self.assertFalse(readiness.wait_for_xnat(url, timeout=0.1, interval=0.02))
                self.assertGreater(len(requests), 0)
                self.assertEqual(target_requests, [])


if __name__ == "__main__":
    unittest.main()
