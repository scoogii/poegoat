"""v0.4.5 "Best for my build": weighted-sum trade searches like Path of Building's "Find better item".

Query shape (weight group first, sort statgroup.0 desc, explicit/implicit ids only, complexity cap), weights
from the build (a ring, the weapon set 2 cannon), Ask Claude's search_trade sort=best, the demo trade mock,
the system prompt and the Path of Building calibration (fake engine; a real one when bundled)."""
import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app.assistant.chat import ChatSession
from tradefinder_app.assistant.claude_api import ClaudeClient
from tradefinder_app.assistant.keystore import MemoryKeyStore
from tradefinder_app.demo.fake_anthropic import FakeAnthropic, turn
from tradefinder_app.pob_engine import PobEngine, PobEngineError
from tradefinder_app.trade import weights as W
from tradefinder_app.trade.match import weighted_total
from tradefinder_app.trade.query import MAX_COMPLEXITY, QueryError, SearchRequest, build_query, estimate_complexity
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import build_demo_context

KEY = "sk-ant-api03-TESTKEY-abcdefghijklmnop-1234"
CANNON_REQ = {"slot": "crossbow", "target_slot": "Weapon 1 Swap", "base_type": "Trarthan Cannon", "sort": "best"}
CROSSBOW_ONLY_IDS = {"explicit.stat_1967051901", "explicit.stat_710476746"}     # extra bolt, reload speed


def demo_ctx():
    ctx = build_demo_context(Path(tempfile.mkdtemp(prefix="tf-best-")), claude=False)
    ctx.trade.transport._429 = False
    ctx.trade.transport.latency = 0
    ctx.pob.engine = NoEngine()                  # the scorer's weights unless a test sets an engine
    return ctx


def record_bodies(ctx):
    """Keep every search body the mock site receives."""
    tr, bodies = ctx.trade.transport, []
    orig = tr.request

    def request(method, path, body=None, cancel=None):
        if "/search/" in path:
            bodies.append(json.loads(json.dumps(body)))
        return orig(method, path, body, cancel)
    tr.request = request
    return bodies


class NoEngine:
    available = False
    version = None

    def missing(self):
        return "not bundled (test)"

    def status(self):
        return {"available": False}

    def stop(self):
        pass


class FakeEngine:
    """DPS from the mod lines added to the weapon: +0.25% per % phys, +1% per added phys, extra grenade 0
    (like PoB's single-projectile DPS), attack speed 0 (cooldown grenades). Counts calcs."""
    available = True
    version = "fake"

    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def missing(self):
        return None

    def status(self):
        return {"available": True}

    def stop(self):
        pass

    @staticmethod
    def build_key(xml):
        return "k"

    def calc_with_item(self, xml, slot, text, skill=None, weapon_set=None):
        if self.fail:
            raise PobEngineError("engine crashed (test)")
        self.calls.append((slot, skill, weapon_set))
        import re
        extra = text.split("\n")[-1]
        dps = 1000.0
        if (m := re.match(r"(\d+)% increased Physical Damage$", extra)) and "Explosive" not in extra:
            dps *= 1 + 0.0025 * float(m.group(1))
        elif (m := re.match(r"Adds (\d+) to (\d+) Physical Damage$", extra)):
            dps *= 1 + 0.01 * (int(m.group(1)) + int(m.group(2))) / 2
        elif (m := re.match(r"Grenades have (\d+)% chance", extra)):
            dps *= 1 + float(m.group(1)) / 100
        elif (m := re.match(r"\+(\d+) to Level of all Projectile Skills", extra)):
            dps *= 1 + 0.1 * float(m.group(1))
        return {"output": {"CombinedDPS": dps}, "main_skill": {}, "warnings": []}


