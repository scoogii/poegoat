"""Browser preview with mocked backends: `python -m app --demo-server` (or `python main.py --demo-server`).

Real code paths, fake network: the real scorer rates realistic mock listings against
the DEMO build (demo/build9.xml, sample data only), the real price-check code parses mock poe.ninja JSON, the real character-sync code
reads mock account JSON, and the mock site sends realistic X-Rate-Limit-* headers.
"""
from __future__ import annotations

import io
import json
import mimetypes
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict

from .. import paths
from ..context import build_context
from ..pricecheck.ninja import NinjaFetcher
from ..scoring.adapter import ScorerAdapter
from ..trade.match import check_listing, weighted_total
from ..trade.cancel import Cancelled
from ..trade.transport import HttpResponse
from .api import Api

DEMO = Path(__file__).resolve().parent.parent / "demo"


class DemoShell:
    def __init__(self):
        self.ctx = None
        self.opened = []
        self.signed_out = False
        self.clipboard = {"seq": 0, "text": ""}

    def open_url(self, url, where):
        self.opened.append((url, where))
        return "Demo mode: would open the trade site " + ("in the sign-in window" if where == "signin" else "in your browser")

    def open_signin(self):
        self.signed_out = False
        return self.signin_status()

    def signin_status(self):
        if self.signed_out:
            return {"open": True, "visible": False, "state": "signed_out", "logged_in": False, "on_site": True,
                    "url": "https://www.pathofexile.com/login", "message": "Not signed in", "demo": True}
        return {"open": True, "visible": False, "state": "signed_in", "on_site": True, "logged_in": True,
                "url": "https://www.pathofexile.com/my-account", "message": "Signed in", "demo": True}

    def sign_out(self):
        self.signed_out = True
        return self.signin_status()

    def read_clipboard(self):
        return dict(self.clipboard)

    def copy_text(self, text):
        return False      # the page falls back to navigator.clipboard

    def restart_hotkey(self):
        s = self.ctx.storage.get_settings()
        self.ctx.prices.hotkey_state = {"active": bool(s.get("pricecheck_enabled")), "key": s.get("hotkey"),
                                        "message": f"Listening for {s.get('hotkey')} in Path of Exile (demo)"}
        return self.ctx.prices.hotkey_state


class MockLimits:
    """A small model of the site's limiter, so the demo sends realistic X-Rate-Limit-* headers."""

    POLICIES = {"search": ("trade-search-request-limit", {"Ip": "5:10:60,15:60:300,30:300:1800", "Account": "3:5:60"}),
                "fetch": ("trade-fetch-request-limit", {"Ip": "12:4:60,16:12:300"})}

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.hits = {"search": [], "fetch": []}

    def hit(self, kind):
        self.hits[kind].append(self.clock())

    def headers(self, kind, penalty=0):
        policy, rules = self.POLICIES[kind]
        now = self.clock()
        h = {"x-rate-limit-policy": policy, "x-rate-limit-rules": ",".join(rules)}
        for rule, spec in rules.items():
            states = []
            for part in spec.split(","):
                _mx, period, _pen = (int(x) for x in part.split(":"))
                n = sum(1 for t in self.hits[kind] if now - t < period)
                states.append(f"{n}:{period}:{penalty}")
            h[f"x-rate-limit-{rule.lower()}"] = spec
            h[f"x-rate-limit-{rule.lower()}-state"] = ",".join(states)
        return h


