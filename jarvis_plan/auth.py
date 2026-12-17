"""Official public-client OAuth for a single Local Jarvis account."""

import base64
import hashlib
import re
import secrets
import socket
import time
import uuid
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from . import storage
from .provider import AUTH, RESOURCE, ProbeError, RemoteError, get_json, post_form

ISSUER = f"https://{AUTH}"
TOKEN_PATH = "/api/accounts/oauth/token"
DYNAMIC_CLIENT = "dynamic_agent_client"
CALLBACK = "/auth/callback"
SCOPES = {"openid", "profile", "email", "offline_access", "resource.invoke", "chatgpt.tokens.use.direct"}
PLAN_SCOPES = {"resource.invoke", "chatgpt.tokens.use.direct"}
UNUSABLE_REFRESH = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}


@dataclass(frozen=True)
class Attempt:
    client_id: str
    host_id: str
    redirect: str
    state: str
    nonce: str
    verifier: str

    def browser_url(self):
        digest = hashlib.sha256(self.verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        params = {
            "client_id": self.client_id, "ext_agent_host_id": self.host_id,
            "redirect_uri": self.redirect, "response_type": "code", "resource": RESOURCE,
            "scope": " ".join(sorted(SCOPES)), "state": self.state, "nonce": self.nonce,
            "code_challenge_method": "S256", "code_challenge": challenge,
        }
        if self.client_id == DYNAMIC_CLIENT:
            params["agent_name_hint"] = "Local Jarvis"
        return f"{ISSUER}/api/accounts/authorize?{urlencode(params)}"

    def callback(self, query):
        fields = parse_qs(query, keep_blank_values=True, max_num_fields=24)
        states = fields.get("state", [])
        if len(states) != 1 or not secrets.compare_digest(states[0].encode(), self.state.encode()):
            raise ValueError("Invalid OAuth callback state.")
        if "error" in fields:
            raise ProbeError("ChatGPT sign-in was denied or failed in the browser.")
        codes = fields.get("code", [])
        clients = fields.get("client_id", [self.client_id])
        if len(codes) != 1 or not codes[0] or len(clients) != 1:
            raise ProbeError("ChatGPT returned an incomplete sign-in callback.")
        client = clients[0]
        if not re.fullmatch(r"oaiapp_[A-Za-z0-9_-]+", client):
            raise ProbeError("ChatGPT did not issue a recognized client ID.")
        if self.client_id != DYNAMIC_CLIENT and client != self.client_id:
            raise ProbeError("ChatGPT returned a different client ID.")
        return codes[0], client


class CallbackServer(HTTPServer):
    timeout = 0.5
    attempt = None
    result = None

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(1)
        return connection, address

    def handle_error(self, request, client_address):
        # The request target can contain an authorization code.
        pass


class CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def finish_page(self, status, message):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(message.encode())

    def do_GET(self):
        target = urlsplit(self.path)
        if target.path == "/done":
            self.finish_page(200, "Проверка входа продолжается в терминале. Эту вкладку можно закрыть.")
            return
        if target.path != CALLBACK or self.server.result is not None:
            self.finish_page(404, "Local Jarvis")
            return
        try:
            self.server.result = self.server.attempt.callback(target.query)
        except ValueError:
            self.finish_page(400, "Invalid Local Jarvis sign-in state.")
            return
        except ProbeError as error:
            self.server.result = error
        self.send_response(303)
        self.send_header("Location", "/done")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()


def browser_sign_in(host_id, client_id):
    with CallbackServer(("127.0.0.1", 0), CallbackHandler) as server:
        redirect = f"http://127.0.0.1:{server.server_port}{CALLBACK}"
        attempt = Attempt(client_id, host_id, redirect, secrets.token_urlsafe(32),
                          secrets.token_urlsafe(32), secrets.token_urlsafe(64))
        server.attempt = attempt
        print("Continue with ChatGPT in your system browser.", flush=True)
        if not webbrowser.open(attempt.browser_url()):
            raise ProbeError("Could not open the system browser.")
        deadline = time.monotonic() + 300
        while server.result is None and time.monotonic() < deadline:
            server.handle_request()
        if server.result is None:
            raise ProbeError("ChatGPT sign-in timed out.")
        try:
            server.handle_request()  # Allow the browser to load the clean landing page.
        except socket.timeout:
            pass
        if isinstance(server.result, ProbeError):
            raise server.result
        code, client = server.result
        return attempt, code, client


def verify_identity(raw, client, nonce):
    import jwt

    try:
        header = jwt.get_unverified_header(raw)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise jwt.InvalidTokenError()
        jwks = get_json(AUTH, "GET", "/.well-known/jwks.json")
        keys = jwt.PyJWKSet.from_dict(jwks).keys
        matching = [key for key in keys if key.key_id == header["kid"] and key.algorithm_name == "RS256"]
        if len(matching) != 1:
            raise jwt.InvalidTokenError()
        identity = jwt.decode(
            raw, matching[0].key, algorithms=["RS256"], issuer=ISSUER, audience=client,
            options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]}, leeway=5,
        )
        if identity["nonce"] != nonce or not identity["sub"].strip():
            raise jwt.InvalidTokenError()
        return identity["sub"]
    except (jwt.PyJWTError, TypeError, ValueError, AttributeError, KeyError):
        raise ProbeError("ChatGPT identity token could not be verified.") from None