class QueryShape(unittest.TestCase):
    def req(self, **kw):
        d = {"slot": "ring", "sort": "best", "weights": {"life": 2.0, "chaos_res": 1.0},
             "stats": [{"key": "fire_res", "min": 20}], **kw}
        return SearchRequest.from_dict(d)

    def test_weight_group_first_and_statgroup_sort(self):
        body = build_query(self.req(weight_min=150))
        g0, g1 = body["query"]["stats"]
        self.assertEqual(body["sort"], {"statgroup.0": "desc"})          # PoB TradeQuery.lua
        self.assertEqual(g0["type"], "weight")
        self.assertEqual(g0["value"], {"min": 150})
        self.assertEqual(g1, {"type": "and", "filters": [{"id": "pseudo.pseudo_total_fire_resistance",
                                                           "value": {"min": 20}}]})
        ids = [f["id"] for f in g0["filters"]]
        self.assertEqual(ids[:2], ["explicit.stat_3299347043", "implicit.stat_3299347043"])   # life first (2.0)
        self.assertFalse(any(i.startswith("pseudo.") for i in ids))      # never pseudo totals (runes count there)
        self.assertEqual(g0["filters"][0]["value"], {"weight": W.per_unit("life", 2.0)})
        self.assertAlmostEqual(W.per_unit("life", 2.0), 2.0)              # 100 life is the typical roll
        self.assertAlmostEqual(W.per_unit("chaos_res", 1.0), 5.0)         # per 1% chaos res (typical 20)

    def test_cheapest_and_unweighted_keep_price_sort(self):
        self.assertEqual(build_query(self.req(sort="cheapest"))["sort"], {"price": "asc"})
        body = build_query(SearchRequest.from_dict({"slot": "ring", "sort": "best", "stats": [{"key": "life", "min": 9}]}))
        self.assertEqual(body["sort"], {"price": "asc"})                 # no weights: nothing to sort by
        self.assertEqual([g["type"] for g in body["query"]["stats"]], ["and"])

    def test_complexity_cap_drops_the_least_important(self):
        weights = {k: 5.0 - i * 0.1 for i, k in enumerate(W.WEIGHT_IDS)}
        stats = [{"key": k, "min": 1} for k in ("life", "fire_res", "cold_res", "lightning_res", "chaos_res",
                                                 "str", "dex", "int", "mana", "spirit")]
        body = build_query(SearchRequest.from_dict({"slot": "amulet", "sort": "best", "weights": weights,
                                                    "stats": stats, "max_price": 50, "min_item_level": 80}))
        self.assertLessEqual(estimate_complexity(body), MAX_COMPLEXITY - W.COMPLEXITY_HEADROOM)
        g0 = body["query"]["stats"][0]
        self.assertGreater(len(g0["filters"]), 0)
        self.assertEqual(g0["filters"][0]["id"], W.WEIGHT_IDS[max(weights, key=weights.get)][0])
        # without the cap the top 12 stats would be ~20 filters: the baseline 54 + 4 each
        n = len(SearchRequest.from_dict({"slot": "amulet", "weights": weights}).weights)
        self.assertEqual(n, len(W.WEIGHT_IDS))
        self.assertLessEqual(len({f["id"].split("_")[-1] for f in g0["filters"]}), W.MAX_WEIGHTED_STATS)
        self.assertEqual(estimate_complexity({"query": {"stats": [{"type": "weight", "filters": []}], "filters": {}}}),
                         W.WEIGHT_GROUP_BASE)

    def test_validation_and_round_trip(self):
        with self.assertRaises(QueryError):
            build_query(self.req(weights={"not_a_stat": 1}))
        with self.assertRaises(QueryError):
            build_query(self.req(weights={"life": -1}))
        with self.assertRaises(QueryError):
            build_query(self.req(sort="sideways"))
        r = self.req()
        back = SearchRequest.from_dict(r.to_dict())
        self.assertEqual([(w.key, w.weight) for w in back.weights], [("life", 2.0), ("chaos_res", 1.0)])
        self.assertEqual(SearchRequest.from_dict({"slot": "ring", "sort": "price"}).sort, "cheapest")

    def test_local_weapon_ids_and_body_spirit(self):
        body = build_query(SearchRequest.from_dict({"slot": "crossbow", "sort": "best",
                                                    "weights": {"phys_local": 2, "added_fire_attacks": 1}}))
        ids = [f["id"] for f in body["query"]["stats"][0]["filters"]]
        self.assertEqual(ids, ["explicit.stat_1509134228", "explicit.stat_709508406"])   # added fire is local here
        body = build_query(SearchRequest.from_dict({"slot": "body", "sort": "best", "weights": {"spirit": 1}}))
        self.assertEqual(body["query"]["stats"][0]["filters"][0]["id"], "explicit.stat_2704225257")


