import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from analyst_identity import Actor, configured_actors
from deployment_access import REVIEW_TOKEN_HEADER, SESSION_COOKIE, configure_demo_access


class AnalystIdentityTests(unittest.TestCase):
    origin = "https://workflow.example.test"
    analyst_auth = ("campus-analyst", "fixture-analyst-password")
    lead_auth = ("campus-lead", "fixture-lead-password")

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        directory_path = Path(directory.name)
        self.frontend = directory_path / "index.html"
        self.frontend.touch()
        self.config = {
            "O3V2_ANALYST_WORKFLOW": "1",
            "O3V2_ANALYST_USER": self.analyst_auth[0],
            "O3V2_ANALYST_PASSWORD": self.analyst_auth[1],
            "O3V2_LEAD_USER": self.lead_auth[0],
            "O3V2_LEAD_PASSWORD": self.lead_auth[1],
            "O3V2_PUBLIC_ORIGIN": self.origin,
            "O3V2_DB": str(directory_path / "campus.sqlite"),
            "O3V2_SESSION_KEY": "fixture-only-signing-key-at-least-32-bytes",
            "O3V2_DEMO_USER": "old-evaluator",
            "O3V2_DEMO_PASSWORD": "old-fixture-password",
            "O3V2_REVIEW_TOKEN": "R" * 43,
        }

    def app(self):
        app = FastAPI()

        @app.get("/actor")
        @app.post("/actor")
        def actor(request: Request):
            return asdict(request.state.actor)

        @app.post("/api/foresight/plan")
        def preview(request: Request):
            return {"review_only": getattr(request.state, "review_only", False)}

        @app.get("/evidence")
        def evidence():
            return {"source": "simulation"}

        configure_demo_access(app, self.frontend)
        return app

    def test_roles_come_from_signed_sessions_and_survive_app_restart(self):
        with patch.dict("os.environ", self.config, clear=True):
            expected = [Actor(self.analyst_auth[0], "analyst"), Actor(self.lead_auth[0], "lead")]
            self.assertEqual(configured_actors(), tuple(expected))
            app = self.app()
            tokens = []
            for auth, actor in zip((self.analyst_auth, self.lead_auth), expected, strict=True):
                with TestClient(app, base_url=self.origin) as client:
                    self.assertEqual(client.get("/actor").status_code, 401)
                    response = client.get("/actor", auth=auth)
                    self.assertEqual(response.json(), asdict(actor))
                    self.assertIn("HttpOnly", response.headers["set-cookie"])
                    self.assertIn("Secure", response.headers["set-cookie"])
                    tokens.append(client.cookies[SESSION_COOKIE])

            with TestClient(self.app(), base_url=self.origin) as restarted:
                for token, actor in zip(tokens, expected, strict=True):
                    headers = {"Cookie": f"{SESSION_COOKIE}={token}", "X-O3-Role": "lead"}
                    self.assertEqual(restarted.get("/actor", headers=headers).json(), asdict(actor))
                    self.assertEqual(restarted.post("/actor", headers=headers).status_code, 403)
                    headers["Origin"] = self.origin
                    self.assertEqual(restarted.post("/actor", headers=headers).json(), asdict(actor))

    def test_shared_credentials_and_review_links_are_disabled(self):
        with patch.dict("os.environ", self.config, clear=True):
            with TestClient(self.app(), base_url=self.origin) as client:
                legacy = client.get("/actor", auth=("old-evaluator", "old-fixture-password"))
                self.assertEqual(legacy.status_code, 401)
                review = client.post("/review", headers={
                    REVIEW_TOKEN_HEADER: self.config["O3V2_REVIEW_TOKEN"], "Origin": self.origin,
                })
                self.assertEqual(review.status_code, 401)
                self.assertNotIn("set-cookie", review.headers)

    def test_analyst_mode_requires_both_independent_accounts_and_session_key(self):
        bad_settings = (
            ("O3V2_LEAD_USER", self.config["O3V2_ANALYST_USER"]),
            ("O3V2_LEAD_PASSWORD", self.config["O3V2_ANALYST_PASSWORD"]),
            ("O3V2_ANALYST_PASSWORD", ""),
            ("O3V2_SESSION_KEY", ""),
            ("O3V2_PUBLIC_ORIGIN", ""),
        )
        for key, value in bad_settings:
            with self.subTest(setting=key), patch.dict("os.environ", self.config | {key: value}, clear=True):
                with self.assertRaises(RuntimeError):
                    self.app()

    def test_judge_link_opens_evidence_and_previews_without_operator_permissions(self):
        token = "J" * 43
        with patch.dict("os.environ", self.config | {"O3V2_JUDGE_REVIEW_TOKEN": token}, clear=True):
            with TestClient(self.app(), base_url=self.origin) as client:
                self.assertEqual(client.get("/evidence").status_code, 401)
                review_page = client.get("/review")
                self.assertEqual(review_page.status_code, 200)
                self.assertNotIn("www-authenticate", review_page.headers)
                headers = {"Origin": self.origin, REVIEW_TOKEN_HEADER: self.config["O3V2_REVIEW_TOKEN"]}
                self.assertEqual(client.post("/review", headers=headers).status_code, 403)
                headers[REVIEW_TOKEN_HEADER] = token
                self.assertEqual(client.post("/review", headers={**headers, "Origin": "https://other.test"}).status_code, 403)
                self.assertEqual(client.post("/review", headers=headers).status_code, 204)
                self.assertEqual(client.get("/evidence").json(), {"source": "simulation"})
                self.assertEqual(client.post("/api/foresight/plan").status_code, 403)
                same_origin = {"Origin": self.origin}
                self.assertEqual(client.post("/api/foresight/plan", headers=same_origin).json(), {"review_only": True})
                for path in ("/actor", "/api/reset", "/api/foresight/apply", "/api/foresight/groups/1/rollback"):
                    with self.subTest(path=path):
                        self.assertEqual(client.post(path, headers=same_origin).status_code, 403)
                self.assertEqual(client.post("/actor", auth=self.lead_auth).json()["role"], "lead")


if __name__ == "__main__":
    unittest.main()
