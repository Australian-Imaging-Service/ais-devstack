#!/usr/bin/env python3
"""Wait through a bounded XNAT restart before starting an automation job."""

import argparse
import os
import sys
import time
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def wait_for_xnat(url, timeout=600, interval=10):
    if timeout <= 0 or interval <= 0:
        raise ValueError("timeout and interval must be positive")
    opener = urllib.request.build_opener(NoRedirect())
    deadline = time.monotonic() + timeout
    attempts = 0
    while time.monotonic() < deadline:
        attempts += 1
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            request = urllib.request.Request(
                url.rstrip("/") + "/app/template/Login.vm",
                headers={"User-Agent": "ais-devstack-readiness"},
            )
            with opener.open(request, timeout=min(5, remaining)) as response:
                if response.status == 200:
                    print(f"XNAT ready after {attempts} check(s)", flush=True)
                    return True
        except urllib.error.HTTPError as exc:
            print(f"Waiting for XNAT: HTTP {exc.code}", flush=True)
            exc.close()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"Waiting for XNAT: {type(exc).__name__}", flush=True)
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(interval, remaining))
    print(f"XNAT did not become ready within {timeout:g} seconds", file=sys.stderr)
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-seconds", type=float, default=600)
    parser.add_argument("--interval-seconds", type=float, default=10)
    args = parser.parse_args()
    return 0 if wait_for_xnat(
        os.environ.get("XNAT_URL", "http://xnat-web.ais-xnat.svc.cluster.local"),
        args.timeout_seconds,
        args.interval_seconds,
    ) else 1


if __name__ == "__main__":
    sys.exit(main())
