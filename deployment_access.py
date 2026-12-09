"""Access boundary for the hosted synthetic demonstration."""

import base64
import binascii
import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from analyst_identity import Actor, configured_accounts, workflow_enabled


SESSION_COOKIE = "o3v2_demo_session"
SESSION_SECONDS = 8 * 60 * 60
REVIEW_TOKEN_HEADER = "X-O3V2-Review-Token"
REVIEW_PREVIEW_PATH = "/api/foresight/plan"

REVIEW_SCRIPT = """
const token = location.hash.slice(1);
history.replaceState(null, "", "/review");
const status = document.querySelector("p");
async function openReview() {
    if (!token) {
        status.textContent = "Open the complete review link from the organizer.";
        return;
    }
    try {
        const response = await fetch("/review", {
            method: "POST",
            mode: "same-origin",
            headers: { "X-O3V2-Review-Token": token }
        });
        if (response.status === 204) {
            location.replace("/");
            return;
        }
        status.textContent = "This review link could not be accepted. Ask the organizer for the current link.";
    } catch {
        status.textContent = "Unable to connect. Reopen the review link to try again.";
    }
}
openReview();
"""
REVIEW_SCRIPT_HASH = base64.b64encode(sha256(REVIEW_SCRIPT.encode()).digest()).decode()
REVIEW_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>O₃ review</title></head><body><p role="status">Opening O₃…</p>'
    f"<script>{REVIEW_SCRIPT}</script></body></html>"
)


@dataclass(frozen=True)
class _Identity:
    actor: Actor | None
    credentials: bytes = field(repr=False)
    session_key: bytes = field(repr=False)
    review_only: bool = False


