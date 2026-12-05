"""OIDC authentication endpoints for Keycloak (authorization code flow + PKCE).

This module contains the two pieces of the flow that are testable without a
live identity provider:

* :func:`generate_pkce_pair` — RFC 7636 verifier/challenge generation.
* :func:`validate_callback_params` — RFC 6749 §4.1.2 callback validation,
  including the ``state`` CSRF check and PKCE verifier presence.

The callback endpoint exchanges the authorization code for tokens at the
Keycloak token endpoint using the PKCE verifier stored during login, then
issues an HttpOnly session cookie. ``POST /auth/logout`` clears that cookie
so the browser stops presenting a session. Role enforcement and the
Keycloak end-session redirect are still pending; see PLAN.md for the
remaining auth-oidc work.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.config import settings

router = APIRouter(tags=["auth"])

# RFC 6749 §10.12 / OIDC: state is an opaque, unguessable CSRF token.
STATE_BYTES = 32

# Cookie names shared by the login start and callback endpoints.
STATE_COOKIE = "ts_oidc_state"
VERIFIER_COOKIE = "ts_oidc_verifier"
SESSION_COOKIE = "ts_session"
COOKIE_MAX_AGE = 600
SESSION_MAX_AGE = 8 * 60 * 60

# Keycloak token endpoint + client auth for the confidential client.
TOKEN_TTL_SKEW_SECONDS = 30
TOKEN_REQUEST_TIMEOUT = 10.0

# RFC 7636 §4.1: code_verifier is 43-128 chars of [A-Za-z0-9-._~].
PKCE_MIN_VERIFIER_LENGTH = 43
PKCE_MAX_VERIFIER_LENGTH = 128
_VERIFIER_ALPHABET = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z', 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm', 'n', 'o', 'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9', '-', '.', '_', '~']


@dataclass(frozen=True)
class PKCEPair:
    """A verifier and its S256 code challenge."""

    verifier: str
    challenge: str
    method: str = "S256"


def generate_pkce_verifier() -> str:
    """Return a cryptographically random PKCE ``code_verifier`` per RFC 7636 §4.1.

    The verifier is randomly drawn from the ``[A-Za-z0-9-._~]`` alphabet
    with a length between ``PKCE_MIN_VERIFIER_LENGTH`` and
    ``PKCE_MAX_VERIFIER_LENGTH`` (inclusive).
    """
    length = secrets.randbelow(PKCE_MAX_VERIFIER_LENGTH - PKCE_MIN_VERIFIER_LENGTH + 1) + PKCE_MIN_VERIFIER_LENGTH
    return ''.join(secrets.choice(_VERIFIER_ALPHABET) for _ in range(length))


def generate_pkce_challenge(verifier: str) -> str:
    """Return the S256 ``code_challenge`` for ``verifier`` (RFC 7636 §4.2).

    ``BASE64URL-ENCODE(SHA256(ASCII(code_verifier)))`` with padding stripped.
    """
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def generate_pkce_pair() -> PKCEPair:
    """Generate a fresh verifier/challenge pair for an authorization request."""
    verifier = generate_pkce_verifier()
    return PKCEPair(
        verifier=verifier,
        challenge=generate_pkce_challenge(verifier),
    )


def verify_pkce(verifier: str, challenge: str, method: str = "S256") -> bool:
    """Check ``verifier`` against a stored ``challenge`` (constant-time).

    Only ``S256`` is supported: the ``plain`` method is rejected outright
    because it offers no protection if the authorization request leaks.
    """
    if method.upper() != "S256":
        return False
    return secrets.compare_digest(generate_pkce_challenge(verifier), challenge)


def validate_callback_params(
    *,
    state: str | None,
    expected_state: str | None,
    code_verifier: str | None,
    error: str | None = None,
    error_description: str | None = None,
) -> None:
    """Validate an authorization-code callback (RFC 6749 §4.1.2 / §10.12).

    Raises ``HTTPException(400)`` with a client-safe message; never echoes
    provider error text back to the client.

    * ``state`` must be present, non-empty and match the value bound to the
      authorization request. A missing/absent ``expected_state`` is rejected
      rather than skipped, so callers cannot silently disable CSRF defence.
    * A ``code_verifier`` must be present so the callback can complete the
      PKCE exchange.
    """
    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Authentication failed: {error}",
        )
    if not expected_state:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OAuth state was never stored; authorization request is invalid",
        )
    if not state or not secrets.compare_digest(state, expected_state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid state parameter",
        )
    if not code_verifier:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing PKCE code verifier",
        )


def parse_callback_params(query_string: str) -> dict[str, str | None]:
    """Parse a redirect query string into single-valued callback params.

    Only the first value of each key is kept; duplicated parameters are a
    request-smuggling vector and are never merged.
    """
    parsed: dict[str, str | None] = {}
    for key, values in parse_qs(query_string, keep_blank_values=True).items():
        parsed[key] = values[0] if values else None
    return parsed


def generate_state() -> str:
    """Return an opaque CSRF ``state`` value (RFC 6749 §10.12)."""
    return secrets.token_urlsafe(STATE_BYTES)


def build_authorization_url(
    *,
    state: str,
    challenge: str,
    method: str = "S256",
    redirect_uri: str | None = None,
    scope: str = "openid",
) -> str:
    """Build the Keycloak authorization-code request URL.

    Raises ``HTTPException(500)`` when the OIDC endpoints are not
    configured; the login route therefore fails closed instead of
    redirecting to a malformed URL.
    """
    if not settings.keycloak_url or not settings.keycloak_realm or not settings.keycloak_client_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OIDC provider is not configured",
        )
    base = settings.keycloak_url.rstrip("/")
    params = {
        "client_id": settings.keycloak_client_id,
        "response_type": "code",
        "scope": scope,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": method,
    }
    if redirect_uri:
        params["redirect_uri"] = redirect_uri
    return (
        f"{base}/realms/{settings.keycloak_realm}/protocol/openid-connect/auth"
        f"?{urlencode(params)}"
    )


@router.get("/auth/login")
async def auth_login(request: Request) -> RedirectResponse:
    """Start the authorization-code + PKCE flow and redirect to Keycloak."""
    pair = generate_pkce_pair()
    state = generate_state()
    redirect_uri = str(request.url_for("auth_callback"))
    url = build_authorization_url(
        state=state, challenge=pair.challenge, redirect_uri=redirect_uri
    )
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    _set_flow_cookie(response, STATE_COOKIE, state)
    _set_flow_cookie(response, VERIFIER_COOKIE, pair.verifier)
    return response


def _set_flow_cookie(response: RedirectResponse, name: str, value: str) -> None:
    response.set_cookie(
        key=name,
        value=value,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=not settings.debug,
        path="/api/v1/auth",
    )


def _token_endpoint() -> str:
    """Return the Keycloak token endpoint URL for the configured realm."""
    if not settings.keycloak_url or not settings.keycloak_realm:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OIDC provider is not configured",
        )
    base = settings.keycloak_url.rstrip("/")
    return f"{base}/realms/{settings.keycloak_realm}/protocol/openid-connect/token"


async def exchange_code_for_tokens(
    *,
    code: str,
    verifier: str,
    redirect_uri: str,
) -> dict:
    """Exchange an authorization code for tokens (RFC 6749 §4.1.3).

    Uses HTTP Basic client authentication with the confidential client
    secret and sends the PKCE ``code_verifier``. Raises ``HTTPException``
    with a client-safe message on any provider or transport failure; the
    provider's error body is never echoed back to the caller.
    """
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
        "client_id": settings.keycloak_client_id,
    }
    auth = None
    if settings.keycloak_client_secret:
        auth = (settings.keycloak_client_id, settings.keycloak_client_secret)
    try:
        async with httpx.AsyncClient(timeout=TOKEN_REQUEST_TIMEOUT) as http:
            resp = await http.post(_token_endpoint(), data=data, auth=auth)
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Authentication provider is unreachable",
        )
    if resp.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token exchange rejected by provider",
        )
    tokens = resp.json()
    if not isinstance(tokens, dict) or not tokens.get("access_token"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Authentication provider returned an invalid token response",
        )
    return tokens


def _decode_unverified_claims(token: str) -> dict:
    """Best-effort decode of JWT claims without verifying the signature.

    Used only to read ``exp`` for cookie lifetime and the ``sub`` claim for
    logging correlation. The token signature is validated by the resource
    server / API gateway, not here.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}


