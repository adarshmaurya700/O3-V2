import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from deployment_access import REVIEW_TOKEN_HEADER, SESSION_COOKIE, SESSION_SECONDS, DemoAccess, configure_demo_access


class DeploymentAccessTests(unittest.TestCase):
    origin = "https://demo.example.test"

    def setUp(self):
        app = FastAPI()

        @app.get("/healthz")
        def health():
            return {"status": "ok"}

        @app.get("/api/snapshot")
        def snapshot():
            return {"test": True}

        @app.post("/api/reset")
        def reset():
            return {"reset": True}

        app.add_middleware(
            DemoAccess, origin=self.origin, username="evaluator", password="test-password-not-for-hosting"
        )
        self.auth = ("evaluator", "test-password-not-for-hosting")
        self.client = TestClient(app, base_url=self.origin)

    def test_only_health_is_open_and_authorized_reads_are_private(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)
        for path in ("/", "/api/snapshot", "/api/events", "/docs"):
            self.assertEqual(self.client.get(path).status_code, 401)
        response = self.client.get("/api/snapshot", auth=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["cache-control"])

    def test_mutations_require_authentication_and_same_origin(self):
        self.assertEqual(self.client.post("/api/reset").status_code, 401)
        for headers in (
            {"Origin": "https://other.example.test"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(self.client.post("/api/reset", auth=self.auth, headers=headers).status_code, 403)
        response = self.client.post("/api/reset", auth=self.auth, headers={"Origin": self.origin})
        self.assertEqual(response.status_code, 200)

    def test_one_sign_in_authenticates_later_requests(self):
        response = self.client.get("/api/snapshot", auth=self.auth)
        self.assertEqual(response.status_code, 200)
        for attribute in ("Secure", "HttpOnly", "SameSite=lax", "Path=/"):
            self.assertIn(attribute, response.headers["set-cookie"])
        self.assertIn("Cookie", response.headers["vary"])

        self.assertEqual(self.client.get("/api/snapshot").status_code, 200)
        self.assertEqual(self.client.post("/api/reset", headers={"Origin": self.origin}).status_code, 200)
        denied = self.client.post("/api/reset", headers={"Origin": "https://other.example.test"})
        self.assertEqual(denied.status_code, 403)

    def test_expired_and_modified_sessions_require_sign_in(self):
        self.client.get("/api/snapshot", auth=self.auth).raise_for_status()
        token = self.client.cookies[SESSION_COOKIE]

        with patch("deployment_access.time", return_value=time() + SESSION_SECONDS + 1):
            self.assertEqual(self.client.get("/api/snapshot").status_code, 401)

        self.client.cookies.clear()
        modified = token[:-1] + ("a" if token[-1] != "a" else "b")
        response = self.client.get("/api/snapshot", headers={"Cookie": f"{SESSION_COOKIE}={modified}"})
        self.assertEqual(response.status_code, 401)

    def test_review_link_requires_token_and_same_origin_then_issues_session(self):
        fixture_token = "R" * 43
        app = FastAPI()
        app.add_middleware(
            DemoAccess, origin=self.origin, username="evaluator",
            password="test-password-not-for-hosting", review_token=fixture_token,
        )
        self.assertEqual(self.client.get("/review").status_code, 401)
        with TestClient(app, base_url=self.origin) as client:
            self.assertEqual(client.get("/docs").status_code, 401)
            page = client.get("/review")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["cache-control"], "no-store")
            self.assertNotIn(fixture_token, page.text)
            self.assertEqual(client.options("/review").status_code, 405)

            for headers in (
                {REVIEW_TOKEN_HEADER: fixture_token},
                {REVIEW_TOKEN_HEADER: fixture_token, "Origin": "https://other.example.test"},
                {REVIEW_TOKEN_HEADER: "wrong-token", "Origin": self.origin},
                {"Origin": self.origin},
            ):
                with self.subTest(headers=headers):
                    response = client.post("/review", headers=headers)
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn("set-cookie", response.headers)
                    self.assertNotIn("www-authenticate", response.headers)

            response = client.post(
                "/review", headers={REVIEW_TOKEN_HEADER: fixture_token, "Origin": self.origin}
            )
            self.assertEqual(response.status_code, 204)
            self.assertIn("HttpOnly", response.headers["set-cookie"])
            self.assertIn("Secure", response.headers["set-cookie"])
            self.assertEqual(client.get("/docs").status_code, 200)

    def test_hosted_mode_fails_closed_when_secrets_are_missing(self):
        with patch.dict("os.environ", {"O3V2_DEPLOYMENT": "1", "O3V2_PUBLIC_ORIGIN": self.origin}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "O3V2_DEMO_PASSWORD"):
                configure_demo_access(FastAPI(), Path("frontend/out/index.html"))

    def test_hosted_demo_accepts_an_eight_character_password(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            frontend = root / "index.html"
            frontend.touch()
            settings = {
                "O3V2_DEPLOYMENT": "1",
                "O3V2_PUBLIC_ORIGIN": self.origin,
                "O3V2_DB": str(root / "demo.sqlite"),
                "O3V2_DEMO_PASSWORD": "TestRun",
            }
            with patch.dict("os.environ", settings, clear=True):
                with self.assertRaisesRegex(RuntimeError, "at least 8 characters"):
                    configure_demo_access(FastAPI(), frontend)

            settings["O3V2_DEMO_PASSWORD"] = "TestRun8"
            app = FastAPI()
            with patch.dict("os.environ", settings, clear=True):
                configure_demo_access(app, frontend)
            with TestClient(app, base_url=self.origin) as client:
                self.assertEqual(client.get("/docs").status_code, 401)
                self.assertEqual(client.get("/docs", auth=("evaluator", "TestRun8")).status_code, 200)


if __name__ == "__main__":
    unittest.main()