class BuildWeights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = demo_ctx()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()

    def test_ring_is_defensive(self):
        t = self.ctx.trade
        req = SearchRequest.from_dict({"slot": "ring", "target_slot": "Ring 2", "sort": "best", "keep_caps": True})
        t.keep_caps(req)
        q, info = t.best_weights(req)
        w = {x["key"]: x["weight"] for x in info["weights"]}
        self.assertTrue(info["active"])
        self.assertEqual(info["source"], "scorer")
        self.assertEqual(info["slot"], "Ring 2")
        self.assertEqual(max(w, key=w.get), "life")
        self.assertGreater(w["chaos_res"], 1.0)                 # the demo build is at 0% chaos res
        self.assertLess(w["cold_res"], w["chaos_res"])          # cold/lightning are minimum filters, more is overcap
        self.assertIn("minimum filter", info["why"]["cold_res"])
        self.assertFalse(set(w) & set(W.WEAPON_DAMAGE_KEYS))     # no weapon stats on a ring
        self.assertAlmostEqual(sum(w.values()) / len(w), 1.0, delta=0.05)   # readable scale: mean 1
        self.assertTrue(info["text"].startswith("Optimising for: Life ×"))
        self.assertGreater(info["min"], 0)                       # half of the current ring's total
        self.assertTrue(info["auto_min"])
        body = build_query(q)
        self.assertEqual(body["sort"], {"statgroup.0": "desc"})
        self.assertEqual([g["type"] for g in body["query"]["stats"]], ["weight", "and"])

    def test_swap_cannon_weights_grenades_and_phys(self):
        q, info = self.ctx.trade.best_weights(SearchRequest.from_dict(CANNON_REQ))
        w = {x["key"]: x["weight"] for x in info["weights"]}
        self.assertEqual(info["slot"], "Weapon 1 Swap")
        self.assertEqual(info["current"], "Redemption (Trarthan Cannon)")
        top4 = sorted(w, key=w.get, reverse=True)[:4]
        self.assertIn("phys_local", top4)                        # Oil Grenade converts phys to fire
        for k in ("grenade_proj", "grenade_twice", "grenade_cdr", "proj_levels"):
            self.assertGreater(w.get(k, 0), 0.3, k)
        self.assertFalse({"life", "fire_res", "chaos_res"} & set(w))     # a weapon search is about damage
        self.assertLess(w.get("str", 0), w["phys_local"] / 3)           # the small Str gap doesn't dominate
        ids = {f["id"] for f in build_query(q)["query"]["stats"][0]["filters"]}
        self.assertFalse(ids & CROSSBOW_ONLY_IDS)                        # nothing crossbow-only
        self.assertTrue(any("Oil Grenade converts physical" in n for n in info["notes"]))

    def test_unscored_cannon_is_not_penalised_for_crossbow_mods(self):
        """A cannon listing is compared with the Redemption, not the crossbow (no ele-dmg-with-attacks loss)."""
        t = self.ctx.trade
        listing = {"id": "c1", "item": {"baseType": "Trarthan Cannon", "typeLine": "Trarthan Cannon", "rarity": "Rare",
                                        "name": "Doom Bellow", "frameType": 2,
                                        "explicitMods": ["170% increased Physical Damage",
                                                         "Grenade Skills Fire an additional Projectile"]},
                   "listing": {"price": {"amount": 30, "currency": "exalted"}}}
        sr = t.scorer.score_listing(t.profile(), listing, "Weapon 1 Swap")
        self.assertEqual(sr.slot, "Weapon 1 Swap")
        self.assertFalse(any("ele dmg w/ attacks" in r for r in sr.reasons))

    def test_your_weights_go_on_top_and_zero_drops(self):
        q, info = self.ctx.trade.best_weights(SearchRequest.from_dict(
            {**CANNON_REQ, "weights": {"grenade_cdr": 3.0, "str": 0, "attack_speed_local": 1.5}}))
        w = {x["key"]: x["weight"] for x in info["weights"]}
        self.assertEqual(w["grenade_cdr"], 3.0)
        self.assertNotIn("str", w)
        self.assertEqual(w["attack_speed_local"], 1.5)
        self.assertIn("with your changes", info["source_label"])
        _, manual = self.ctx.trade.best_weights(SearchRequest.from_dict(
            {"slot": "ring", "sort": "best", "weights_auto": False, "weights": {"life": 1}}))
        self.assertEqual((manual["source"], [x["key"] for x in manual["weights"]]), ("manual", ["life"]))

    def test_no_weights_falls_back_to_price(self):
        q, info = self.ctx.trade.best_weights(SearchRequest.from_dict({"slot": "any", "sort": "best", "name": "X"}))
        self.assertFalse(info["active"])
        self.assertEqual(q.sort, "cheapest")
        self.assertIn("Sorted by price", info["note"])


