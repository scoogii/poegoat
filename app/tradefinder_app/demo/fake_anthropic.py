"""A fake api.anthropic.com at the urllib level (for tests and the demo server; never shipped).

FakeAnthropic(handler) is an `opener(req, timeout)`: it records every request (url, headers, body)
and answers with SSE built from simple turn descriptions, so the real ClaudeClient / ChatSession
code paths run unchanged.
"""
from __future__ import annotations

import io
import json
import urllib.error
from email.message import Message
from typing import Any, Callable, Dict, List, Optional


def sse(events: List[Dict[str, Any]]) -> bytes:
    out = []
    for e in events:
        out.append(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n")
    return "".join(out).encode("utf-8")


def turn(text: str = "", tools: Optional[List[Dict[str, Any]]] = None, stop: Optional[str] = None,
         thinking: Optional[str] = None, chunk: int = 12, model: str = "claude-sonnet-5-5") -> bytes:
    """One streamed assistant message: optional thinking block, text, then tool_use blocks."""
    ev: List[Dict[str, Any]] = [{"type": "message_start", "message": {
        "id": "msg_fake", "type": "message", "role": "assistant", "content": [], "model": model,
        "stop_reason": None, "usage": {"input_tokens": 100, "output_tokens": 1}}}, {"type": "ping"}]
    i = 0
    if thinking is not None:
        ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "thinking", "thinking": ""}})
        ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "thinking_delta", "thinking": thinking}})
        ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "signature_delta", "signature": "sig-" + str(i)}})
        ev.append({"type": "content_block_stop", "index": i})
        i += 1
    if text:
        ev.append({"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
        for k in range(0, len(text), chunk):
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": text[k:k + chunk]}})
        ev.append({"type": "content_block_stop", "index": i})
        i += 1
    for t in tools or []:
        ev.append({"type": "content_block_start", "index": i, "content_block": {
            "type": "tool_use", "id": t["id"], "name": t["name"], "input": {}}})
        js = json.dumps(t.get("input", {}))
        ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": ""}})
        for k in range(0, len(js), 9):
            ev.append({"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": js[k:k + 9]}})
        ev.append({"type": "content_block_stop", "index": i})
        i += 1
    ev.append({"type": "message_delta", "delta": {"stop_reason": stop or ("tool_use" if tools else "end_turn"),
                                                   "stop_sequence": None}, "usage": {"output_tokens": 50}})
    ev.append({"type": "message_stop"})
    return sse(ev)


class _Resp(io.BytesIO):
    status = 200

    def __init__(self, data: bytes, headers: Optional[Dict[str, str]] = None):
        super().__init__(data)
        self.headers = headers or {}


def http_error(url: str, status: int, err_type: str, message: str = "", headers: Optional[Dict[str, str]] = None):
    h = Message()
    for k, v in (headers or {}).items():
        h[k] = v
    body = json.dumps({"type": "error", "error": {"type": err_type, "message": message or err_type}}).encode()
    return urllib.error.HTTPError(url, status, err_type, h, io.BytesIO(body))


class FakeAnthropic:
    """handler(body, n) -> bytes (an SSE stream from turn()) or an Exception to raise."""

    def __init__(self, handler: Callable[[Dict[str, Any], int], Any],
                 models: Optional[Callable[[str, Dict[str, str]], Any]] = None):
        self.handler, self.models = handler, models
        self.requests: List[Dict[str, Any]] = []

    def __call__(self, req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        self.requests.append({"url": req.full_url, "method": req.get_method(), "headers": headers, "body": body})
        if req.full_url.startswith("https://api.anthropic.com/v1/models/"):
            r = self.models(req.full_url, headers) if self.models else None
            if isinstance(r, Exception):
                raise r
            mid = req.full_url.rsplit("/", 1)[1]
            return _Resp(json.dumps(r or {"type": "model", "id": mid, "display_name": mid}).encode())
        r = self.handler(body, len([x for x in self.requests if x["url"].endswith("/v1/messages")]))
        if isinstance(r, Exception):
            raise r
        return _Resp(r, {"content-type": "text/event-stream"})


def last_tool_results(body: Dict[str, Any]) -> Dict[str, Any]:
    """{tool_use_id: parsed JSON content} from the newest user message."""
    msg = body["messages"][-1]
    out = {}
    if isinstance(msg.get("content"), list):
        for b in msg["content"]:
            if b.get("type") == "tool_result":
                try:
                    out[b["tool_use_id"]] = json.loads(b["content"])
                except (TypeError, ValueError):
                    out[b["tool_use_id"]] = b["content"]
    return out


def demo_conversation(body: Dict[str, Any], n: int) -> bytes:
    """Scripted demo: search rings -> simulate the best one -> answer with the simulator's numbers."""
    res = last_tool_results(body)
    if "toolu_search" not in res and "toolu_plan" not in res:
        return turn("I'll look for a ring that fixes your chaos res without breaking your caps.",
                    [{"id": "toolu_search", "name": "search_trade",
                      "input": {"slot": "ring", "stats": {"life": 60, "chaos_res": 15}, "max_price_ex": 100,
                                "instant_buyout": True, "top_n": 4}}])
    if "toolu_search" in res:
        rows = (res["toolu_search"] or {}).get("results") or []
        best = next((r for r in rows if r.get("scored_against")), rows[0] if rows else None)
        if not best:
            return turn("No ring matched those stats under 100 ex. Try a higher budget.")
        return turn(f"**{best['name']}** scores best. Checking it against your whole character first.",
                    [{"id": "toolu_plan", "name": "simulate_plan",
                      "input": {"changes": [{"slot": best["scored_against"], "listing_id": best["listing_id"]}]}}])
    plan = res["toolu_plan"] or {}
    sh = plan.get("sheet", {})
    ch, li = sh.get("chaos_res", {}), sh.get("light_res", {})
    lines = [f"The simulator says this ring takes chaos res **{ch.get('before')}% → {ch.get('after')}%** "
             f"and lightning **{li.get('before')}% → {li.get('after')}%** (cap {li.get('cap', 75):.0f}%)."]
    new = [v for v in plan.get("violations", []) if v.get("new") or v.get("worse")]
    if not new:
        lines.append(f"- No new violations; plan score **{plan.get('plan_score')}/10**.")
    for v in new:
        lines.append(f"- ⚠ {v['text']}")
    blocking = {v["text"] for v in new}
    for f in [f for f in plan.get("fixes", []) if f.get("violation") in blocking][:1]:
        if f.get("slots"):
            lines.append(f"- Fix: {f['slots'][0]}")
    lines.append("\nIf you like it, click **Open on trade site** on the card and buy it there yourself.")
    return turn("\n".join(lines))