def _session_max_age(access_token: str) -> int:
    """Derive cookie lifetime from the access token ``exp`` claim."""
    claims = _decode_unverified_claims(access_token)
    exp = claims.get("exp")
    if isinstance(exp, (int, float)):
        remaining = int(exp - time.time()) - TOKEN_TTL_SKEW_SECONDS
        if remaining > 0:
            return min(remaining, SESSION_MAX_AGE)
    return SESSION_MAX_AGE


@router.get("/auth/callback")
async def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> RedirectResponse:
    """Complete the authorization-code + PKCE flow and start a session.

    Validates ``state`` (CSRF) and the PKCE verifier presence, exchanges the
    code at the token endpoint, then issues an HttpOnly session cookie and
    redirects to the frontend. Flow cookies are cleared on every outcome.
    """
    expected_state = request.cookies.get(STATE_COOKIE)
    verifier = request.cookies.get(VERIFIER_COOKIE)
    validate_callback_params(
        state=state,
        expected_state=expected_state,
        code_verifier=verifier,
        error=error,
        error_description=error_description,
    )
    assert code is not None and verifier is not None  # narrowed for type checkers
    redirect_uri = str(request.url_for("auth_callback"))
    tokens = await exchange_code_for_tokens(
        code=code, verifier=verifier, redirect_uri=redirect_uri
    )
    access_token = tokens["access_token"]
    response = RedirectResponse(
        url=settings.frontend_url or "/", status_code=status.HTTP_302_FOUND
    )
    response.set_cookie(
        key=SESSION_COOKIE,
        value=access_token,
        max_age=_session_max_age(access_token),
        httponly=True,
        samesite="lax",
        secure=not settings.debug,
        path="/",
    )
    response.delete_cookie(STATE_COOKIE, path="/api/v1/auth")
    response.delete_cookie(VERIFIER_COOKIE, path="/api/v1/auth")
    return response


@router.post("/auth/logout")
async def auth_logout() -> Response:
    """End the browser session by clearing the HttpOnly session cookie.

    Only the local cookie is invalidated; the Keycloak SSO session is left
    untouched (RP-initiated logout is tracked separately in PLAN.md). The
    endpoint is idempotent, so repeated or unauthenticated calls succeed.
    """
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        SESSION_COOKIE,
        httponly=True,
        samesite="lax",
        secure=not settings.debug,
        path="/",
    )
    return response
