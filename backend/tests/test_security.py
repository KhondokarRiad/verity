"""Security controls: headers, CSRF, rate limits, request size limits, tokens, passwords, uploads, config."""

from __future__ import annotations

import time

import jwt
import pytest
from conftest import ADMIN, drain, login, upload

API = "/api/v1"


def test_security_headers(client, viewer_h):
    r = client.get(f"{API}/documents", headers=viewer_h)
    h = r.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["referrer-policy"] == "no-referrer"
    assert h["cache-control"] == "no-store"
    assert h["x-request-id"]


def test_cookie_session_requires_same_origin_for_writes(client, corpus):
    r = client.post(f"{API}/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200 and client.cookies.get("verity_session")
    try:
        assert client.get(f"{API}/auth/me").status_code == 200  # reads work with the cookie alone
        evil = client.post(f"{API}/jobs/reprocess-failed", json={}, headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403 and evil.json()["error"]["code"] == "ORIGIN_REJECTED"
        no_origin = client.post(f"{API}/jobs/reprocess-failed", json={})
        assert no_origin.status_code == 403
        same = client.post(f"{API}/jobs/reprocess-failed", json={}, headers={"Origin": "http://testserver"})
        assert same.status_code == 202
    finally:
        client.cookies.clear()


def test_tokens_are_verified(client):
    from app.core.config import get_settings

    s = get_settings()
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Bearer not-a-token"}).status_code == 401
    expired = jwt.encode({"sub": "x", "role": "admin", "iat": int(time.time()) - 7200, "exp": int(time.time()) - 3600,
                          "iss": "verity"}, s.jwt_secret, algorithm="HS256")
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    forged = jwt.encode({"sub": "x", "role": "admin", "exp": int(time.time()) + 3600, "iss": "verity"},
                        "attacker-secret-attacker-secret-1234", algorithm="HS256")
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    none_alg = jwt.encode({"sub": "x", "role": "admin", "exp": int(time.time()) + 3600}, None, algorithm="none")
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {none_alg}"}).status_code == 401


def test_password_hashing():
    from app.core.security import hash_password, verify_password

    h = hash_password("correct horse battery staple")
    assert h.startswith("$argon2id$")
    assert verify_password("correct horse battery staple", h)
    assert not verify_password("Correct horse battery staple", h)


def test_login_rate_limit(settings):
    from fastapi.testclient import TestClient

    from app.api import middleware
    from app.main import create_app

    old = settings.login_rate_limit_per_minute
    settings.login_rate_limit_per_minute = 3
    middleware.limiter._hits.clear()  # the limiter is process-wide; start from an empty window
    try:
        with TestClient(create_app()) as c:
            codes = [c.post(f"{API}/auth/login", json={"email": "x@verity.local", "password": "wrong-password"}).status_code
                     for _ in range(4)]
            assert codes[:3] == [401, 401, 401] and codes[3] == 429
            r = c.post(f"{API}/auth/login", json={"email": "x@verity.local", "password": "wrong-password"})
            assert r.json()["error"]["code"] == "RATE_LIMITED" and int(r.headers["retry-after"]) > 0
    finally:
        settings.login_rate_limit_per_minute = old
        middleware.limiter._hits.clear()


def test_upload_size_limit(client, reviewer_h, settings, corpus):
    old = settings.max_upload_mb
    settings.max_upload_mb = 1
    try:
        big = corpus["classic.pdf"].read() + b"%" + b"0" * (2 * 1024 * 1024)
        body = upload(client, reviewer_h, ("big.pdf", big), expect=422)
        assert body["error"]["details"]["rejected"][0]["code"] == "FILE_TOO_LARGE"
    finally:
        settings.max_upload_mb = old


def test_json_body_size_limit(client, reviewer_h):
    r = client.post(f"{API}/reconciliations", headers={**reviewer_h, "Content-Type": "application/json"},
                    content=b"[" + b"1," * 1_500_000 + b"1]")
    assert r.status_code == 413


def test_upload_filename_is_sanitised(client, reviewer_h, corpus):
    body = upload(client, reviewer_h, ("../../etc/<script>india.pdf", corpus["india.pdf"].read()))
    name = body["documents"][0]["filename"]
    assert "/" not in name and "\\" not in name and "<" not in name and name.endswith(".pdf")


def test_too_many_files(client, reviewer_h, settings, corpus):
    old = settings.max_files_per_upload
    settings.max_files_per_upload = 2
    try:
        data = corpus["fake.pdf"].read()
        r = client.post(f"{API}/documents", headers=reviewer_h,
                        files=[("files", (f"f{i}.pdf", data, "application/pdf")) for i in range(3)])
        assert r.status_code == 422
    finally:
        settings.max_files_per_upload = old


def test_production_config_is_validated():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment="production", admin_password="A-real-admin-password-2024")
    with pytest.raises(ValueError, match="ADMIN_PASSWORD"):
        Settings(environment="production", jwt_secret="x" * 48)
    ok = Settings(environment="production", jwt_secret="x" * 48, admin_password="A-real-admin-password-2024")
    assert ok.environment == "production"


def test_original_file_download_is_sandboxed(client, viewer_h):
    doc = client.get(f"{API}/documents", params={"page_size": 1}, headers=viewer_h).json()["items"][0]
    r = client.get(f"{API}/documents/{doc['id']}/file", headers=viewer_h)
    assert "sandbox" in r.headers["content-security-policy"] and "attachment" in r.headers["content-disposition"]


def test_viewer_cannot_modify_records(client, viewer_h, reviewer_h):
    drain()  # the sanitised-filename upload above produced a record
    rec = client.get(f"{API}/invoices", params={"page_size": 1}, headers=reviewer_h).json()["items"][0]
    r = client.patch(f"{API}/invoices/{rec['id']}", headers=viewer_h, json={"version": rec["version"], "fields": {"tax": "1"}})
    assert r.status_code == 403
    assert login  # helper is importable for ad-hoc sessions


def test_forwarded_for_uses_the_trusted_hop_not_the_client_supplied_entry():
    from app.api.middleware import _client_ip

    scope = {"headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")], "client": ("10.0.0.2", 5000)}
    assert _client_ip(scope, trust_proxy=False) == "10.0.0.2"  # proxy headers ignored unless trusted
    assert _client_ip(scope, trust_proxy=True, hops=1) == "203.0.113.9"  # appended by our proxy
    assert _client_ip(scope, trust_proxy=True, hops=2) == "6.6.6.6"
    assert _client_ip(scope, trust_proxy=True, hops=5) == "6.6.6.6"
