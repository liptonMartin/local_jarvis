import base64
import hashlib
import http.client
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from jarvis_plan import auth, provider, storage
from jarvis_plan.__main__ import main

FIXTURE_TOKEN = "fixture-access-token"
FIXTURE_REFRESH = "fixture-refresh-token"
FIXTURE_CLIENT = "oaiapp_fixture"
FIXTURE_SLUG = "fixture-model"
LIMIT_CODE = "subscription_sharing_usage_limit_exceeded"


def sse(kind, **payload):
    return b"data: " + json.dumps({"type": kind, **payload}).encode() + b"\r\n\r\n"


class Stream(io.BytesIO):
    def __init__(self, payload):
        super().__init__(payload)
        self.headers = Message()
        self.headers["Content-Type"] = "text/event-stream"


def fake_stream(payload):
    @contextmanager
    def open_stream(*args, **kwargs):
        with Stream(payload) as response:
            yield response

    return patch.object(provider, "request", side_effect=open_stream)


def token_payload():
    return {
        "access_token": FIXTURE_TOKEN, "refresh_token": FIXTURE_REFRESH,
        "scope": " ".join(auth.SCOPES), "token_type": "Bearer", "expires_in": 3600,
    }


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.attempt = auth.Attempt(auth.DYNAMIC_CLIENT, "urn:uuid:fixture",
                                    "http://127.0.0.1:12345/auth/callback", "state", "nonce", "verifier")

    def test_registration_uses_documented_parameters_and_pkce(self):
        url = urlsplit(self.attempt.browser_url())
        query = parse_qs(url.query)
        digest = hashlib.sha256(b"verifier").digest()
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", provider.AUTH, "/api/accounts/authorize"))
        self.assertEqual(query["client_id"], [auth.DYNAMIC_CLIENT])
        self.assertEqual(query["agent_name_hint"], ["Local Jarvis"])
        self.assertEqual(query["resource"], [provider.RESOURCE])
        self.assertEqual(query["code_challenge"], [base64.urlsafe_b64encode(digest).decode().rstrip("=")])
        self.assertEqual(query["code_challenge_method"], ["S256"])

    def test_callback_checks_state_before_denial(self):
        with self.assertRaisesRegex(ValueError, "state"):
            self.attempt.callback("state=wrong&error=access_denied")
        with self.assertRaisesRegex(ValueError, "state"):
            self.attempt.callback("state=state&state=state&code=fixture")
        with self.assertRaisesRegex(provider.ProbeError, "denied"):
            self.attempt.callback("state=state&error=access_denied")
        with self.assertRaisesRegex(provider.ProbeError, "client ID"):
            self.attempt.callback("state=state&code=fixture")

    def test_existing_client_cannot_be_replaced(self):
        attempt = auth.Attempt(FIXTURE_CLIENT, "urn:uuid:fixture", self.attempt.redirect,
                               "state", "nonce", "verifier")
        self.assertEqual(attempt.callback("state=state&code=fixture"), ("fixture", FIXTURE_CLIENT))
        with self.assertRaisesRegex(provider.ProbeError, "different client"):
            attempt.callback("state=state&code=fixture&client_id=oaiapp_other")

    def test_loopback_success_uses_issued_client_and_scrubs_landing_url(self):
        errors = []
        callback_statuses = []

        def simulate_browser(url):
            params = parse_qs(urlsplit(url).query)
            callback = urlsplit(params["redirect_uri"][0])

            def visit():
                try:
                    connection = http.client.HTTPConnection(callback.hostname, callback.port, timeout=3)
                    query = urlencode({"state": params["state"][0], "code": "fixture-code",
                                       "client_id": FIXTURE_CLIENT})
                    try:
                        connection.request("GET", f"{callback.path}?{query}")
                        with connection.getresponse() as response:
                            callback_statuses.append((response.status, response.getheader("Location")))
                            response.read()
                        connection.request("GET", "/done")
                        with connection.getresponse() as response:
                            callback_statuses.append((response.status, response.getheader("Location")))
                            response.read()
                    finally:
                        connection.close()
                except Exception as error:
                    errors.append(error)

            thread = threading.Thread(target=visit)
            thread.start()
            threads.append(thread)
            return True

        threads = []
        with patch.object(auth.webbrowser, "open", side_effect=simulate_browser), redirect_stdout(io.StringIO()):
            attempt, code, client = auth.browser_sign_in("urn:uuid:fixture", auth.DYNAMIC_CLIENT)
        threads[0].join(4)
        self.assertEqual(errors, [])
        self.assertEqual(callback_statuses, [(303, "/done"), (200, None)])
        self.assertEqual((code, client), ("fixture-code", FIXTURE_CLIENT))
        self.assertTrue(attempt.redirect.endswith("/auth/callback"))

    def test_identity_requires_valid_signature_audience_and_nonce(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        jwk.update(kid="fixture-key", alg="RS256")
        now = int(time.time())
        claims = {"iss": auth.ISSUER, "sub": "fixture-subject", "aud": FIXTURE_CLIENT,
                  "iat": now, "exp": now + 60, "nonce": "nonce"}
        raw = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "fixture-key"})
        with patch.object(auth, "get_json", return_value={"keys": [jwk]}):
            self.assertEqual(auth.verify_identity(raw, FIXTURE_CLIENT, "nonce"), "fixture-subject")
            for client, nonce in [("oaiapp_other", "nonce"), (FIXTURE_CLIENT, "wrong")]:
                with self.subTest(client=client, nonce=nonce), self.assertRaises(provider.ProbeError):
                    auth.verify_identity(raw, client, nonce)
            wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            forged = jwt.encode(claims, wrong_key, algorithm="RS256", headers={"kid": "fixture-key"})
            expired = jwt.encode(claims | {"exp": now - 60}, key, algorithm="RS256",
                                 headers={"kid": "fixture-key"})
            for token in [forged, expired]:
                with self.assertRaises(provider.ProbeError):
                    auth.verify_identity(token, FIXTURE_CLIENT, "nonce")

    def test_denied_scopes_cannot_be_used(self):
        with self.assertRaisesRegex(provider.ProbeError, "scopes"):
            auth.token_record(token_payload() | {"scope": "openid profile email"})


class CredentialTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / "fixture.dpapi"
        self.profile = {"client_id": FIXTURE_CLIENT, "subject": "fixture-subject"}

    def test_encrypted_storage_and_exclusive_command_lock(self):
        payload = self.profile | auth.token_record(token_payload())
        with storage.profile_store(self.directory):
            storage.save(self.path, payload)
            self.assertNotIn(FIXTURE_TOKEN.encode(), self.path.read_bytes())
            self.assertEqual(storage.load(self.path), payload)
            with self.assertRaisesRegex(provider.ProbeError, "Another"):
                with storage.profile_store(self.directory):
                    self.fail("Concurrent lock acquisition succeeded")
        with storage.profile_store(self.directory):
            self.assertEqual(storage.load(self.path), payload)

    def test_expired_access_refreshes_once_and_saves_rotated_credentials(self):
        storage.save(self.path, self.profile | auth.token_record(token_payload()) | {"expires_at": 0})
        refreshed = token_payload() | {"access_token": "fresh-token", "refresh_token": "rotated-token"}
        with patch.object(auth, "post_form", return_value=refreshed) as exchange:
            self.assertEqual(auth.access_token(self.path), "fresh-token")
            self.assertEqual(auth.access_token(self.path), "fresh-token")
        exchange.assert_called_once_with(auth.TOKEN_PATH, {
            "grant_type": "refresh_token", "client_id": FIXTURE_CLIENT,
            "refresh_token": FIXTURE_REFRESH, "resource": provider.RESOURCE,
        })
        self.assertEqual(storage.load(self.path)["refresh_token"], "rotated-token")

    def test_revoked_refresh_clears_tokens_and_preserves_registration(self):
        storage.save(self.path, self.profile | auth.token_record(token_payload()) | {"expires_at": 0})
        with patch.object(auth, "post_form", side_effect=provider.RemoteError(400, "invalid_grant")):
            with self.assertRaisesRegex(provider.ProbeError, "revoked"):
                auth.access_token(self.path)
        self.assertEqual(storage.load(self.path), self.profile)

    def test_logout_clears_locally_even_if_remote_is_unavailable(self):
        storage.save(self.path, self.profile | auth.token_record(token_payload()))
        with patch.object(auth, "get_json", side_effect=provider.RemoteError(503)):
            self.assertFalse(auth.logout(self.path))
        self.assertEqual(storage.load(self.path), self.profile)

    def test_logout_uses_discovered_openai_endpoint(self):
        storage.save(self.path, self.profile | auth.token_record(token_payload()))
        discovery = {"revocation_endpoint": f"https://{provider.AUTH}/fixture-revoke"}
        with patch.object(auth, "get_json", return_value=discovery), patch.object(auth, "post_form") as revoke:
            self.assertTrue(auth.logout(self.path))
        revoke.assert_called_once_with("/fixture-revoke", {
            "token": FIXTURE_REFRESH, "token_type_hint": "refresh_token", "client_id": FIXTURE_CLIENT,
        }, expect_json=False)
        self.assertEqual(storage.load(self.path), self.profile)


