"""
Auth flow concept test for FPL account-bound endpoints.

This is a skeleton harness to validate "method B" (automated login/token flow)
before integrating into the main app.

Notes:
- Keep secrets out of source control.
- This script is intentionally standalone and does not modify app behavior.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

DISCOVERY_URL = "https://account.premierleague.com/as/.well-known/openid-configuration"
DEFAULT_REDIRECT_URI = "http://localhost:8765/callback"
DEFAULT_SCOPE = "openid profile email offline_access"
TOKEN_CACHE_PATH = Path("design/.auth_tokens.json")
FLOW_CACHE_PATH = Path("design/.auth_flow.json")


@dataclass
class AuthConfig:
    """Runtime config for OIDC token flow tests."""

    client_id: str
    redirect_uri: str = DEFAULT_REDIRECT_URI
    scope: str = DEFAULT_SCOPE


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def generate_pkce_pair() -> tuple[str, str]:
    """
    Create PKCE verifier/challenge pair.

    Returns:
        tuple[str, str]: (code_verifier, code_challenge)
    """
    code_verifier = _b64url(secrets.token_bytes(64))
    challenge = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    code_challenge = _b64url(challenge)
    return code_verifier, code_challenge


def fetch_discovery(discovery_url: str = DISCOVERY_URL) -> dict[str, Any]:
    """
    Fetch OIDC discovery metadata.

    Args:
        discovery_url: Discovery endpoint URL.

    Returns:
        dict[str, Any]: Discovery JSON.
    """
    response = requests.get(discovery_url, timeout=20)
    response.raise_for_status()
    return response.json()


def build_authorize_url(
    config: AuthConfig,
    authorization_endpoint: str,
    code_challenge: str,
    state: str,
    nonce: str,
) -> str:
    """
    Build authorization URL for user sign-in.

    Args:
        config: Auth flow configuration.
        authorization_endpoint: Discovery-provided auth endpoint.
        code_challenge: PKCE challenge.
        state: CSRF protection state.
        nonce: OIDC nonce.

    Returns:
        str: URL to open in a browser.
    """
    params = {
        "client_id": config.client_id,
        "redirect_uri": config.redirect_uri,
        "response_type": "code",
        "scope": config.scope,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
        "nonce": nonce,
    }
    return f"{authorization_endpoint}?{urllib.parse.urlencode(params)}"


def parse_code_from_redirect(redirect_value: str) -> tuple[str, str | None]:
    """
    Parse auth code and state from callback URL or raw query string.

    Args:
        redirect_value: Full callback URL or query string.

    Returns:
        tuple[str, str | None]: (authorization_code, state)
    """
    value = redirect_value.strip()
    parsed = urllib.parse.urlparse(value)
    query = parsed.query if parsed.query else value.lstrip("?")
    params = urllib.parse.parse_qs(query)
    code = (params.get("code") or [None])[0]
    state = (params.get("state") or [None])[0]
    if not code:
        raise ValueError("No 'code' found in callback value.")
    return code, state


def exchange_code_for_tokens(
    token_endpoint: str,
    config: AuthConfig,
    code: str,
    code_verifier: str,
) -> dict[str, Any]:
    """
    Exchange authorization code for access/refresh tokens.

    Args:
        token_endpoint: Discovery-provided token endpoint.
        config: Auth flow configuration.
        code: Authorization code from callback.
        code_verifier: PKCE verifier paired to original challenge.

    Returns:
        dict[str, Any]: Token response.
    """
    data = {
        "grant_type": "authorization_code",
        "client_id": config.client_id,
        "redirect_uri": config.redirect_uri,
        "code": code,
        "code_verifier": code_verifier,
    }
    response = requests.post(token_endpoint, data=data, timeout=30)
    response.raise_for_status()
    return response.json()


def refresh_access_token(
    token_endpoint: str,
    client_id: str,
    refresh_token: str,
) -> dict[str, Any]:
    """
    Refresh access token using refresh_token grant.

    Args:
        token_endpoint: Discovery-provided token endpoint.
        client_id: OIDC client ID.
        refresh_token: Existing refresh token.

    Returns:
        dict[str, Any]: Token response.
    """
    data = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
    }
    response = requests.post(token_endpoint, data=data, timeout=30)
    response.raise_for_status()
    return response.json()


def call_fpl_me(access_token: str) -> dict[str, Any]:
    """
    Probe account endpoint with bearer token.

    Args:
        access_token: Access token.

    Returns:
        dict[str, Any]: /api/me response JSON.
    """
    headers = {"x-api-authorization": f"Bearer {access_token}"}
    response = requests.get(
        "https://fantasy.premierleague.com/api/me/", headers=headers, timeout=20
    )
    response.raise_for_status()
    return response.json()


def call_fpl_my_team(access_token: str, entry_id: int) -> dict[str, Any]:
    """
    Probe live editable-team endpoint with bearer token.

    Args:
        access_token: Access token.
        entry_id: FPL entry/team id for the authenticated account.

    Returns:
        dict[str, Any]: /api/my-team/{entry_id}/ response JSON.
    """
    headers = {"x-api-authorization": f"Bearer {access_token}"}
    response = requests.get(
        f"https://fantasy.premierleague.com/api/my-team/{entry_id}/",
        headers=headers,
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


def save_token_cache(payload: dict[str, Any], path: Path = TOKEN_CACHE_PATH) -> None:
    """
    Save token payload to local cache file.

    Args:
        payload: Token response payload.
        path: Output path for token cache.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def save_flow_context(payload: dict[str, Any], path: Path = FLOW_CACHE_PATH) -> None:
    """Persist one auth flow context so callback can be handled in a later run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_flow_context(path: Path = FLOW_CACHE_PATH) -> dict[str, Any] | None:
    """Load previously persisted auth flow context if present."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    """CLI entry point for auth concept checks."""
    parser = argparse.ArgumentParser(
        description="FPL auth concept test (OIDC code + PKCE skeleton)."
    )
    parser.add_argument("--client-id", default=os.getenv("FPL_OIDC_CLIENT_ID"))
    parser.add_argument("--redirect-uri", default=DEFAULT_REDIRECT_URI)
    parser.add_argument("--scope", default=DEFAULT_SCOPE)
    parser.add_argument(
        "--callback",
        help="Callback URL or querystring containing ?code=...&state=...",
    )
    parser.add_argument("--entry-id", type=int, help="FPL entry ID for /my-team probe")
    parser.add_argument(
        "--refresh-token", help="Optional refresh token for refresh test"
    )
    parser.add_argument(
        "--skip-api-probe",
        action="store_true",
        help="Skip /api/me and /api/my-team calls after token acquisition.",
    )
    args = parser.parse_args()

    if not args.client_id:
        print("Missing --client-id (or set FPL_OIDC_CLIENT_ID).")
        return 1

    config = AuthConfig(
        client_id=args.client_id,
        redirect_uri=args.redirect_uri,
        scope=args.scope,
    )

    discovery = fetch_discovery()
    auth_endpoint = discovery["authorization_endpoint"]
    token_endpoint = discovery["token_endpoint"]

    flow_context = load_flow_context()
    if flow_context:
        code_verifier = str(flow_context["code_verifier"])
        state = str(flow_context["state"])
        nonce = str(flow_context["nonce"])
        code_challenge = str(flow_context["code_challenge"])
    else:
        code_verifier, code_challenge = generate_pkce_pair()
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)

    auth_url = build_authorize_url(
        config=config,
        authorization_endpoint=auth_endpoint,
        code_challenge=code_challenge,
        state=state,
        nonce=nonce,
    )
    save_flow_context(
        {
            "code_verifier": code_verifier,
            "code_challenge": code_challenge,
            "state": state,
            "nonce": nonce,
            "client_id": config.client_id,
            "redirect_uri": config.redirect_uri,
            "scope": config.scope,
        }
    )

    print("\n=== Step 1: Open URL and sign in ===")
    print(auth_url)
    print("\nAfter login, capture the callback URL and rerun with --callback '...'.")

    token_data: dict[str, Any] | None = None
    if args.callback:
        code, returned_state = parse_code_from_redirect(args.callback)
        if returned_state and returned_state != state:
            print("Warning: callback state does not match persisted flow state.")
            print("Continue only if you intentionally changed flow context.")

        print("\n=== Step 2: Exchange code for token ===")
        token_data = exchange_code_for_tokens(
            token_endpoint=token_endpoint,
            config=config,
            code=code,
            code_verifier=code_verifier,
        )
        print("Token exchange successful.")
        save_token_cache(token_data)
        print(f"Token cache written to: {TOKEN_CACHE_PATH}")

    if args.refresh_token:
        print("\n=== Step 3: Refresh token ===")
        refreshed = refresh_access_token(
            token_endpoint=token_endpoint,
            client_id=config.client_id,
            refresh_token=args.refresh_token,
        )
        print("Refresh successful.")
        save_token_cache(refreshed)
        print(f"Refreshed token cache written to: {TOKEN_CACHE_PATH}")
        token_data = refreshed

    if not args.skip_api_probe and token_data and token_data.get("access_token"):
        access_token = token_data["access_token"]
        print("\n=== Step 4: Probe protected API ===")
        me_data = call_fpl_me(access_token)
        print("GET /api/me -> ok")
        print(json.dumps(me_data, indent=2)[:1200])

        entry_id = args.entry_id
        if not entry_id:
            player_obj = me_data.get("player") or {}
            entry_id = player_obj.get("entry")

        if entry_id:
            my_team_data = call_fpl_my_team(access_token, int(entry_id))
            picks_count = len(my_team_data.get("picks", []))
            print(f"GET /api/my-team/{entry_id} -> ok, picks={picks_count}")
        else:
            print("No entry id available; pass --entry-id to probe /api/my-team.")

    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
