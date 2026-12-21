import json
import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
os.environ.setdefault("TRADEFINDER_DATA", tempfile.mkdtemp(prefix="tf-test-"))

from tradefinder_app.trade.transport import HttpResponse  # noqa: E402

DEMO = APP / "tradefinder_app" / "demo"
EXAMPLES = APP.parent / "examples"


def listings():
    return json.loads((DEMO / "listings.json").read_text(encoding="utf-8"))["result"]


class Clock:
    """Fake monotonic clock; sleep() advances it."""
    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class TradeSite:
    """Scripted trade2 endpoints. `search_responses` are consumed in order (last one repeats)."""
    def __init__(self, items, search_responses=None, rl_headers=None):
        self.by_id = {i["id"]: i for i in items}
        self.ids = list(self.by_id)
        self.rl = rl_headers or {}
        self.search_responses = search_responses or [HttpResponse(200, dict(self.rl), json.dumps(
            {"id": "Q1", "result": self.ids, "total": len(self.ids)}))]
        self.calls = []
        self.on_request = None      # hook(method, path, cancel_token): e.g. cancel mid-request

    def request(self, method, path, body=None, cancel=None):
        self.calls.append((method, path, body))
        if self.on_request:
            self.on_request(method, path, cancel)
        if path.startswith("/api/trade2/search/"):
            return self.search_responses.pop(0) if len(self.search_responses) > 1 else self.search_responses[0]
        if path.startswith("/api/trade2/fetch/"):
            ids = path.split("/api/trade2/fetch/")[1].split("?")[0].split(",")
            assert len(ids) <= 10, "fetch must batch at most 10 ids"
            return HttpResponse(200, dict(self.rl), json.dumps({"result": [self.by_id[i] for i in ids]}))
        return HttpResponse(404, {}, "{}")