class DemoMockAndService(unittest.TestCase):
    def test_mock_sorts_by_weighted_total_and_applies_the_minimum(self):
        ctx = demo_ctx()
        tr = ctx.trade.transport
        body = build_query(SearchRequest.from_dict({"slot": "ring", "sort": "best", "weights": {"life": 1.0}}))
        ids = json.loads(tr.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        lives = [weighted_total(body, tr.by_id[i], tr.parse_lines) for i in ids]
        self.assertEqual(lives, sorted(lives, reverse=True))
        self.assertEqual(lives[0], 158.0)                        # Viper Coil: +158 life, the most of the demo rings
        body["query"]["stats"][0]["value"]["min"] = 130
        ids2 = json.loads(tr.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        self.assertTrue(ids2 and len(ids2) < len(ids))
        self.assertTrue(all(weighted_total(body, tr.by_id[i], tr.parse_lines) >= 130 for i in ids2))
        ctx.close()

    def test_search_reports_weights_and_retries_without_an_unreachable_minimum(self):
        ctx = demo_ctx()
        bodies = record_bodies(ctx)
        real = ctx.trade.best_weights

        def huge_min(req):                                       # as if your current ring were out of reach
            q, info = real(req)
            q.weight_min = info["min"] = 1e9
            return q, info
        ctx.trade.best_weights = huge_min
        res = ctx.trade.run_search({"slot": "ring", "target_slot": "Ring 2", "sort": "best", "keep_caps": False})
        self.assertEqual(len(bodies), 2)                         # nothing reached it: one more search, no minimum
        self.assertEqual(bodies[0]["query"]["stats"][0]["value"], {"min": 1e9})
        self.assertEqual(bodies[1]["query"]["stats"][0]["value"], {"min": 0})
        self.assertEqual(res["sort"], "best")
        self.assertGreater(res["total"], 0)
        self.assertIn("best below that", res["weights"]["note"])
        self.assertIn('"statgroup.0"', json.dumps(res["query"]["sort"]))
        self.assertIn("best for build", ctx.trade.recent_searches()[0]["label"])
        ctx.close()


def claude(handler):
    ctx = demo_ctx()
    fake = FakeAnthropic(handler)
    ctx.keys = MemoryKeyStore(KEY)
    ctx.claude = ChatSession(ctx, ClaudeClient(ctx.keys.get, opener=fake), ctx.keys.get, run_async=False,
                             today=lambda: "2026-12-22")
    return ctx, fake


class AskClaudeBest(unittest.TestCase):
    def test_system_prompt_and_tool_say_best(self):
        ctx, _ = claude(lambda b, n: turn("hi"))
        sp = ctx.claude.system_prompt()
        self.assertIn('sort="best"', sp)
        self.assertIn("Never recommend from a cheapest-first list", sp)
        self.assertIn("pob_compare_item before recommending", sp)
        props = next(t for t in ctx.claude.tools.definitions() if t["name"] == "search_trade")["input_schema"]["properties"]
        self.assertEqual(props["sort"]["enum"], ["best", "cheapest"])
        self.assertIn("weights", props)
        ctx.close()

    def test_search_trade_best_by_default(self):
        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "b", "name": "search_trade",
                                    "input": {"slot": "ring", "target_slot": "Ring 2", "max_price_ex": 100,
                                              "weights": {"chaos_res": 3}}}])
            return turn("ok")
        ctx, fake = claude(handler)
        bodies = record_bodies(ctx)
        Api(ctx).call("chat_send", {"text": "best ring for 100 ex"})
        out = json.loads(fake.requests[1]["body"]["messages"][-1]["content"][0]["content"])
        self.assertEqual(bodies[0]["sort"], {"statgroup.0": "desc"})
        self.assertEqual(bodies[0]["query"]["stats"][0]["type"], "weight")
        self.assertIn("and", [g["type"] for g in bodies[0]["query"]["stats"]])     # keep res capped by default
        self.assertEqual(out["sort"], "best")
        ws = {x["stat"]: x["weight"] for x in out["weights"]["weights"]}
        self.assertEqual(ws["chaos_res"], 3)                     # Claude's weight on top of the build's
        self.assertIn("life", ws)
        self.assertEqual(out["weights"]["for_slot"], "Ring 2")
        self.assertTrue(out["results"])
        fetches = [p for m, p in ctx.trade.transport.calls if "/fetch/" in p]
        self.assertEqual(len(fetches), 1)                        # the mock has < 10 matches: one fetch call
        tool = [p for p in ctx.claude.poll()["messages"][-1]["parts"] if p["type"] == "tool"][0]
        self.assertTrue(tool["card"]["weights"].startswith("Optimising for:"))
        self.assertIn("best for your build", tool["card"]["title"])
        ctx.close()

    def test_best_fetches_twenty_in_two_batches(self):
        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "b", "name": "search_trade", "input": {"slot": "ring", "keep_res_capped": False,
                                                                                 "weights": {"life": 1},
                                                                                 "top_n": 8}}])
            return turn("ok")
        ctx, fake = claude(handler)
        ctx.trade.transport.add_extra_listings()
        ctx.trade.best_weights = lambda req, _f=ctx.trade.best_weights: _no_min(_f(req))
        Api(ctx).call("chat_send", {"text": "rings"})
        out = json.loads(fake.requests[1]["body"]["messages"][-1]["content"][0]["content"])
        fetches = [p for m, p in ctx.trade.transport.calls if "/fetch/" in p]
        self.assertEqual(len(fetches), 2)
        self.assertEqual(out["scored"], 20)
        self.assertEqual(len(out["results"]), 8)
        ctx.close()

    def test_cheapest_when_asked(self):
        def handler(body, n):
            if n == 1:
                return turn(tools=[{"id": "c", "name": "search_trade", "input": {"slot": "ring", "sort": "cheapest",
                                                                                 "stats": {"life": 60}}}])
            return turn("ok")
        ctx, fake = claude(handler)
        bodies = record_bodies(ctx)
        Api(ctx).call("chat_send", {"text": "cheapest ring with 60 life"})
        out = json.loads(fake.requests[1]["body"]["messages"][-1]["content"][0]["content"])
        self.assertEqual(bodies[0]["sort"], {"price": "asc"})
        self.assertEqual(out["sort"], "cheapest")
        self.assertNotIn("weights", out)
        ctx.close()