class DemoAccess:
    """Keep an authenticated browser session without wrapping or buffering SSE."""

    def __init__(
        self, app, *, origin, username="", password="", session_key=None, review_token="",
        analyst_accounts=None,
    ):
        self.app = app
        self.origin = origin
        self.review_token = review_token.encode("utf-8")
        signing_secret = session_key or secrets.token_bytes(32)
        if analyst_accounts:
            self.identities = tuple(
                self._identity(actor, actor.username, account_password, signing_secret)
                for actor, account_password in analyst_accounts.items()
            )
            self.review_identity = None
            if self.review_token:
                key = hmac.digest(signing_secret, b"o3-judge-review:" + self.review_token, "sha256")
                self.review_identity = _Identity(None, b"", key, review_only=True)
                self.identities += (self.review_identity,)
            self.realm = "O3 analyst workflow"
            self.sign_in_message = "Analyst workflow sign-in required"
        else:
            self.identities = (self._identity(None, username, password, signing_secret),)
            self.review_identity = self.identities[0]
            self.realm = "O3 evaluator demo"
            self.sign_in_message = "Evaluator sign-in required"

    @staticmethod
    def _identity(actor, username, password, signing_secret):
        credentials = f"{username}:{password}".encode("utf-8")
        context = f"o3-analyst-workflow:{actor.role}\0".encode("ascii") if actor else b""
        session_key = hmac.digest(signing_secret, context + credentials, "sha256")
        return _Identity(actor, credentials, session_key)

    @staticmethod
    def _session_signature(identity, payload):
        return hmac.digest(identity.session_key, payload.encode("utf-8"), "sha256").hex()

    def _session_identity(self, token):
        if not token:
            return None
        payload, _, signature = token.rpartition(".")
        expires, _, _ = payload.partition(".")
        if not (expires.isascii() and expires.isdecimal() and len(expires) <= 12 and int(expires) > time()):
            return None
        for identity in self.identities:
            if hmac.compare_digest(self._session_signature(identity, payload).encode(), signature.encode("utf-8")):
                return identity
        return None

    def _basic_identity(self, headers):
        scheme, _, encoded = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return None
        try:
            credentials = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return None
        return next(
            (identity for identity in self.identities if not identity.review_only
             and hmac.compare_digest(credentials, identity.credentials)), None
        )

    def _session_cookie(self, identity):
        payload = f"{int(time()) + SESSION_SECONDS}.{secrets.token_urlsafe(16)}"
        response = Response()
        response.set_cookie(
            SESSION_COOKIE,
            f"{payload}.{self._session_signature(identity, payload)}",
            max_age=SESSION_SECONDS,
            path="/",
            secure=self.origin.startswith("https://"),
            httponly=True,
            samesite="lax",
        )
        return response.headers["set-cookie"]

    def _review(self, method, headers):
        response_headers = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}
        if method == "GET":
            response_headers["Content-Security-Policy"] = (
                f"default-src 'none'; script-src 'sha256-{REVIEW_SCRIPT_HASH}'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
            )
            return HTMLResponse(REVIEW_PAGE, headers=response_headers)
        if method != "POST":
            return Response(status_code=405, headers={**response_headers, "Allow": "GET, POST"})

        token = headers.get(REVIEW_TOKEN_HEADER, "").encode("utf-8")
        if headers.get("origin") != self.origin or not hmac.compare_digest(token, self.review_token):
            return JSONResponse(
                {"detail": "Invalid review link"}, status_code=403, headers=response_headers
            )
        response_headers["Set-Cookie"] = self._session_cookie(self.review_identity)
        return Response(status_code=204, headers=response_headers)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope["method"]
        if scope["path"] == "/healthz" and method in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        if scope["path"] == "/review" and self.review_token:
            await self._review(method, headers)(scope, receive, send)
            return

        session_identity = self._session_identity(Request(scope).cookies.get(SESSION_COOKIE, ""))
        basic_identity = self._basic_identity(headers)
        identity = basic_identity or session_identity
        if identity is None:
            response = JSONResponse(
                {"detail": self.sign_in_message},
                status_code=401,
                headers={
                    "WWW-Authenticate": f'Basic realm="{self.realm}", charset="UTF-8"',
                    "Cache-Control": "no-store",
                },
            )
            await response(scope, receive, send)
            return

        if method not in ("GET", "HEAD", "OPTIONS"):
            if identity.review_only and (method, scope["path"]) != ("POST", REVIEW_PREVIEW_PATH):
                response = JSONResponse(
                    {"detail": "Judge access permits inspection and Horizon previews"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
            origin = headers.get("origin")
            fetch_site = headers.get("sec-fetch-site")
            needs_origin = origin is not None or identity.review_only or (
                identity.actor is not None and basic_identity is None
            )
            if (needs_origin and origin != self.origin) or fetch_site in ("cross-site", "same-site"):
                response = JSONResponse(
                    {"detail": "Demo commands require the application origin"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return

        if identity.actor is not None:
            scope.setdefault("state", {})["actor"] = identity.actor
        if identity.review_only:
            scope.setdefault("state", {})["review_only"] = True

        async def private_response(message):
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["Cache-Control"] = "private, no-store, no-transform"
                vary = response_headers.get("vary")
                response_headers["Vary"] = f"{vary}, Authorization, Cookie" if vary else "Authorization, Cookie"
                if session_identity is not identity and 200 <= message["status"] < 400:
                    response_headers.append("Set-Cookie", self._session_cookie(identity))
            await send(message)

        await self.app(scope, receive, private_response)


def configure_demo_access(app, frontend_path):
    origin = os.getenv("O3V2_PUBLIC_ORIGIN")
    analyst_mode = workflow_enabled()
    if not analyst_mode and os.getenv("O3V2_DEPLOYMENT") != "1" and not origin:
        return

    url = urlsplit(origin or "")
    loopback = url.hostname in ("127.0.0.1", "::1", "localhost")
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or (url.scheme != "https" and not (url.scheme == "http" and loopback))
    ):
        raise RuntimeError("Configure a valid HTTPS application origin for the hosted demo")

    session_key = os.getenv("O3V2_SESSION_KEY", "").encode("utf-8")
    if (analyst_mode or session_key) and len(session_key) < 32:
        raise RuntimeError("Configure O3V2_SESSION_KEY with at least 32 random bytes")
    if analyst_mode:
        token_key = "O3V2_JUDGE_REVIEW_TOKEN"
        options = {"analyst_accounts": configured_accounts()}
    else:
        username = os.getenv("O3V2_DEMO_USER", "evaluator")
        password = os.getenv("O3V2_DEMO_PASSWORD", "")
        if not username or ":" in username or len(password) < 8:
            raise RuntimeError("Configure a valid O3V2_DEMO_USER and O3V2_DEMO_PASSWORD of at least 8 characters")
        token_key = "O3V2_REVIEW_TOKEN"
        options = {"username": username, "password": password}
    review_token = os.getenv(token_key, "")
    if review_token and not re.fullmatch(r"[A-Za-z0-9_-]{43}", review_token):
        raise RuntimeError(f"Configure {token_key} as a 32-byte URL-safe token without padding")

    path_value = os.getenv("O3V2_DB")
    db_path = Path(path_value) if path_value else None
    if db_path is None or not db_path.is_absolute() or not db_path.parent.is_dir():
        raise RuntimeError("Configure O3V2_DB on an existing storage directory before starting the demo")
    if not frontend_path.is_file():
        raise RuntimeError("Build the static O3 console before starting the hosted demo")

    app.add_middleware(
        DemoAccess, origin=f"{url.scheme}://{url.netloc}", session_key=session_key,
        review_token=review_token, **options,
    )
