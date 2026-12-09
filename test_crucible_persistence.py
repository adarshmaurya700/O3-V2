"""Exercise Crucible commands across actual local API process restarts."""

from contextlib import closing, contextmanager
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import time
import unittest

import httpx

from local_runtime import PROJECT_ROOT, runtime_root


SERVER_SCRIPT = """\
import os
from pathlib import Path
import site
import socket
import sys
import threading

site.addsitedir(sys.argv[3])
sys.path.insert(0, str(Path.cwd()))
from fastapi import FastAPI
import uvicorn
from console_api import lifespan, router
from deployment_access import configure_demo_access

directory = Path(__file__).parent
ready_file = Path(sys.argv[1])
if sys.argv[2] == "pause-after-progress":
    import arena

    run_suite = arena.run_suite

    def paused_suite(**settings):
        report_progress = settings["progress"]

        def report_and_pause(*args):
            report_progress(*args)
            threading.Event().wait()

        settings["progress"] = report_and_pause
        return run_suite(**settings)

    arena.run_suite = paused_suite

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    os.environ["O3V2_PUBLIC_ORIGIN"] = origin
    app = FastAPI(lifespan=lifespan)
    app.include_router(router)
    configure_demo_access(app, directory / "index.html")

    @app.get("/healthz")
    def ready():
        return {"pid": os.getpid()}

    ready_file.write_text(origin, encoding="utf-8")
    uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])
"""


