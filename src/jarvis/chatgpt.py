"""ChatGPT plan access through the application's existing local OAuth grant."""

import time
from collections.abc import Sequence

from .http_stream import StreamingHttpProvider, https_chat_stream
from .interfaces import ChatMessage, ReplyUnavailable


def plan_access_token(*, state_dir=None) -> str:
    try:
        from jarvis_plan import auth, storage
    except ImportError:
        raise ReplyUnavailable("plan_setup") from None

    try:
        directory = storage.STATE_DIR if state_dir is None else state_dir
        with storage.profile_store(directory) as path:
            return auth.access_token(path)
    except OSError:
        raise ReplyUnavailable("plan_authorization") from None
    except auth.RemoteError as error:
        if error.status in (401, 403) or error.code in auth.UNUSABLE_REFRESH:
            raise ReplyUnavailable("plan_authorization") from None
        if error.status == 429:
            raise ReplyUnavailable("plan_limit") from None
        raise ReplyUnavailable("server") from None
    except auth.ProbeError as error:
        # The OAuth helper sanitizes transport failures into fixed messages.
        if str(error) == "OpenAI connection failed or disconnected.":
            raise ReplyUnavailable("offline") from None
        if str(error) == "OpenAI request timed out.":
            raise ReplyUnavailable("timeout") from None
        raise ReplyUnavailable("plan_authorization") from None


class ChatGPTPlanProvider(StreamingHttpProvider):
    host = "api.openai.com"
    path = "/v1/responses"

    def __init__(self, model, *, deadlines=None, transport=None, on_usage=None,
                 token_loader=plan_access_token):
        super().__init__(deadlines=deadlines, transport=transport or https_chat_stream,
                         on_usage=on_usage)
        self._model = model
        self._token_loader = token_loader

    def _authorization(self) -> str:
        return self._token_loader()

    def _build_payload(self, messages: Sequence[ChatMessage]) -> dict:
        if not messages or messages[0].role != "system":
            raise ReplyUnavailable("request")
        history = messages[1:]
        if not any(message.role == "user" for message in history):
            raise ReplyUnavailable("request")
        if any(message.role not in {"user", "assistant"} for message in history):
            raise ReplyUnavailable("request")
        return {
            "model": self._model,
            "instructions": messages[0].content,
            "input": [{"role": message.role, "content": message.content} for message in history],
            "store": False,
            "stream": True,
        }

    @staticmethod
    def _status_error(status: int) -> ReplyUnavailable:
        if status in (401, 403):
            return ReplyUnavailable("plan_authorization", status)
        if status in (402, 429):
            return ReplyUnavailable("plan_limit", status)
        return StreamingHttpProvider._status_error(status)

    @staticmethod
    def _parse_sse(response, emit_text, emit_usage, stop):
        from jarvis_plan.provider import ALLOWANCE, ProbeError, error_code, stream_events

        seen_text = False
        try:
            for event in stream_events(response, time.monotonic(), check_framing=True):
                if stop.is_set():
                    return
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    delta = event.get("delta")
                    if not isinstance(delta, str):
                        raise ReplyUnavailable("protocol")
                    if delta:
                        emit_text(delta)
                        seen_text = True
                elif kind == "response.output_item.added":
                    item = event.get("item")
                    if not isinstance(item, dict) or item.get("type") not in {"message", "reasoning"}:
                        raise ReplyUnavailable("protocol")
                elif kind == "response.completed":
                    if not seen_text:
                        raise ReplyUnavailable("protocol")
                    usage = event.get("response", {}).get("usage")
                    if isinstance(usage, dict):
                        emit_usage({
                            field: usage[field]
                            for field in ("input_tokens", "output_tokens", "total_tokens")
                            if type(usage.get(field)) is int and usage[field] >= 0
                        })
                    return
                elif kind in {"error", "response.failed", "response.incomplete"}:
                    code = error_code(event.get("response") or event)
                    raise ReplyUnavailable("plan_limit" if code in ALLOWANCE else "server")
        except ProbeError:
            raise ReplyUnavailable("protocol") from None
        if not stop.is_set():
            raise ReplyUnavailable("offline")