def _no_min(pair):
    q, info = pair
    if info and info.get("active"):
        q.weight_min, info["min"], info["auto_min"] = None, None, False
    return q, info


class PobCalibration(unittest.TestCase):
    def test_fake_engine_weights_and_cache(self):
        ctx = demo_ctx()
        eng = ctx.pob.engine = FakeEngine()
        q, info = ctx.trade.best_weights(SearchRequest.from_dict(CANNON_REQ))
        w = {x["key"]: x["weight"] for x in info["weights"]}
        self.assertEqual(info["source"], "pob")
        self.assertEqual(info["source_label"], "Path of Building")
        self.assertNotIn("attack_speed_local", w)                # PoB: no DPS change -> not searched for
        self.assertNotIn("crit_local", w)
        self.assertIn("grenade_proj", w)                         # PoB can't see extra grenades: scorer weight kept
        self.assertIn("one grenade", info["why"]["grenade_proj"])
        self.assertIn("DPS in Path of Building", info["why"]["phys_local"])
        # fake DPS: +150% phys = +37.5%, +25 added phys = +25%, 20% twice = +20%, +2 proj levels = +20%
        self.assertAlmostEqual(w["phys_local"] / w["added_phys_local"], 37.5 / 25.0, delta=0.05)
        self.assertTrue(all(c[0] == "Weapon 1 Swap" and c[2] == 2 for c in eng.calls))
        self.assertIn("Oil Grenade", {c[1] for c in eng.calls})
        n = len(eng.calls)
        ctx.trade.best_weights(SearchRequest.from_dict(CANNON_REQ))
        self.assertEqual(len(eng.calls), n)                      # cached per build
        ctx.close()

    def test_engine_failure_falls_back_to_the_scorer(self):
        ctx = demo_ctx()
        ctx.pob.engine = FakeEngine(fail=True)
        q, info = ctx.trade.best_weights(SearchRequest.from_dict(CANNON_REQ))
        self.assertEqual(info["source"], "scorer")
        self.assertEqual(info["source_label"], "PoeGoat's scorer")
        self.assertIn("phys_local", {x["key"] for x in info["weights"]})
        ctx.close()

    def test_rings_never_run_pob(self):
        ctx = demo_ctx()
        eng = ctx.pob.engine = FakeEngine()
        _, info = ctx.trade.best_weights(SearchRequest.from_dict({"slot": "ring", "sort": "best"}))
        self.assertEqual((info["source"], eng.calls), ("scorer", []))
        ctx.close()


def _real_engine():
    e = PobEngine()
    return e if e.available else None


@unittest.skipUnless(_real_engine(), "no LuaJIT + Path of Building here (set POEGOAT_POB_DIR / POEGOAT_LUAJIT)")
class RealPobCalibration(unittest.TestCase):
    def test_swap_cannon_weights_from_real_pob(self):
        ctx = demo_ctx()
        ctx.pob.engine = _real_engine()
        try:
            _, info = ctx.trade.best_weights(SearchRequest.from_dict(CANNON_REQ))
        finally:
            ctx.pob.engine.stop()
            ctx.close()
        w = {x["key"]: x["weight"] for x in info["weights"]}
        self.assertEqual(info["source"], "pob")
        self.assertGreater(w["phys_local"], 1.0)
        self.assertNotIn("attack_speed_local", w)                # Oil Grenade's DPS doesn't change with it
        self.assertIn("grenade_twice", w)


if __name__ == "__main__":
    unittest.main()