class DemoTransport:
    """Mock pathofexile.com: search, fetch, character-window, with realistic rate-limit headers.

    `latency` (s) makes requests take a while (screenshots of a running search); cancel tokens
    interrupt it like an aborted webview fetch. `first_search_429` answers the first search 429 once."""

    EXTRA_NAMES = ["Grim Spiral", "Ember Coil", "Doom Knot", "Viper Band", "Storm Whorl", "Rune Loop",
                   "Hollow Coil", "Dread Turn", "Woe Band", "Cinder Loop"]

    def __init__(self, first_search_429: bool = False, parse_lines=None, latency: float = 0.25,
                 extra_listings: bool = False):
        self.listings = json.loads((DEMO / "listings.json").read_text(encoding="utf-8"))["result"]
        self.by_id = {l["id"]: l for l in self.listings}
        if extra_listings:
            self.add_extra_listings()
        self.account = json.loads((DEMO / "account.json").read_text(encoding="utf-8"))
        self._429 = first_search_429
        self.parse_lines = parse_lines           # scorer's mod parser, to apply stat filters like the site
        self.latency = latency
        self.limits = MockLimits()
        self.calls = []

    def request(self, method, path, body=None, cancel=None):
        self.calls.append((method, path))
        if cancel is not None:
            if cancel.wait(self.latency):
                raise Cancelled(cancel.reason or "cancelled")
        else:
            time.sleep(self.latency)
        if path.startswith("/api/trade2/search/"):
            self.limits.hit("search")
            if self._429:
                self._429 = False
                return HttpResponse(429, {**self.limits.headers("search", penalty=4), "retry-after": "4"},
                                    '{"error":{"code":3,"message":"Rate limit exceeded"}}')
            ids = [i for i, l in self.by_id.items()
                   if self._within_price(l, body) and self._matches_item(l, body) and self._matches_stats(l, body)
                   and self._matches_weight(l, body)]
            ids = self._sorted(ids, body)
            return HttpResponse(200, self.limits.headers("search"),
                                json.dumps({"id": "DemoQ1d", "result": ids, "total": len(ids) + 41 if ids else 0}))
        if path.startswith("/api/trade2/fetch/"):
            self.limits.hit("fetch")
            ids = path.split("/api/trade2/fetch/")[1].split("?")[0].split(",")
            return HttpResponse(200, self.limits.headers("fetch"),
                                json.dumps({"result": [self.by_id[i] for i in ids if i in self.by_id]}))
        if path.startswith("/api/trade2/data/leagues"):
            return HttpResponse(200, {}, json.dumps({"result": [
                {"id": "Conquerors of Wraeclast", "realm": "poe2", "text": "Conquerors of Wraeclast"},
                {"id": "HC Conquerors of Wraeclast", "realm": "poe2", "text": "HC Conquerors of Wraeclast"},
                {"id": "Standard", "realm": "poe2", "text": "Standard"}]}))
        if path.startswith("/character-window/get-characters"):
            return HttpResponse(200, {}, json.dumps(self.account["characters"]))
        if path.startswith("/character-window/get-items"):
            return HttpResponse(200, {}, json.dumps(self.account["items"]))
        return HttpResponse(404, {}, "{}")

    def add_extra_listings(self):
        """Screenshots: a second page of (renamed, pricier) listings so "Load more" and its cancel show."""
        for l, name in zip(list(self.listings), self.EXTRA_NAMES):
            c = json.loads(json.dumps(l))
            c["id"], c["item"]["name"] = c["id"] + "b", name
            c["listing"]["price"]["amount"] = round(c["listing"]["price"]["amount"] * 1.4, 1)
            self.listings.append(c)
            self.by_id[c["id"]] = c

    @staticmethod
    def _matches_item(listing, body):
        """query.type (base type) and query.name (unique name), like the site."""
        q = (body or {}).get("query") or {}
        item = listing.get("item") or {}
        if q.get("type") and q["type"] != item.get("baseType"):
            return False
        return not q.get("name") or q["name"] == item.get("name")

    def _matches_stats(self, listing, body):
        if self.parse_lines is None or not body:
            return True
        return not check_listing(body, listing, self.parse_lines, groups=("and", "count", "not"))

    def _matches_weight(self, listing, body):
        """A weighted group's minimum total, like the site."""
        if self.parse_lines is None or not body:
            return True
        for i, g in enumerate(((body.get("query") or {}).get("stats")) or []):
            mn = (g.get("value") or {}).get("min") if g.get("type") == "weight" else None
            if mn and (weighted_total(body, listing, self.parse_lines, i) or 0.0) < float(mn):
                return False
        return True

    def _sorted(self, ids, body):
        """{"statgroup.0": "desc"} = by the weighted group's total, best first (like the site). Price sorts keep
        the file's order (the demo always fetched them that way)."""
        sort = (body or {}).get("sort") or {}
        if sort.get("statgroup.0") == "desc" and self.parse_lines is not None:
            tot = {i: weighted_total(body, self.by_id[i], self.parse_lines, 0) or 0.0 for i in ids}
            return sorted(ids, key=lambda i: -tot[i])
        return ids

    RATES = {"exalted": 1.0, "divine": 150.0, "chaos": 12.5}     # same as the demo's poe.ninja data

    def _within_price(self, listing, body):
        """Mimic trade_filters.price: no option = exalted equivalent, else that currency only."""
        price = (((body or {}).get("query") or {}).get("filters") or {}).get("trade_filters", {}).get("filters", {}).get("price")
        if not price or price.get("max") is None:
            return True
        p = listing["listing"]["price"]
        opt = price.get("option")
        if opt:
            return p["currency"] == opt and p["amount"] <= price["max"]
        return p["amount"] * self.RATES.get(p["currency"], 0) <= price["max"] * self.RATES["exalted"]


