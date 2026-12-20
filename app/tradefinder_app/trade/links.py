"""Prefilled trade-site links (DESIGN.md §2). Pure functions, no network."""
from __future__ import annotations

import base64
import copy
import gzip
import json
import urllib.parse
from typing import Any, Dict

SITE = "https://www.pathofexile.com"
REALM = "poe2"


def _base(league: str, realm: str = REALM) -> str:
    return f"{SITE}/trade2/search/{realm}/{urllib.parse.quote(league)}"


def link_q(body: Dict[str, Any], league: str, realm: str = REALM) -> str:
    """Format A (Exiled-Exchange-2): ?q=<url-encoded JSON of the full body {query, sort}>."""
    return f"{_base(league, realm)}?q={urllib.parse.quote(json.dumps(body, separators=(',', ':')))}"


def link_b64(query: Dict[str, Any], league: str, realm: str = REALM) -> str:
    """Format B (Path of Building PoE2): /<base64url(gzip(JSON of the query object only))>."""
    raw = gzip.compress(json.dumps(query, separators=(",", ":")).encode(), mtime=0)
    enc = base64.b64encode(raw).decode().replace("+", "-").replace("/", "_")
    return f"{_base(league, realm)}/{enc}"


def decode_b64_link(url: str) -> Dict[str, Any]:
    """Inverse of link_b64 (handy for round-trip tests and pasted PoB links)."""
    seg = url.rstrip("/").rsplit("/", 1)[-1]
    raw = base64.b64decode(seg.replace("-", "+").replace("_", "/") + "=" * (-len(seg) % 4))
    return json.loads(gzip.decompress(raw))


def search_link(body: Dict[str, Any], league: str, fmt: str = "q") -> str:
    return link_q(body, league) if fmt == "q" else link_b64(body["query"], league)


def listing_link(body: Dict[str, Any], league: str, seller_account: str | None, fmt: str = "q") -> str:
    """Same search narrowed to one seller (PoB2's trick: trade_filters.filters.account = {input: name}).

    🟡 The 'account' filter key comes from PoB2 code; not tested live. If it's ignored by the
    site, the user still lands on the full (price-sorted) search.
    """
    b = copy.deepcopy(body)
    if seller_account:
        tf = b["query"].setdefault("filters", {}).setdefault("trade_filters", {}).setdefault("filters", {})
        tf["account"] = {"input": seller_account}
    return search_link(b, league, fmt)
