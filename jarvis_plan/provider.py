"""Direct HTTPS transport and text-only Responses streaming."""

import http.client
import json
import socket
import time
from contextlib import contextmanager
from urllib.parse import urlencode

AUTH = "auth.openai.com"
API = "api.openai.com"
RESOURCE = f"https://{API}/v1"
LIMIT = 1024 * 1024
IO_TIMEOUT = 15
STREAM_TIMEOUT = 60

ALLOWANCE = {
    "subscription_sharing_usage_limit_exceeded", "rate_limit_exceeded",
    "insufficient_quota", "usage_limit_reached",
}


class ProbeError(Exception):
    """An error with a message safe to display in the terminal."""


class RemoteError(ProbeError):
    def __init__(self, status, code=None):
        self.status = status
        self.code = code
        if status == 429 or code in ALLOWANCE:
            message = "Plan usage limit reached. Check https://chatgpt.com/settings/usage."
        elif code in {"model_not_found", "unsupported_model"} or status == 404:
            message = "Model or route unavailable. Check the authorized model catalog."
        elif status == 401 or code == "subscription_sharing_invalid_user":
            message = "Plan authorization rejected. Reconnect in ChatGPT."
        elif code == "subscription_sharing_user_not_eligible":
            message = "The selected account or workspace is ineligible for plan usage."
        elif status == 403:
            message = "OpenAI refused access. Check plan permission and supported region."
        elif status and status >= 500:
            message = "OpenAI service or plan routing is temporarily unavailable."
        else:
            message = "OpenAI rejected or stopped the request."
        super().__init__(f"{message} (HTTP {status})" if status else message)


def as_object(value):
    if not isinstance(value, dict):
        raise ProbeError("Unexpected OpenAI response format.")
    return value


def error_code(payload):
    if not isinstance(payload, dict):
        return None
    value = payload.get("error", payload.get("code"))
    if isinstance(value, dict):
        value = value.get("code")
    return value if isinstance(value, str) else None


@contextmanager
def request(host, method, path, *, body=None, headers=None):
    # Fixed destinations, verified TLS, and no redirects or implicit retries.
    connection = http.client.HTTPSConnection(host, timeout=IO_TIMEOUT)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                try:
                    payload = json.loads(response.read(LIMIT))
                except (ValueError, OSError, http.client.HTTPException):
                    payload = None
                raise RemoteError(response.status, error_code(payload))
            yield response
    except socket.timeout:
        raise ProbeError("OpenAI request timed out.") from None
    except (OSError, http.client.HTTPException):
        raise ProbeError("OpenAI connection failed or disconnected.") from None
    finally:
        connection.close()


def get_json(host, method, path, **kwargs):
    with request(host, method, path, **kwargs) as response:
        raw = response.read(LIMIT + 1)
    try:
        if len(raw) <= LIMIT:
            return as_object(json.loads(raw))
    except ValueError:
        pass
    raise ProbeError("Unexpected OpenAI response format.")


def post_form(path, form, *, expect_json=True):
    options = dict(body=urlencode(form), headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    })
    if expect_json:
        return get_json(AUTH, "POST", path, **options)
    with request(AUTH, "POST", path, **options):
        return None


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def list_models(token):
    payload = get_json(API, "GET", "/v1/models", headers=bearer(token))
    models = payload.get("models")
    if not isinstance(models, list):
        raise ProbeError("Unexpected plan model catalog format.")
    return {
        item["slug"]: item.get("display_name") or item["slug"]
        for item in models
        if isinstance(item, dict)
        and item.get("visibility") == "list"
        and isinstance(item.get("slug"), str)
        and item["slug"]
    }


def stream_events(response, started, *, check_framing=False):
    fields = []
    size = 0
    while time.monotonic() - started < STREAM_TIMEOUT:
        raw = response.readline(LIMIT + 1)
        if time.monotonic() - started >= STREAM_TIMEOUT:
            break
        if len(raw) > LIMIT:
            raise ProbeError("Stream line exceeded the probe size limit.")
        if not raw:
            return
        line = raw.rstrip(b"\r\n")
        if check_framing and line:
            if not line.startswith((b"data:", b"event:", b"id:", b"retry:", b":")):
                raise ProbeError("OpenAI returned HTTP success without SSE framing.")
            check_framing = False
        if not line:
            if fields:
                try:
                    yield as_object(json.loads(b"\n".join(fields)))
                except ValueError:
                    raise ProbeError("Malformed OpenAI stream event.") from None
                fields.clear()
                size = 0
        elif line.startswith(b"data:"):
            size += len(raw)
            if size > LIMIT:
                raise ProbeError("Stream event exceeded the probe size limit.")
            fields.append(line.removeprefix(b"data:").removeprefix(b" "))
    raise ProbeError("OpenAI stream exceeded the probe deadline.")


def stream_text(token, model, on_delta):
    body = {
        "model": model,
        "instructions": "Отвечай кратко и только по-русски.",
        "input": [{"role": "user", "content": "Одним коротким предложением скажи, чему равны два плюс два."}],
        "stream": True,
        "store": False,
    }
    headers = bearer(token) | {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    first_delta = None
    deltas = 0
    started = time.monotonic()
    with request(API, "POST", "/v1/responses", body=json.dumps(body), headers=headers) as response:
        media_type = response.headers.get_content_type()
        if media_type == "application/json":
            try:
                error = error_code(json.loads(response.read(LIMIT)))
            except ValueError:
                error = None
            if error:
                raise RemoteError(None, error)
            raise ProbeError("OpenAI returned JSON instead of an event stream.")
        # The request explicitly asks for SSE. Some relays change or combine
        # Content-Type headers, so validate the event framing in that case.
        for event in stream_events(response, started, check_framing=media_type != "text/event-stream"):
            kind = event.get("type")
            if kind == "response.output_text.delta":
                delta = event.get("delta")
                if not isinstance(delta, str):
                    raise ProbeError("Malformed text delta.")
                if delta:
                    if first_delta is None:
                        first_delta = time.monotonic() - started
                    deltas += 1
                    on_delta(delta)
            elif kind == "response.completed":
                if first_delta is None:
                    raise ProbeError("OpenAI completed the response without a text delta.")
                return first_delta, time.monotonic() - started, deltas
            elif kind in {"error", "response.failed", "response.incomplete"}:
                details = event.get("response") or event
                raise RemoteError(None, error_code(details))
    raise ProbeError("OpenAI disconnected before response.completed.")
