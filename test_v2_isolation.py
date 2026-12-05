"""Exercise the V2 boundary with disposable paths and in-memory HTTP requests."""

import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

import console_api
import local_runtime
from deployment_access import REVIEW_TOKEN_HEADER, SESSION_COOKIE, configure_demo_access


class V2IsolationTests(unittest.TestCase):
    def setUp(self):
        parent = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = parent / "test-checkout"
        self.project.mkdir()
        self.other = parent / "dummy-sibling"
        self.other.mkdir()
        self.enterContext(patch.object(local_runtime, "PROJECT_ROOT", self.project))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.runtime = local_runtime.runtime_root()

    def test_legacy_settings_cannot_select_the_store_or_auth_mode(self):
        sibling_db = self.other / "campus.sqlite"
        os.environ.update(
            O3_DB=str(sibling_db),
            O3_ARENA_REPORTS_DIR=str(self.other),
            O3_DEPLOYMENT="1",
            O3_PUBLIC_ORIGIN="https://fixture.invalid",
            O3_ANALYST_WORKFLOW="1",
            RENDER="true",
            RENDER_EXTERNAL_URL="https://fixture.invalid",
        )
        store = console_api.store.__wrapped__()  # Use the real factory with a fresh environment.
        self.assertEqual(store.path, self.runtime / "campus.sqlite")
        self.assertFalse(store.analyst)
        self.assertFalse(sibling_db.exists())
        reports = local_runtime.runtime_path("O3V2_ARENA_REPORTS_DIR", "arena/reports")
        self.assertEqual(reports, self.runtime / "arena" / "reports")
        app = FastAPI()
        configure_demo_access(app, self.project / "unused.html")
        self.assertFalse(app.user_middleware)

    def test_relative_database_in_runtime_initializes_an_independent_run(self):
        os.environ["O3V2_DB"] = "demo/session.sqlite"
        store = console_api.store.__wrapped__()
        self.assertEqual(store.path, self.runtime / "demo" / "session.sqlite")
        self.assertTrue(store.path.is_file())
        with store.transaction(write=False) as db:
            self.assertEqual(store.current(db)["seed"], 2027)

    def test_database_and_report_directory_must_stay_below_runtime(self):
        for location in (str(self.other), "../outside", "."):
            with self.subTest(location=location):
                os.environ["O3V2_DB"] = os.environ["O3V2_ARENA_REPORTS_DIR"] = location
                with self.assertRaises(ValueError):
                    console_api.store.__wrapped__()
                with self.assertRaises(ValueError):
                    local_runtime.runtime_path("O3V2_ARENA_REPORTS_DIR", "arena/reports")

    def test_directory_alias_to_a_sibling_is_rejected(self):
        alias = self.runtime / "alias"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.other), str(alias))
        else:
            alias.symlink_to(self.other, target_is_directory=True)
        os.environ["O3V2_DB"] = "alias/session.sqlite"
        os.environ["O3V2_ARENA_REPORTS_DIR"] = "alias/reports"
        with self.assertRaises(ValueError):
            console_api.store.__wrapped__()
        with self.assertRaises(ValueError):
            local_runtime.runtime_path("O3V2_ARENA_REPORTS_DIR", "arena/reports")
        self.assertEqual(list(self.other.iterdir()), [])

    def test_database_and_sqlite_sidecars_reject_preexisting_hardlinks(self):
        sibling = self.other / "fixture"
        sibling.write_bytes(b"fixture")
        for suffix in ("", "-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                alias = self.runtime / ("campus.sqlite" + suffix)
                os.link(sibling, alias)
                try:
                    with self.assertRaises(ValueError):
                        local_runtime.database_path("campus.sqlite")
                finally:
                    alias.unlink()
        self.assertEqual(sibling.read_bytes(), b"fixture")

    def test_review_tokens_headers_and_session_cookies_have_v2_scope(self):
        frontend = self.project / "index.html"
        frontend.touch()
        origin = "http://127.0.0.1:8027"
        token = secrets.token_urlsafe(32)
        other_token = secrets.token_urlsafe(32)
        os.environ.update(
            O3V2_PUBLIC_ORIGIN=origin,
            O3V2_DB=str(self.runtime / "campus.sqlite"),
            O3V2_DEMO_PASSWORD=secrets.token_urlsafe(16),
            O3V2_REVIEW_TOKEN=token,
            O3_REVIEW_TOKEN=other_token,
        )
        app = FastAPI()
        configure_demo_access(app, frontend)
        with TestClient(app, base_url=origin) as client:
            for headers in ({"X-O3-Review-Token": token}, {REVIEW_TOKEN_HEADER: other_token}):
                refused = client.post("/review", headers={"Origin": origin, **headers})
                self.assertEqual(refused.status_code, 403)
            self.assertEqual(client.get("/docs").status_code, 401)
            accepted = client.post("/review", headers={"Origin": origin, REVIEW_TOKEN_HEADER: token})
            self.assertEqual(accepted.status_code, 204)
            self.assertEqual(client.get("/docs").status_code, 200)
            cookie = client.cookies.get(SESSION_COOKIE)
            client.cookies.clear()
            self.assertEqual(client.get("/docs", headers={"Cookie": f"o3_demo_session={cookie}"}).status_code, 401)