class CruciblePersistenceTests(unittest.TestCase):
    jobs_url = "/api/arena/jobs"
    analyst = ("test-analyst", "test-analyst-password")
    settings = {"suite": "quick", "seed": 2231, "count": 1, "families": ["normal_traffic_change"]}

    def setUp(self):
        directory = TemporaryDirectory(prefix="crucible-restart-", dir=runtime_root())
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.launcher = self.directory / "serve_fixture.py"
        self.launcher.write_text(SERVER_SCRIPT, encoding="utf-8")
        (self.directory / "index.html").touch()
        self.settings_env = {
            name: value for name, value in os.environ.items()
            if not name.upper().startswith(("O3_", "O3V2_", "UVICORN_"))
        }
        self.settings_env.update({
            "O3V2_DB": str(self.directory / "campus.sqlite"),
            "O3V2_ARENA_REPORTS_DIR": str(self.directory / "reports"),
            "O3V2_ANALYST_WORKFLOW": "1",
            "O3V2_ANALYST_USER": self.analyst[0],
            "O3V2_ANALYST_PASSWORD": self.analyst[1],
            "O3V2_LEAD_USER": "test-lead",
            "O3V2_LEAD_PASSWORD": "test-lead-password",
            "O3V2_SESSION_KEY": "test-only-session-secret-for-crucible-restarts",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "TEMP": str(self.directory),
            "TMP": str(self.directory),
            "TMPDIR": str(self.directory),
        })
        self.server_count = 0

    @contextmanager
    def server(self, mode="evaluate"):
        self.server_count += 1
        ready = self.directory / f"origin-{self.server_count}.txt"
        log = self.directory / f"server-{self.server_count}.log"
        # Windows virtualenv's redirector can otherwise leave the real worker alive after kill().
        executable = sys._base_executable if os.name == "nt" else sys.executable
        with log.open("wb") as output, subprocess.Popen(
            [executable, str(self.launcher), str(ready), mode, sysconfig.get_path("purelib")],
            cwd=PROJECT_ROOT, env=self.settings_env, stdout=output, stderr=subprocess.STDOUT,
        ) as process:
            try:
                deadline = time.monotonic() + 60
                with httpx.Client(trust_env=False, timeout=2) as probe:
                    while process.poll() is None and time.monotonic() < deadline:
                        origin = ready.read_text(encoding="utf-8") if ready.exists() else ""
                        if origin:
                            try:
                                status = probe.get(origin + "/healthz")
                                if status.status_code == 200 and status.json()["pid"] == process.pid:
                                    break
                            except (httpx.RequestError, httpx.InvalidURL):
                                pass
                        time.sleep(0.1)
                    else:
                        self.fail("Local API did not start\n" + log.read_text(encoding="utf-8", errors="replace"))
                with httpx.Client(base_url=origin, auth=self.analyst, trust_env=False, timeout=15) as client:
                    client.headers["Origin"] = origin
                    yield client, process.pid
            finally:
                # End the process without a shutdown callback to test a genuine crash boundary.
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=15)

    def expect(self, response, status=200):
        self.assertEqual(response.status_code, status, response.text[:800])
        return response

    def await_job(self, client, job_id, predicate):
        deadline = time.monotonic() + 120
        while True:
            job = self.expect(client.get(f"{self.jobs_url}/{job_id}")).json()
            if predicate(job):
                return job
            if job["status"] not in ("queued", "running") or time.monotonic() >= deadline:
                self.fail(f"Unexpected job status {job['status']} at progress {job['progress']}: {job['error']}")
            time.sleep(0.15)

    def saved_scenarios(self, job_id):
        database = self.directory / "campus.sqlite"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT scenarios FROM arena_jobs WHERE id=?", (job_id,)).fetchone()
        return json.loads(row[0])

    def test_completed_job_exports_and_saved_scenario_survive_restart(self):
        with self.server() as (client, old_pid):
            started = self.expect(client.post(self.jobs_url, json=self.settings)).json()
            job_id = started["id"]
            path = f"{self.jobs_url}/{job_id}"
            completed = self.await_job(client, job_id, lambda job: job["status"] == "complete")
            self.assertEqual({key: completed[key] for key in self.settings}, self.settings)
            self.assertEqual((completed["progress"], completed["total"]), (1, 1))
            self.assertEqual(completed["result"]["completed_scenarios"], 1, completed["result"]["runner_failures"])
            case = completed["result"]["cases"][0]
            exports = {
                kind: self.expect(client.get(path + "/export", params={"format": kind})).content
                for kind in ("json", "csv")
            }

        self.settings_env["O3V2_ARENA_REPORTS_DIR"] = str(self.directory / "reports-after-restart")
        with self.server() as (client, new_pid):
            self.assertNotEqual(new_pid, old_pid)
            self.expect(client.get(path, auth=None), status=401)
            self.assertEqual(self.expect(client.get(path)).json(), completed)
            self.assertEqual(self.expect(client.get(self.jobs_url + "/latest")).json()["id"], job_id)
            self.assertEqual(self.expect(client.get(self.jobs_url)).json()[0]["id"], job_id)
            self.expect(client.post(path + "/retry"), status=409)
            for kind, media_type in (("json", "application/json"), ("csv", "text/csv")):
                with self.subTest(export=kind):
                    response = self.expect(client.get(path + "/export", params={"format": kind}))
                    self.assertEqual(response.content, exports[kind])
                    self.assertIn(media_type, response.headers["Content-Type"])
                    self.assertIn(f'filename="{job_id}.{kind}"', response.headers["Content-Disposition"])
                    if kind == "json":
                        self.assertEqual(response.json(), completed["result"])
                    else:
                        rows = list(csv.DictReader(io.StringIO(response.text)))
                        self.assertEqual(len(rows), len(case["strategies"]))
                        self.assertEqual({row["scenario_id"] for row in rows}, {case["scenario_id"]})

            replay = self.expect(client.post(path + "/replay", json={"scenario_id": case["scenario_id"]})).json()
            self.assertNotEqual(replay["id"], job_id)
            self.assertEqual(replay["replayed_from"], f"{job_id}:{case['scenario_id']}")
            replay = self.await_job(client, replay["id"], lambda job: job["status"] == "complete")
            observed = replay["result"]["cases"][0]
            for key in ("scenario_id", "scenario", "scenario_sha256"):
                self.assertEqual(observed[key], case[key])

    def test_active_job_is_interrupted_and_can_retry_as_new_attempt(self):
        settings = self.settings | {"count": 2}
        with self.server("pause-after-progress") as (client, old_pid):
            started = self.expect(client.post(self.jobs_url, json=settings)).json()
            job_id = started["id"]
            path = f"{self.jobs_url}/{job_id}"
            active = self.await_job(client, job_id, lambda job: job["status"] == "running" and job["progress"] == 1)
            self.assertEqual(active["total"], 2)
            self.assertEqual(active["current_family"], settings["families"][0])
            original_inputs = self.saved_scenarios(job_id)
            self.assertEqual(len(original_inputs), 2)
            queued = self.expect(client.post(self.jobs_url, json=self.settings)).json()
            self.assertEqual(queued["status"], "queued")

        with self.server() as (client, new_pid):
            self.assertNotEqual(new_pid, old_pid)
            self.expect(client.post(path + "/retry", auth=None), status=401)
            interrupted = self.expect(client.get(path)).json()
            self.assertEqual(interrupted["status"], "interrupted")
            preserved = (*settings, "id", "progress", "total", "current_family", "started_at")
            self.assertEqual({key: interrupted[key] for key in preserved}, {key: active[key] for key in preserved})
            recovered_queue = self.expect(client.get(f"{self.jobs_url}/{queued['id']}")).json()
            self.assertEqual((recovered_queue["status"], recovered_queue["progress"]), ("interrupted", 0))
            self.expect(client.get(path + "/export"), status=409)

            retried = self.expect(client.post(path + "/retry")).json()
            self.assertNotEqual(retried["id"], job_id)
            self.assertEqual(retried["retry_of"], job_id)
            self.assertEqual({key: retried[key] for key in settings}, settings)
            self.assertEqual(self.saved_scenarios(retried["id"]), original_inputs)
            finished = self.await_job(client, retried["id"], lambda job: job["status"] == "complete")
            self.assertEqual((finished["progress"], finished["total"]), (2, 2))
            self.assertEqual(finished["result"]["completed_scenarios"], 2)
            self.assertEqual([case["scenario"] for case in finished["result"]["cases"]], original_inputs)
            self.assertEqual(self.expect(client.get(path)).json(), interrupted)
