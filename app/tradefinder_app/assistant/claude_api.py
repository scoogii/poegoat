"""Claude Messages API over plain urllib (no SDK: nothing extra for PyInstaller to bundle).

Checked against the Claude API docs on 2026-12-21 (platform.claude.com, linked from docs.claude.com):
  * POST https://api.anthropic.com/v1/messages, headers x-api-key, anthropic-version: 2023-06-01,
    content-type: application/json. Body: model, max_tokens, system, messages, tools, stream.
  * Streaming (SSE): message_start, content_block_start, content_block_delta (text_delta,
    input_json_delta, thinking_delta, signature_delta), content_block_stop, message_delta
    (stop_reason), message_stop, ping, error; unknown event types must be ignored.
  * Tool use: stop_reason "tool_use"; send the assistant content back unchanged (thinking blocks
    included) and answer each tool_use block with a tool_result (is_error for failures).
    Sonnet 5.5 / Opus 5.5 don't accept forced tool_choice; "none" is fine.
  * Errors: 400 invalid_request_error, 401 authentication_error, 403 permission_error,
    404 not_found_error, 413 request_too_large, 429 rate_limit_error (retry-after), 500 api_error,
    529 overloaded_error; mid-stream errors arrive as an `error` event.
  * GET /v1/models/{model_id} validates a key and a model without spending tokens.

The key goes ONLY to https://api.anthropic.com (checked before every request; redirects are refused
so the x-api-key header can never follow one to another host). It never appears in an exception.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional

API_HOST = "https://api.anthropic.com/"
MESSAGES_URL = API_HOST + "v1/messages"
MODELS_URL = API_HOST + "v1/models/"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = "claude-sonnet-5-5"
MODELS = [
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "note": "fastest, cheapest"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5", "note": "recommended"},
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "note": "most capable, slower, costs more"},
]
MODEL_IDS = {m["id"] for m in MODELS}
USER_AGENT = "PoeGoat (Ask Claude; urllib)"


class ClaudeApiError(RuntimeError):
    def __init__(self, kind: str, message: str, status: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


FRIENDLY = {
    "authentication_error": ("auth", "Claude rejected the API key (401). Check it in Settings → Ask Claude, or create a new "
                                     "one at console.anthropic.com."),
    "permission_error": ("permission", "This API key isn't allowed to use that model or feature (403). Check your "
                                       "workspace in the Claude Console, or pick another model."),
    "not_found_error": ("not_found", "Claude doesn't know that model for this key (404). Pick another model in Settings."),
    "rate_limit_error": ("rate_limit", "Claude's rate limit or your spend limit was reached (429). Wait a minute and "
                                       "try again; if it keeps happening, check your limits in the Claude Console."),
    "overloaded_error": ("overloaded", "Claude is overloaded right now (529). Try again in a minute."),
    "request_too_large": ("too_large", "This conversation got too long. Click Clear chat and ask again."),
    "api_error": ("server", "Claude had an internal error. Try again."),
    "timeout_error": ("server", "Claude timed out. Try again."),
    "invalid_request_error": ("bad_request", "Claude refused the request: {msg}"),
}
_BY_STATUS = {401: "authentication_error", 403: "permission_error", 404: "not_found_error", 413: "request_too_large",
              429: "rate_limit_error", 500: "api_error", 504: "timeout_error", 529: "overloaded_error",
              400: "invalid_request_error"}


def api_error(status: Optional[int], err_type: Optional[str], message: str = "",
              retry_after: Optional[float] = None) -> ClaudeApiError:
    t = err_type if err_type in FRIENDLY else _BY_STATUS.get(status or 0, "api_error")
    kind, text = FRIENDLY[t]
    msg = text.format(msg=(message or "invalid request")[:300])
    if t == "rate_limit_error" and retry_after:
        msg += f" (Claude asked to wait {retry_after:.0f} s.)"
    return ClaudeApiError(kind, msg, status, retry_after)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):        # never forward x-api-key to a redirect target
        return None


def default_opener() -> Callable[[urllib.request.Request, float], Any]:
    op = urllib.request.build_opener(_NoRedirect)
    return lambda req, timeout: op.open(req, timeout=timeout)


def iter_sse(lines: Iterable[bytes]):
    """bytes lines -> (event, data dict). Handles multi-line data and ignores comments."""
    event, data = None, []
    for raw in lines:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if not line:
            if data:
                try:
                    yield event, json.loads("\n".join(data))
                except ValueError:
                    pass
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data:
        try:
            yield event, json.loads("\n".join(data))
        except ValueError:
            pass


class MessageBuilder:
    """Rebuilds the final assistant message from stream events (thinking blocks kept verbatim)."""

    def __init__(self, on_text: Callable[[str], None] = None):
        self.blocks: Dict[int, Dict[str, Any]] = {}
        self._json: Dict[int, str] = {}
        self.stop_reason: Optional[str] = None
        self.usage: Dict[str, Any] = {}
        self.on_text = on_text or (lambda t: None)

    def feed(self, ev: Dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "message_start":
            self.usage.update((ev.get("message") or {}).get("usage") or {})
        elif t == "content_block_start":
            i = int(ev.get("index", len(self.blocks)))
            self.blocks[i] = dict(ev.get("content_block") or {})
            if self.blocks[i].get("type") == "tool_use":
                self._json[i] = ""
        elif t == "content_block_delta":
            i, d = int(ev.get("index", 0)), ev.get("delta") or {}
            b = self.blocks.setdefault(i, {"type": "text", "text": ""})
            dt = d.get("type")
            if dt == "text_delta":
                b["text"] = b.get("text", "") + d.get("text", "")
                self.on_text(d.get("text", ""))
            elif dt == "input_json_delta":
                self._json[i] = self._json.get(i, "") + d.get("partial_json", "")
            elif dt == "thinking_delta":
                b["thinking"] = b.get("thinking", "") + d.get("thinking", "")
            elif dt == "signature_delta":
                b["signature"] = d.get("signature", "")
        elif t == "content_block_stop":
            i = int(ev.get("index", 0))
            if i in self._json:
                try:
                    self.blocks[i]["input"] = json.loads(self._json.pop(i) or "{}")
                except ValueError:
                    self.blocks[i]["input"] = {}
        elif t == "message_delta":
            self.stop_reason = (ev.get("delta") or {}).get("stop_reason") or self.stop_reason
            self.usage.update(ev.get("usage") or {})
        elif t == "error":
            e = ev.get("error") or {}
            raise api_error(None, e.get("type"), e.get("message", ""))

    def message(self) -> Dict[str, Any]:
        return {"role": "assistant", "content": [self.blocks[i] for i in sorted(self.blocks)],
                "stop_reason": self.stop_reason, "usage": self.usage}


class ClaudeClient:
    def __init__(self, get_key: Callable[[], Optional[str]], opener: Callable = None, timeout: float = 120.0):
        self.get_key = get_key
        self.opener = opener or default_opener()
        self.timeout = timeout

    def _request(self, url: str, body: Optional[Dict[str, Any]] = None, key: Optional[str] = None,
                 method: str = "POST") -> urllib.request.Request:
        if not url.startswith(API_HOST):
            raise ClaudeApiError("bug", "Refusing to send the API key anywhere except api.anthropic.com")
        k = key or self.get_key()
        if not k:
            raise ClaudeApiError("no_key", "Add your Claude API key in Settings → Ask Claude first.")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "x-api-key": k, "anthropic-version": API_VERSION, "content-type": "application/json",
            "accept": "text/event-stream" if body and body.get("stream") else "application/json",
            "user-agent": USER_AGENT})
        return req

    def _open(self, req):
        try:
            return self.opener(req, self.timeout)
        except urllib.error.HTTPError as e:
            status, err_type, msg, ra = e.code, None, "", None
            try:
                ra = float(e.headers.get("retry-after")) if e.headers and e.headers.get("retry-after") else None
            except (TypeError, ValueError):
                ra = None
            try:
                j = json.loads(e.read().decode("utf-8", "replace") or "{}")
                err_type, msg = (j.get("error") or {}).get("type"), (j.get("error") or {}).get("message", "")
            except Exception:
                pass
            if 300 <= status < 400:
                raise ClaudeApiError("network", "api.anthropic.com answered with a redirect; refusing to follow it.", status)
            raise api_error(status, err_type, msg, ra) from None
        except urllib.error.URLError as e:
            raise ClaudeApiError("network", f"Couldn't reach api.anthropic.com ({getattr(e, 'reason', e)}). "
                                            "Check your internet connection or proxy.") from None
        except (TimeoutError, OSError) as e:
            raise ClaudeApiError("network", f"Connection to api.anthropic.com failed ({e.__class__.__name__}).") from None

    def test_key(self, model: str, key: Optional[str] = None) -> Dict[str, Any]:
        """GET /v1/models/{model}: checks key and model, costs no tokens."""
        resp = self._open(self._request(MODELS_URL + model, None, key, method="GET"))
        try:
            data = json.loads(resp.read().decode("utf-8") or "{}")
        finally:
            _close(resp)
        return {"ok": True, "model": data.get("id", model), "display_name": data.get("display_name") or model}

    def stream(self, body: Dict[str, Any], on_text: Callable[[str], None] = None,
               cancel: Optional[threading.Event] = None) -> Dict[str, Any]:
        body = dict(body, stream=True)
        resp = self._open(self._request(MESSAGES_URL, body))
        mb = MessageBuilder(on_text)
        try:
            for event, data in iter_sse(_lines(resp)):
                if cancel is not None and cancel.is_set():
                    raise ClaudeApiError("stopped", "Stopped.")
                mb.feed(data)
                if data.get("type") == "message_stop":
                    break
        except (OSError, ValueError) as e:
            raise ClaudeApiError("network", f"The answer was cut off ({e.__class__.__name__}). Try again.") from None
        finally:
            _close(resp)
        msg = mb.message()
        if msg["stop_reason"] is None and not (cancel is not None and cancel.is_set()):
            raise ClaudeApiError("network", "The answer was cut off before it finished. Try again.")
        return msg


def _lines(resp) -> Iterable[bytes]:
    if hasattr(resp, "readline"):
        while True:
            line = resp.readline()
            if not line:
                return
            yield line
    else:
        yield from resp


def _close(resp) -> None:
    try:
        resp.close()
    except Exception:
        pass
