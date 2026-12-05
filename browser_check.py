"""Exercise the built console against an isolated loopback server and temporary database."""

import argparse
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from local_runtime import runtime_root

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--protected", action="store_true", help="Exercise the hosting sign-in and same-origin gate")
    mode.add_argument("--analyst", action="store_true", help="Exercise the isolated Analyst and Lead workflow")
    args = parser.parse_args()
    if not (ROOT / "frontend/out/index.html").is_file():
        raise SystemExit("Build the console in frontend with npm run build first.")
    for name in list(os.environ):
        if name.upper().startswith(("O3_", "O3V2_")) and name.upper() != "O3V2_CHROME":
            del os.environ[name]
    for name in list(os.environ):
        if name.upper() in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}:
            del os.environ[name]
    os.environ["NO_PROXY"] = "127.0.0.1,localhost,::1"
    with tempfile.TemporaryDirectory(prefix="o3v2-browser-", dir=runtime_root()) as directory:
        os.environ["O3V2_DB"] = str(Path(directory) / "campus.sqlite")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            os.environ["O3V2_ARENA_REPORTS_DIR"] = str(Path(directory) / "arena")
            browser_env = os.environ.copy()
            if args.protected:
                password = secrets.token_urlsafe(32)
                os.environ["O3V2_PUBLIC_ORIGIN"] = f"http://127.0.0.1:{port}"
                os.environ["O3V2_DEMO_USER"] = "evaluator"
                os.environ["O3V2_DEMO_PASSWORD"] = password
                browser_env.update(O3V2_BROWSER_USER="evaluator", O3V2_BROWSER_PASSWORD=password)
            if args.analyst:
                settings = {
                    "O3V2_ANALYST_WORKFLOW": "1",
                    "O3V2_PUBLIC_ORIGIN": f"http://127.0.0.1:{port}",
                    "O3V2_ANALYST_USER": "test-analyst",
                    "O3V2_ANALYST_PASSWORD": secrets.token_urlsafe(32),
                    "O3V2_LEAD_USER": "test-lead",
                    "O3V2_LEAD_PASSWORD": secrets.token_urlsafe(32),
                    "O3V2_SESSION_KEY": secrets.token_urlsafe(32),
                }
                os.environ.update(settings)
                browser_env.update(settings)
            server = uvicorn.Server(
                uvicorn.Config("api:app", log_level="warning", timeout_graceful_shutdown=10)
            )
            worker = threading.Thread(
                target=server.run, kwargs={"sockets": [listener]}, daemon=True
            )
            worker.start()
            try:
                deadline = time.monotonic() + 90
                while not server.started:
                    if not worker.is_alive() or time.monotonic() >= deadline:
                        raise RuntimeError(
                            "The isolated campus server could not start."
                        )
                    time.sleep(0.1)
                subprocess.run(
                    ["node", "tests/analyst.cjs" if args.analyst else "tests/console.cjs", str(port)],
                    cwd=ROOT / "frontend",
                    check=True,
                    timeout=480,
                    env=browser_env,
                )
            finally:
                server.should_exit = True
                worker.join(timeout=30)
                if worker.is_alive():
                    raise RuntimeError("The isolated campus server did not stop.")


if __name__ == "__main__":
    main()
