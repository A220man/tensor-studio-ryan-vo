"""Tests for the OIDC PKCE and authorization-callback validation helpers."""

from __future__ import annotations

import base64
import hashlib

import pytest
from fastapi import HTTPException

from app.api.auth import (
    SESSION_COOKIE,
    STATE_COOKIE,
    VERIFIER_COOKIE,
    generate_pkce_challenge,
    generate_pkce_pair,
    generate_pkce_verifier,
    parse_callback_params,
    validate_callback_params,
    verify_pkce,
)


class TestPkceGeneration:
    def test_verifier_length_and_alphabet(self):
        verifier = generate_pkce_verifier()
        assert 43 <= len(verifier) <= 128
        assert set(verifier) <= set(
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
        )

    def test_verifiers_are_unique(self):
        assert len({generate_pkce_verifier() for _ in range(50)}) == 50

    def test_challenge_is_s256_of_verifier(self):
        verifier = "test-verifier-abcdefghijklmnopqrstuvwxyz0123456789"
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        assert generate_pkce_challenge(verifier) == expected

    def test_challenge_has_no_padding(self):
        assert "=" not in generate_pkce_challenge(generate_pkce_verifier())

    def test_pair_round_trips(self):
        pair = generate_pkce_pair()
        assert pair.method == "S256"
        assert verify_pkce(pair.verifier, pair.challenge)


class TestVerifyPkce:
    def test_rejects_wrong_verifier(self):
        pair = generate_pkce_pair()
        assert not verify_pkce(generate_pkce_verifier(), pair.challenge)

    def test_rejects_plain_method(self):
        pair = generate_pkce_pair()
        assert not verify_pkce(pair.verifier, pair.verifier, method="plain")

    def test_rejects_case_variant_of_method(self):
        pair = generate_pkce_pair()
        assert verify_pkce(pair.verifier, pair.challenge, method="s256")
        assert not verify_pkce(pair.verifier, pair.challenge, method="S512")


class TestValidateCallbackParams:
    def test_accepts_matching_state_and_verifier(self):
        validate_callback_params(
            state="abc", expected_state="abc", code_verifier="v" * 43
        )

    def test_rejects_provider_error(self):
        with pytest.raises(HTTPException) as exc:
            validate_callback_params(
                state="abc",
                expected_state="abc",
                code_verifier="v" * 43,
                error="access_denied",
            )
        assert exc.value.status_code == 400
        assert "access_denied" in exc.value.detail

    def test_rejects_state_mismatch(self):
        with pytest.raises(HTTPException) as exc:
            validate_callback_params(
                state="attacker", expected_state="abc", code_verifier="v" * 43
            )
        assert exc.value.status_code == 400
        assert "state" in exc.value.detail.lower()

    def test_rejects_missing_state(self):
        with pytest.raises(HTTPException):
            validate_callback_params(
                state=None, expected_state="abc", code_verifier="v" * 43
            )

    def test_rejects_missing_expected_state(self):
        with pytest.raises(HTTPException) as exc:
            validate_callback_params(
                state="abc", expected_state=None, code_verifier="v" * 43
            )
        assert exc.value.status_code == 500

    def test_rejects_missing_verifier(self):
        with pytest.raises(HTTPException) as exc:
            validate_callback_params(state="abc", expected_state="abc", code_verifier=None)
        assert exc.value.status_code == 400
        assert "verifier" in exc.value.detail.lower()

    def test_error_takes_precedence_over_missing_state(self):
        with pytest.raises(HTTPException) as exc:
            validate_callback_params(
                state=None, expected_state=None, code_verifier=None, error="server_error"
            )
        assert "server_error" in exc.value.detail


class TestParseCallbackParams:
    def test_parses_single_values(self):
        parsed = parse_callback_params("code=abc&state=xyz")
        assert parsed == {"code": "abc", "state": "xyz"}

    def test_keeps_first_of_duplicates(self):
        assert parse_callback_params("state=a&state=b") == {"state": "a"}

    def test_preserves_blank_values(self):
        assert parse_callback_params("error=&error_description=nope") == {
            "error": "",
            "error_description": "nope",
        }


class TestAuthorizationUrl:
    def test_login_requires_provider_config(self, client, monkeypatch):
        monkeypatch.setattr("app.api.auth.settings.keycloak_url", "")
        monkeypatch.setattr("app.api.auth.settings.keycloak_realm", "")
        monkeypatch.setattr("app.api.auth.settings.keycloak_client_id", "")
        resp = client.get("/api/v1/auth/login", follow_redirects=False)
        assert resp.status_code == 500

    def test_login_redirects_with_pkce_and_sets_cookies(self, client, monkeypatch):
        monkeypatch.setattr("app.api.auth.settings.keycloak_url", "https://kc.example/")
        monkeypatch.setattr("app.api.auth.settings.keycloak_realm", "tensor")
        monkeypatch.setattr("app.api.auth.settings.keycloak_client_id", "studio")

        resp = client.get("/api/v1/auth/login", follow_redirects=False)
        assert resp.status_code == 302
        location = resp.headers["location"]
        assert location.startswith(
            "https://kc.example/realms/tensor/protocol/openid-connect/auth?"
        )

        from urllib.parse import parse_qs, urlparse

        params = parse_qs(urlparse(location).query)
        assert params["response_type"] == ["code"]
        assert params["client_id"] == ["studio"]
        assert params["code_challenge_method"] == ["S256"]

        cookies = resp.headers.get_list("set-cookie")
        jar = {}
        for header in cookies:
            name, _, rest = header.partition("=")
            jar[name] = rest.split(";", 1)[0]
        assert jar["ts_oidc_state"]
        assert jar["ts_oidc_verifier"]

        verifier = jar["ts_oidc_verifier"]
        assert generate_pkce_challenge(verifier) == params["code_challenge"][0]
        assert verify_pkce(verifier, params["code_challenge"][0])
        assert jar["ts_oidc_state"] == params["state"][0]
        for header in cookies:
            assert "HttpOnly" in header
            assert "SameSite=lax" in header