class _Resp:
    def __init__(self, body: str):
        self._b = body.encode()
        self.status = 200
        self.headers = {"ETag": '"demo"'}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def demo_ninja_opener():
    data = json.loads((DEMO / "ninja.json").read_text(encoding="utf-8"))

    def opener(req, timeout):
        url = req.full_url
        if url.endswith("/economy/leagues"):
            return _Resp(json.dumps(data["leagues"]))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        t = q.get("type", [""])[0]
        if "/exchange/" in url:
            return _Resp(json.dumps(data["exchange"].get(t) or {"core": data["core"], "lines": [], "items": []}))
        return _Resp(json.dumps(data["uniques"].get(t) or {"core": data["core"], "lines": []}))
    return opener


DEMO_CHECKS = [
    "Item Class: Belts\nRarity: Unique\nHeadhunter\nHeavy Belt\n--------\nRequires: Level 60\n--------\nHas 2 Charm Slots",
    "Item Class: Stackable Currency\nRarity: Currency\nDivine Orb\n--------\nStack Size: 7/20",
    "Item Class: Socketable\nRarity: Currency\nGreater Glacial Rune\n--------\nStack Size: 3/10",
    "Item Class: Rings\nRarity: Rare\nGrim Band\nRuby Ring\n--------\nItem Level: 81",
    "Item Class: Amulets\nRarity: Unique\nJade Amulet\n--------\nUnidentified",
    "Item Class: Stackable Currency\nRarity: Currency\nOrb of Annulment\n--------\nStack Size: 12/20",
]


def add_demo_progress_snapshot(ctx, xml: str) -> None:
    """Demo only: an older snapshot of the DEMO build (3 levels lower, a few passives fewer, 4 days ago) so the
    Compare view's "how am I progressing" diff has something to show."""
    import re as _re
    from ..passives import Tree, parse_spec
    try:
        tree = Tree.from_scorer(ctx.trade.scorer.mod)
        spec = parse_spec(xml)
        drop: list = []
        for b in tree.removable_branches(spec):
            if len(drop) >= 6:
                break
            if not set(b) & set(drop) and not tree.orphans(spec, set(spec.alloc) - set(drop) - set(b)):
                drop += b
        nodes = ",".join(str(n) for n in sorted(spec.alloc - set(drop)))
        old = _re.sub(r'(<Spec [^>]*?nodes=")[^"]*"', lambda m: m.group(1) + nodes + '"', xml, count=1)
        old = _re.sub(r'(<Build [^>]*?level=")(\d+)"', lambda m: f'{m.group(1)}{max(1, int(m.group(2)) - 3)}"', old, count=1)
        prof = ctx.trade.profile()
        snap = ctx.trade.scorer.snapshot(prof) if prof is not None else {}
        snap = dict(snap, level=(snap.get("level") or spec.level) - 3)
        sid = ctx.storage.add_snapshot("pob", snap, None, [], note="demo: earlier", code=old)
        with ctx.storage._lock:
            ctx.storage.db.execute("UPDATE snapshots SET created_at=? WHERE id=?", (time.time() - 4 * 86400, sid))
            ctx.storage.db.commit()
    except Exception:            # the demo works without it
        pass


DEMO_CLAUDE_KEY = "sk-ant-demo-not-a-real-key-0000wxyz"