class StreamingTests(unittest.TestCase):
    def test_alternate_header_still_requires_sse_framing(self):
        body = sse("response.output_text.delta", delta="Четыре.") + sse("response.completed")
        for content, success in [(body, True), (b"<html>fixture</html>", False)]:
            with self.subTest(success=success), Stream(content) as response:
                response.headers.replace_header("Content-Type", "text/plain")
                with patch.object(provider, "request", return_value=response):
                    if success:
                        self.assertEqual(provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, lambda delta: None)[2], 1)
                    else:
                        with self.assertRaisesRegex(provider.ProbeError, "without SSE framing"):
                            provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, self.fail)

    def test_split_russian_deltas_require_completed_and_use_plan_token(self):
        text = []
        data = sse("response.output_text.delta", delta="Два плюс два")
        data += sse("response.output_text.delta", delta=" — четыре.")
        data += sse("response.completed")
        with fake_stream(data) as request, patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-api-key"}):
            first, complete, count = provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, text.append)
        self.assertEqual("".join(text), "Два плюс два — четыре.")
        self.assertLessEqual(first, complete)
        self.assertEqual(count, 2)
        args, kwargs = request.call_args
        self.assertEqual(args, (provider.API, "POST", "/v1/responses"))
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {FIXTURE_TOKEN}")
        payload = json.loads(kwargs["body"])
        self.assertEqual(set(payload), {"model", "instructions", "input", "store", "stream"})
        self.assertIs(payload["stream"], True)
        self.assertIs(payload["store"], False)
        request.assert_called_once()

    def test_http_allowance_and_revoked_session_before_stream(self):
        for status, code, message in [
            (429, LIMIT_CODE, "limit"), (401, "subscription_sharing_invalid_user", "authorization"),
        ]:
            with self.subTest(status=status):
                with patch.object(provider, "request", side_effect=provider.RemoteError(status, code)) as request:
                    with self.assertRaisesRegex(provider.ProbeError, message):
                        provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, self.fail)
                request.assert_called_once()

    def test_allowance_after_first_delta(self):
        text = []
        data = sse("response.output_text.delta", delta="Два")
        data += sse("response.failed", response={"error": {"code": LIMIT_CODE}})
        with fake_stream(data), self.assertRaisesRegex(provider.ProbeError, "limit"):
            provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, text.append)
        self.assertEqual(text, ["Два"])

    def test_disconnect_after_first_delta(self):
        data = sse("response.output_text.delta", delta="Два")
        with fake_stream(data), self.assertRaisesRegex(provider.ProbeError, "before response.completed"):
            provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, lambda delta: None)

    def test_timeout_and_transport_disconnect_are_sanitized(self):
        for error, message in [
            (socket.timeout(FIXTURE_TOKEN), "timed out"),
            (http.client.RemoteDisconnected(FIXTURE_TOKEN), "disconnected"),
        ]:
            with self.subTest(message=message):
                with patch.object(provider.http.client, "HTTPSConnection") as connection:
                    connection.return_value.getresponse.side_effect = error
                    with self.assertRaisesRegex(provider.ProbeError, message) as raised:
                        provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, self.fail)
                    self.assertNotIn(FIXTURE_TOKEN, str(raised.exception))
                    connection.return_value.close.assert_called_once()

    def test_incomplete_even_after_text_is_not_success(self):
        data = sse("response.output_text.delta", delta="Два") + sse("response.incomplete")
        with fake_stream(data), self.assertRaisesRegex(provider.ProbeError, "stopped"):
            provider.stream_text(FIXTURE_TOKEN, FIXTURE_SLUG, lambda delta: None)


class CommandTests(unittest.TestCase):
    def test_live_and_credit_flags_gate_all_inference(self):
        for args in [["models"], ["--live", "probe", "--model", FIXTURE_SLUG]]:
            with self.subTest(args=args), patch.object(storage, "profile_store") as store:
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    main(args)
                store.assert_not_called()

    def test_api_key_without_signup_cannot_trigger_catalog_or_inference(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-api-key"}):
            with patch.object(storage, "profile_store", return_value=storage.profile_store(Path(directory))):
                with patch("jarvis_plan.__main__.list_models") as models, redirect_stderr(io.StringIO()):
                    self.assertEqual(main(["--live", "models"]), 1)
                    models.assert_not_called()

    def test_unavailable_model_sends_no_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "profile_store", return_value=storage.profile_store(Path(directory))):
                with patch.object(auth, "access_token", return_value=FIXTURE_TOKEN):
                    with patch("jarvis_plan.__main__.list_models", return_value={"other": "Other"}):
                        with patch("jarvis_plan.__main__.stream_text") as stream, redirect_stderr(io.StringIO()):
                            self.assertEqual(main(["--live", "probe", "--credits-off", "--model", FIXTURE_SLUG]), 1)
                            stream.assert_not_called()
