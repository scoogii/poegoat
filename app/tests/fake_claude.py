"""Stands in for Claude Code in tests: same flags, same stream-json, tools through PoeGoat's real bridge."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tradefinder_app.mcp.stdio_server import BridgeClient  # noqa: E402

args = sys.argv[1:]
SID = "11111111-2222-4333-8444-555555555555"


def out(o):
    print(json.dumps(o), flush=True)


def opt(name):
    return args[args.index(name) + 1] if name in args else None


msg = json.loads(sys.stdin.readline())["message"]
content = msg["content"]
text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content)
with open(os.path.join(os.getcwd(), "calls.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": args, "content": content, "env": [k for k in os.environ if k.startswith("ANTHROPIC")],
                        "system": open(opt("--system-prompt-file"), encoding="utf-8").read()}) + "\n")
if "crash" in text and "--resume" in args:
    sys.exit("No conversation found with session ID")
out({"type": "system", "subtype": "init", "session_id": opt("--resume") or SID,
     "mcp_servers": [{"name": "poegoat", "status": "connected"}]})
if "hang" in text:
    time.sleep(60)
if "expired" in text:
    out({"type": "assistant", "error": "authentication_failed", "message": {"model": "<synthetic>", "content": [
        {"type": "text", "text": "Not logged in"}]}})
    out({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"})
    sys.exit(1)


def say(t):
    out({"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}})
    for i in range(0, len(t), 9):
        out({"type": "stream_event", "event": {"type": "content_block_delta",
                                                "delta": {"type": "text_delta", "text": t[i:i + 9]}}})
    out({"type": "assistant", "message": {"model": "m", "content": [{"type": "text", "text": t}]}})


if "belt" in text:
    say("Looking.")
    inp = {"slot": "ring", "stats": {"life": 60}, "max_price_ex": 100}
    out({"type": "assistant", "message": {"model": "m", "content": [
        {"type": "tool_use", "id": "t1", "name": "mcp__poegoat__search_trade", "input": inp}]}})
    server = json.load(open(opt("--mcp-config"), encoding="utf-8"))["mcpServers"]["poegoat"]
    r = BridgeClient(server["env"]["TRADEFINDER_DATA"]).request("/tools/call", {"name": "search_trade", "arguments": inp})
    out({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": r["text"],
                                                 "is_error": r["is_error"]}]}})
say("Done.")
out({"type": "result", "subtype": "success", "is_error": False, "result": "Done."})