def build_demo_context(data_dir: Path, claude: bool = True):
    from ..assistant.keystore import MemoryKeyStore
    from ..demo.fake_anthropic import FakeAnthropic, demo_conversation
    scorer = ScorerAdapter()
    ctx = build_context(DemoTransport(parse_lines=scorer.mod_parser()), data_dir, demo=True, scorer=scorer,
                        ninja_fetcher=NinjaFetcher(demo_ninja_opener()),
                        intervals={"search": 1.0, "fetch": 0.5, "data": 0.5},
                        keystore=MemoryKeyStore(DEMO_CLAUDE_KEY if claude else None),
                        claude_opener=FakeAnthropic(demo_conversation))
    # Demo only: show the sample reference builds that ship with the scorer (scorer/refs).
    if scorer.mod is not None and getattr(scorer.mod, "__file__", None):
        scorer.configure_refs(Path(data_dir) / "refs", seed_from=Path(scorer.mod.__file__).resolve().parent / "refs")
    shell = DemoShell()
    ctx.shell, shell.ctx = shell, ctx
    ctx.prices.sleep = lambda s: None
    st = ctx.storage
    st.set_settings({"account_name": "YourAccount#1234"})
    ctx.trade.save_pob((DEMO / "build9.xml").read_text(encoding="utf-8"))
    add_demo_progress_snapshot(ctx, (DEMO / "build9.xml").read_text(encoding="utf-8"))
    ctx.trade.sync_character("account")                      # real sync code against mock account JSON
    st.set_settings({"last_synced": time.time() - 4 * 60})
    ctx.prices.refresh()
    ctx.prices.db.updated = time.time() - 7 * 60
    ctx.trade._apply_rates()                                  # live (mock) poe.ninja rates
    now = time.time()
    for i, text in enumerate(DEMO_CHECKS):
        ctx.prices.check_text(text)
    # spread history timestamps so it reads naturally
    with st._lock:
        rows = st.db.execute("SELECT id FROM price_checks ORDER BY id").fetchall()
        for k, r in enumerate(rows):
            st.db.execute("UPDATE price_checks SET created_at=? WHERE id=?", (now - (len(rows) - k) * 173, r["id"]))
        st.db.commit()
    # Demo only: two earlier saved chats so the Ask Claude chat list has something to show
    for i, (q, a) in enumerate((("Is my chaos res OK for tier 15 maps?", "Your chaos res is 0% (demo build)…"),
                                ("Which passives could I respec for more EHP?", "Measured in Path of Building (demo)…"))):
        ui = [{"role": "user", "parts": [{"type": "text", "text": q}]},
              {"role": "assistant", "parts": [{"type": "text", "text": a}]}]
        cid = st.save_chat(None, q, [{"role": "user", "content": q}, {"role": "assistant", "content": a}], ui,
                           "claude-sonnet-5-5")
        with st._lock:
            st.db.execute("UPDATE chats SET created_at=?, updated_at=? WHERE id=?",
                          (now - (2 - i) * 86400, now - (2 - i) * 86400 + 600, cid))
            st.db.commit()
    shell.restart_hotkey()
    return ctx


class Handler(BaseHTTPRequestHandler):
    api: Api = None
    web_root: Path = None

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ("/", ""):
            path = "/index.html"
        f = (self.web_root / path.lstrip("/")).resolve()
        if not str(f).startswith(str(self.web_root.resolve())) or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        self._send(200, f.read_bytes(), mimetypes.guess_type(str(f))[0] or "application/octet-stream")

    def do_POST(self):
        if self.path != "/api/call":
            return self._send(404, b"{}", "application/json")
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        res = self.api.call(req.get("method"), req.get("args") or {})
        self._send(200, json.dumps(res, default=str).encode(), "application/json")


def serve(port: int = 8765, data_dir: Path = None, block: bool = True):
    data_dir = Path(data_dir or tempfile.mkdtemp(prefix="tradefinder-demo-"))
    ctx = build_demo_context(data_dir)
    Handler.api = Api(ctx)
    Handler.web_root = paths.web_dir()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    if block:
        print(f"Demo UI on {url}  (mock data; Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    else:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, ctx, url