def token_record(payload):
    scope = payload.get("scope")
    if not isinstance(scope, str) or not PLAN_SCOPES <= set(scope.split()):
        raise ProbeError("ChatGPT did not grant the required plan scopes.")
    fields = ("access_token", "refresh_token")
    if not all(isinstance(payload.get(key), str) and payload[key] for key in fields):
        raise ProbeError("OpenAI did not return renewable access credentials.")
    lifetime = payload.get("expires_in")
    if (str(payload.get("token_type")).lower() != "bearer"
            or type(lifetime) is not int or lifetime <= 0):
        raise ProbeError("OpenAI returned an invalid token type or expiry.")
    return {key: payload[key] for key in fields} | {
        "scope": scope, "expires_at": time.time() + lifetime,
    }


def sign_in(path):
    profile = storage.load(path)
    if "host_id" not in profile:
        profile["host_id"] = uuid.uuid4().urn
        storage.save(path, profile)
    attempt, code, client = browser_sign_in(profile["host_id"], profile.get("client_id", DYNAMIC_CLIENT))
    payload = post_form(TOKEN_PATH, {
        "grant_type": "authorization_code", "client_id": client, "code": code,
        "code_verifier": attempt.verifier, "redirect_uri": attempt.redirect, "resource": RESOURCE,
    })
    tokens = token_record(payload)
    subject = verify_identity(payload.get("id_token"), client, attempt.nonce)
    if "subject" in profile and profile["subject"] != subject:
        raise ProbeError("ChatGPT returned a different account.")
    storage.save(path, registration(profile) | {"subject": subject, "client_id": client} | tokens)


def registration(profile):
    return {key: profile[key] for key in ("host_id", "client_id", "subject") if key in profile}


def access_token(path):
    profile = storage.load(path)
    if not profile.get("access_token") or not PLAN_SCOPES <= set(profile.get("scope", "").split()):
        raise ProbeError("Continue with ChatGPT before requesting plan usage.")
    if profile["expires_at"] > time.time():
        return profile["access_token"]
    try:
        payload = post_form(TOKEN_PATH, {
            "grant_type": "refresh_token", "client_id": profile["client_id"],
            "refresh_token": profile["refresh_token"], "resource": RESOURCE,
        })
    except RemoteError as error:
        if error.code not in UNUSABLE_REFRESH:
            raise
        storage.save(path, registration(profile))
        raise ProbeError("ChatGPT authorization expired or was revoked. Sign in again.") from None
    try:
        refreshed = token_record(payload)
    except ProbeError:
        storage.save(path, registration(profile))
        raise
    storage.save(path, registration(profile) | refreshed)
    return refreshed["access_token"]


def logout(path):
    profile = storage.load(path)
    refresh = profile.get("refresh_token")
    if not refresh:
        return True
    revoked = False
    try:
        discovery = get_json(AUTH, "GET", "/.well-known/openid-configuration")
        endpoint = urlsplit(discovery.get("revocation_endpoint", ""))
        if (endpoint.scheme, endpoint.netloc) != ("https", AUTH) or not endpoint.path or endpoint.query:
            raise ProbeError("Unrecognized ChatGPT revocation endpoint.")
        post_form(endpoint.path, {
            "token": refresh, "token_type_hint": "refresh_token", "client_id": profile["client_id"],
        }, expect_json=False)
        revoked = True
    except ProbeError:
        pass
    finally:
        storage.save(path, registration(profile))
    return revoked