def _login(client, monkeypatch):
    """Run /auth/login and return (response, state, verifier, challenge)."""
    monkeypatch.setattr("app.api.auth.settings.keycloak_url", "https://kc.example/")
    monkeypatch.setattr("app.api.auth.settings.keycloak_realm", "tensor")
    monkeypatch.setattr("app.api.auth.settings.keycloak_client_id", "studio")
    monkeypatch.setattr("app.api.auth.settings.keycloak_client_secret", "s3cret")
    resp = client.get("/api/v1/auth/login", follow_redirects=False)
    assert resp.status_code == 302
    jar = {}
    for header in resp.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        jar[name] = rest.split(";", 1)[0]
    from urllib.parse import parse_qs, urlparse

    params = parse_qs(urlparse(resp.headers["location"]).query)
    return resp, jar[STATE_COOKIE], jar[VERIFIER_COOKIE], params["code_challenge"][0]


class TestAuthCallback:
    def test_successful_exchange_sets_session_cookie(self, client, monkeypatch, httpx_mock):
        _, state, verifier, challenge = _login(client, monkeypatch)
        httpx_mock.add_response(
            url="https://kc.example/realms/tensor/protocol/openid-connect/token",
            json={"access_token": "at", "token_type": "Bearer", "expires_in": 300},
        )
        resp = client.get(
            "/api/v1/auth/callback",
            params={"code": "the-code", "state": state},
            cookies={STATE_COOKIE: state, VERIFIER_COOKIE: verifier},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        set_cookies = resp.headers.get_list("set-cookie")
        session = [h for h in set_cookies if h.startswith(SESSION_COOKIE + "=")]
        assert session and "HttpOnly" in session[0] and "SameSite=lax" in session[0]
        assert "at" in session[0]
        # flow cookies are cleared (empty value + expiry in the past)
        cleared = {}
        for header in set_cookies:
            name, _, rest = header.partition("=")
            cleared[name] = rest.split(";", 1)[0].strip('"')
        assert cleared[STATE_COOKIE] == ""
        assert cleared[VERIFIER_COOKIE] == ""
        assert any("Max-Age=0" in h for h in set_cookies)

        sent = httpx_mock.get_requests()[0]
        body = sent.read().decode()
        assert "code=the-code" in body
        assert "code_verifier=" + verifier in body
        assert "grant_type=authorization_code" in body

    def test_state_mismatch_rejected_before_token_call(self, client, monkeypatch, httpx_mock):
        _, state, verifier, _ = _login(client, monkeypatch)
        resp = client.get(
            "/api/v1/auth/callback",
            params={"code": "the-code", "state": "forged"},
            cookies={STATE_COOKIE: state, VERIFIER_COOKIE: verifier},
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert httpx_mock.get_requests() == []

    def test_missing_verifier_cookie_rejected(self, client, monkeypatch, httpx_mock):
        _, state, _, _ = _login(client, monkeypatch)
        resp = client.get(
            "/api/v1/auth/callback",
            params={"code": "the-code", "state": state},
            cookies={STATE_COOKIE: state},
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert httpx_mock.get_requests() == []

    def test_provider_error_maps_to_401(self, client, monkeypatch, httpx_mock):
        _, state, verifier, _ = _login(client, monkeypatch)
        httpx_mock.add_response(
            url="https://kc.example/realms/tensor/protocol/openid-connect/token",
            status_code=400,
            json={"error": "invalid_grant"},
        )
        resp = client.get(
            "/api/v1/auth/callback",
            params={"code": "bad", "state": state},
            cookies={STATE_COOKIE: state, VERIFIER_COOKIE: verifier},
            follow_redirects=False,
        )
        assert resp.status_code == 401
        assert "invalid_grant" not in resp.text

    def test_callback_error_param_rejected(self, client, monkeypatch, httpx_mock):
        _, state, verifier, _ = _login(client, monkeypatch)
        resp = client.get(
            "/api/v1/auth/callback",
            params={"error": "access_denied"},
            cookies={STATE_COOKIE: state, VERIFIER_COOKIE: verifier},
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert httpx_mock.get_requests() == []


class TestAuthLogout:
    def test_logout_clears_session_cookie(self, client):
        resp = client.post("/api/v1/auth/logout")
        assert resp.status_code == 204
        assert resp.content == b""
        cleared = [
            h for h in resp.headers.get_list("set-cookie")
            if h.startswith(SESSION_COOKIE + "=")
        ]
        assert len(cleared) == 1
        header = cleared[0]
        assert 'Max-Age=0' in header
        assert "HttpOnly" in header
        assert "SameSite=lax" in header
        assert header.split("=", 1)[1].split(";", 1)[0] == '""'

    def test_logout_is_idempotent(self, client):
        first = client.post("/api/v1/auth/logout")
        second = client.post("/api/v1/auth/logout")
        assert first.status_code == second.status_code == 204
        assert client.cookies.get(SESSION_COOKIE) is None
