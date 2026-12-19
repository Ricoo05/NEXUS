"""Per-install local API token: file handling, middleware rules, browser cookie flow, CSRF and worker-env isolation."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile
import unittest

from fastapi.testclient import TestClient

from nexus.api import create_app
from nexus.apiauth import COOKIE_NAME, ApiAuth
from nexus.isolation import build_worker_env


class TokenFileTests(unittest.TestCase):
    def test_created_once_private_and_reused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sub" / "api_token"
            first = ApiAuth.load_or_create(path)
            token = path.read_text().strip()
            self.assertGreaterEqual(len(token), 32)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            again = ApiAuth.load_or_create(path)
            self.assertEqual(path.read_text().strip(), token)
            self.assertTrue(again.verify_token(token) and first.verify_token(token))

    def test_rotation_replaces_token_and_invalidates_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "api_token"
            old = ApiAuth.load_or_create(path)
            session = old.new_session()
            old_token = path.read_text().strip()
            new = ApiAuth.load_or_create(path, rotate=True)
            self.assertNotEqual(path.read_text().strip(), old_token)
            self.assertFalse(new.verify_token(old_token))
            self.assertFalse(new.valid_session(session))

    def test_short_or_empty_tokens_are_never_accepted(self) -> None:
        with self.assertRaises(ValueError):
            ApiAuth("short")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "api_token"
            path.write_text("tiny\n")  # a corrupt file is replaced, never used
            auth = ApiAuth.load_or_create(path)
            self.assertFalse(auth.verify_token("tiny"))
            self.assertGreaterEqual(len(path.read_text().strip()), 32)

    def test_session_cookie_expires_and_rejects_tampering(self) -> None:
        now = [1_000_000.0]
        auth = ApiAuth("x" * 40, clock=lambda: now[0])
        value = auth.new_session(ttl=100)
        self.assertTrue(auth.valid_session(value))
        stamp, sig = value.split(".")
        self.assertFalse(auth.valid_session(f"{int(stamp) + 999}.{sig}"))
        self.assertFalse(auth.valid_session(f"{stamp}.{'0' * len(sig)}"))
        self.assertFalse(auth.valid_session("garbage") or auth.valid_session("") or auth.valid_session(None) or auth.valid_session("a.b.c"))
        now[0] += 101
        self.assertFalse(auth.valid_session(value))

    def test_nonce_is_single_use_and_expires(self) -> None:
        now = [0.0]
        auth = ApiAuth("y" * 40, mono=lambda: now[0])
        n = auth.new_nonce()
        self.assertTrue(auth.redeem_nonce(n))
        self.assertFalse(auth.redeem_nonce(n))
        late = auth.new_nonce()
        now[0] += 31
        self.assertFalse(auth.redeem_nonce(late))
        self.assertFalse(auth.redeem_nonce("nope") or auth.redeem_nonce(None))
        for _ in range(40):
            auth.new_nonce()
        self.assertLessEqual(len(auth._nonces), 8)


class MiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dist = Path(self.tmp.name) / "dist"
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text("<!doctype html><title>nexus</title>")
        (self.dist / "assets" / "app.js").write_text("console.log(1)")
        (Path(self.tmp.name) / "secret.txt").write_text("outside")
        self.app = create_app(Path(self.tmp.name) / "n.sqlite3", frontend_dist=self.dist)
        self.client = TestClient(self.app)
        self.token = (Path(self.tmp.name) / "api_token").read_text().strip()
        self.bearer = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_everything_but_the_public_set_requires_a_token(self) -> None:
        for method, path in [("GET", "/api/v1/status"), ("GET", "/api/threads"), ("POST", "/api/threads"), ("PUT", "/api/v1/settings"),
                             ("POST", "/api/v1/approvals/x/decide"), ("POST", "/api/exams/open/aa"), ("GET", "/exams/"),
                             ("GET", "/api/exams/catalog"), ("GET", "/openapi.json"), ("GET", "/docs"), ("GET", "/does-not-exist"),
                             ("GET", "/api/v1/events/stream"), ("POST", "/api/lifecycle/heartbeat"), ("POST", "/api/auth/nonce"),
                             ("POST", "/api/v1/quarantine/clear")]:
            r = self.client.request(method, path, json={} if method != "GET" else None)
            self.assertEqual(r.status_code, 401, (method, path))
            self.assertEqual(r.json()["error"], "auth_required")
            self.assertEqual(r.headers["www-authenticate"], "Bearer")

    def test_public_endpoints(self) -> None:
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/status").json(), {"auth_required": True, "authenticated": False})
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)

    def test_static_rule_does_not_expose_anything_else(self) -> None:
        for path in ("/assets/missing.js", "/assets/", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "/assets/..%5c..%5csecret.txt"):
            self.assertIn(self.client.get(path).status_code, {401, 404}, path)
            self.assertNotIn("outside", self.client.get(path).text, path)
        self.assertEqual(self.client.post("/assets/app.js", json={}).status_code, 401)  # static is GET/HEAD only

    def test_bearer_token(self) -> None:
        self.assertEqual(self.client.get("/api/v1/settings", headers=self.bearer).status_code, 200)
        for bad in ("Bearer wrong", "Bearer ", "Bearer", "Basic " + self.token, self.token, f"bearer{self.token}"):
            self.assertEqual(self.client.get("/api/v1/settings", headers={"Authorization": bad}).status_code, 401, bad)
        self.assertEqual(self.client.get("/api/v1/settings", headers={"Authorization": f"bearer {self.token}"}).status_code, 200)

    def test_wrong_bearer_does_not_fall_back_to_a_valid_cookie(self) -> None:
        self.client.post("/api/auth/login", json={"token": self.token})
        self.assertEqual(self.client.get("/api/v1/settings").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/settings", headers={"Authorization": "Bearer wrong"}).status_code, 401)

    def test_login_sets_a_strict_httponly_cookie(self) -> None:
        bad = self.client.post("/api/auth/login", json={"token": "nope" * 12})
        self.assertEqual(bad.status_code, 401)
        self.assertNotIn("set-cookie", bad.headers)
        for body in (None, {}, {"token": 5}, {"token": ""}, []):
            self.assertEqual(self.client.post("/api/auth/login", json=body).status_code, 401)
        ok = self.client.post("/api/auth/login", json={"token": self.token})
        self.assertEqual(ok.status_code, 200)
        cookie = ok.headers["set-cookie"]
        for part in (COOKIE_NAME + "=", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        self.assertNotIn(self.token, cookie)
        self.assertEqual(self.client.get("/api/auth/status").json()["authenticated"], True)
        self.assertEqual(self.client.get("/exams/").status_code, 404)  # authenticated; no local exam library in this test
        out = self.client.post("/api/auth/logout")
        self.assertEqual(out.status_code, 200)
        self.assertIn("Max-Age=0", out.headers["set-cookie"])

    def test_launcher_nonce_exchange_flow(self) -> None:
        minted = self.client.post("/api/auth/nonce", headers=self.bearer).json()
        self.assertEqual(minted["expires_in"], 30)
        fresh = TestClient(self.app)
        r = fresh.get(f"/auth/exchange?nonce={minted['nonce']}", follow_redirects=False)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/"))
        self.assertIn(COOKIE_NAME + "=", r.headers["set-cookie"])
        self.assertEqual(fresh.get("/api/v1/settings").status_code, 200)
        again = TestClient(self.app).get(f"/auth/exchange?nonce={minted['nonce']}", follow_redirects=False)
        self.assertEqual(again.status_code, 401)  # single use
        self.assertEqual(TestClient(self.app).get("/auth/exchange", follow_redirects=False).status_code, 401)
        self.assertEqual(TestClient(self.app).get("/auth/exchange?nonce=forged", follow_redirects=False).status_code, 401)

    def test_cookie_authenticated_cross_site_writes_are_refused(self) -> None:
        self.client.post("/api/auth/login", json={"token": self.token})
        evil = self.client.post("/api/threads", json={"project_id": "p", "title": "t"}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((evil.status_code, evil.json()["error"]), (403, "cross_site_request"))
        same = self.client.post("/api/threads", json={"project_id": "p", "title": "t"}, headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(same.status_code, 201)
        # Bearer clients are not browsers: no Sec-Fetch headers are expected.
        self.assertEqual(TestClient(self.app).post("/api/threads", json={"project_id": "p", "title": "t"}, headers=self.bearer).status_code, 201)

    def test_cors_preflight_works_without_credentials_and_allows_authorization(self) -> None:
        r = self.client.options("/api/v1/status", headers={"Origin": "http://tauri.localhost", "Access-Control-Request-Method": "GET",
                                                           "Access-Control-Request-Headers": "authorization"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("authorization", r.headers["access-control-allow-headers"].lower())
        denied = self.client.get("/api/v1/status", headers={"Origin": "http://tauri.localhost"})
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.headers["access-control-allow-origin"], "http://tauri.localhost")  # the page can read the 401

    def test_host_and_size_guards_still_run_before_auth(self) -> None:
        self.assertEqual(self.client.get("/health", headers={"Host": "evil.example"}).status_code, 400)
        big = self.client.post("/api/threads", content=b"x" * (2 << 20), headers=self.bearer)
        self.assertEqual(big.status_code, 413)

    def test_token_is_never_returned_or_logged_by_the_api(self) -> None:
        for path in ("/health", "/api/auth/status", "/api/v1/status", "/api/v1/settings", "/api/v1/isolation/status", "/api/v1/audit"):
            r = self.client.get(path, headers=self.bearer)
            self.assertNotIn(self.token, r.text, path)


class OptOutAndEnvTests(unittest.TestCase):
    def test_embedded_opt_out_is_explicit_and_reports_itself(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            client = TestClient(create_app(Path(d) / "n.sqlite3", require_auth=False))
            self.assertEqual(client.get("/api/v1/settings").status_code, 200)
            self.assertEqual(client.get("/api/auth/status").json(), {"auth_required": False, "authenticated": True})
            self.assertFalse((Path(d) / "api_token").exists())

    def test_default_is_secure(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(TestClient(create_app(Path(d) / "n.sqlite3")).get("/api/v1/settings").status_code, 401)

    def test_coordinator_token_never_reaches_a_worker(self) -> None:
        env = {"PATH": "/bin", "NEXUS_API_TOKEN": "secret" * 8, "nexus_api_token_file": "/x", "OPENAI_API_KEY": "k"}
        for flags in ({}, {"allow_paid_api_env": True}, {"worker_home": Path(tempfile.gettempdir()) / "nx-home-test"}):
            out = build_worker_env(env, **flags)
            self.assertFalse({k.upper() for k in out} & {"NEXUS_API_TOKEN", "NEXUS_API_TOKEN_FILE"}, flags)


if __name__ == "__main__":
    unittest.main()
