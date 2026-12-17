#!/usr/bin/env python3
"""Container healthcheck for EduAssess (used by the Dockerfile).

GETs ``/eduassess/api/health/`` on localhost. That endpoint requires a
staff session or a read-scoped API key, so:

* With ``EDUASSESS_HEALTHCHECK_KEY`` set to a read-scoped API key, this
  is a real health check: exit 0 only on HTTP 200 (the payload also
  reports ``db_ok``; create the key in the staff API-keys page).
* Without a key, HTTP 403 (auth gate answering) also exits 0. That
  proves the app process is up and routing, but NOT that the database
  is reachable -- the auth check runs before the DB probe. Treat the
  no-key variant as a liveness check only; see docs/deployment.md.

The key is read from the environment and sent as ``X-Api-Key``; it is
never printed.
"""
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    port = os.environ.get("PORT", "8000")
    key = os.environ.get("EDUASSESS_HEALTHCHECK_KEY", "")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/eduassess/api/health/"
    )
    if key:
        request.add_header("X-Api-Key", key)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return 0 if response.status == 200 else 1
    except urllib.error.HTTPError as exc:
        # 403 without a key = app answering, auth gate working.
        return 0 if exc.code == 403 and not key else 1
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
