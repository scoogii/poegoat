"""Regression tests for the v0.3.0 bug: Search failed - AttributeError("'dict' object has no attribute 'strip'").

Form: Ring, Rare/magic, Maximum Life + Chaos Resistance ticked with empty minimums, no price,
"all stats", instant buyout, wearable at my level. The live trade2 fetch put objects into mod arrays."""
import copy
import json
import logging
import tempfile
import unittest
from pathlib import Path

from helpers import DEMO, TradeSite, listings
from tradefinder_app import applog
from tradefinder_app.context import build_context
from tradefinder_app.trade.match import check_listing
from tradefinder_app.trade.modtext import mod_text, mod_texts
from tradefinder_app.trade.query import SearchRequest, build_query
from tradefinder_app.trade.transport import HttpResponse, WebviewFetchTransport
from tradefinder_app.ui.api import Api

FORM = {"slot": "ring", "rarity": "nonunique", "stats": [{"key": "life", "min": None}, {"key": "chaos_res", "min": None}],
        "max_price": None, "currency": None, "instant_only": True, "exclude_corrupted": False, "explicit_only": False,
        "match": "all", "count_min": 2, "max_req_level": 85}
BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


def odd_listings():
    """Real demo listings, with the kinds of objects the live API may send."""
    items = copy.deepcopy(listings())
    for i, it in enumerate(items):
        item = it["item"]
        item.setdefault("runeMods", []).append({"text": "+10% to Cold Resistance", "hash": "x"})
        item.setdefault("desecratedMods", []).append({"description": "+5% to Chaos Resistance"})
        item.setdefault("grantedSkills", []).append({"name": "Skill", "values": [["x", 0]]})
        if i == 0:
            item["explicitMods"] = list(item.get("explicitMods", [])) + [None, "", 42]
    return items


def ctx(transport):
    c = build_context(transport, Path(tempfile.mkdtemp(prefix="tf-robust-")), intervals={"search": 0, "fetch": 0, "data": 0})
    c.trade.save_pob(BUILD)
    return c


class ModTextTests(unittest.TestCase):
    def test_mod_text(self):
        self.assertEqual(mod_text("+5 to Strength"), "+5 to Strength")
        self.assertEqual(mod_text({"text": "+5 to Strength"}), "+5 to Strength")
        self.assertEqual(mod_text({"description": "x"}), "x")
        self.assertEqual(mod_text({"name": "y", "values": []}), "y")
        self.assertEqual(mod_text({}), "")
        self.assertEqual(mod_text(7), "7")
        self.assertEqual(mod_texts(["a", None, "", {"text": "b"}, {"foo": 1}]), ["a", "b"])
        self.assertEqual(mod_texts(None), [])
        self.assertEqual(mod_texts("solo"), ["solo"])


class SearchRegressionTests(unittest.TestCase):
    def test_exact_form_with_object_mods_succeeds(self):
        c = ctx(TradeSite(odd_listings()))
        r = c.trade.run_search(FORM)
        self.assertGreater(r["shown"], 0)
        self.assertEqual(r["unreadable"], 0)
        self.assertTrue(any(row["score"] is not None for row in r["rows"]))
        self.assertTrue(any("+10% to Cold Resistance (rune)" in m for row in r["rows"] for m in row["mods"]))
        c.storage.close()

    def test_job_path_reports_done_not_bug(self):
        c = ctx(TradeSite(odd_listings()))
        c.trade.run_async = False
        job = c.trade.start_search(FORM)
        st = c.trade.job_status(job["job_id"])
        self.assertEqual(st["state"], "done", st.get("error"))
        c.storage.close()

    def test_ticked_stats_with_empty_min_mean_has_stat(self):
        body = build_query(SearchRequest.from_dict(FORM))
        filters = body["query"]["stats"][0]["filters"]
        self.assertEqual([f["id"] for f in filters], ["pseudo.pseudo_total_life", "pseudo.pseudo_total_chaos_resistance"])
        self.assertTrue(all("value" not in f for f in filters))
        self.assertEqual(body["query"]["stats"][0]["type"], "and")
        c = ctx(TradeSite(listings()))
        parse = c.scorer.mod_parser()
        for l in odd_listings():
            check_listing(body, l, parse)            # no exception, with object mods too
        c.storage.close()

    def test_one_unreadable_listing_does_not_fail_the_search(self):
        items = odd_listings()
        items[1]["listing"] = "garbage"                  # e.g. a shape we don't know yet
        items[2]["item"]["name"] = {"weird": True}
        c = ctx(TradeSite(items))
        r = c.trade.run_search(FORM)
        self.assertEqual(r["unreadable"], 1)
        bad = [row for row in r["rows"] if row["listing_id"] == items[1]["id"]][0]
        self.assertIsNone(bad["score"])
        self.assertIn("couldn't read this listing", bad["reasons"][0])
        self.assertEqual(r["shown"], len(items))
        log = (applog.logs_dir() / "poegoat.log").read_text(encoding="utf-8")
        self.assertIn("could not read listing", log)
        self.assertIn("Traceback", log)
        c.storage.close()


class TransportCoercionTests(unittest.TestCase):
    def test_http_response_text_is_always_a_string(self):
        self.assertEqual(HttpResponse(200, {}, {"result": []}).text, '{"result": []}')
        self.assertEqual(HttpResponse(200, {}, [1]).json(), [1])
        self.assertEqual(HttpResponse("200", None, None).text, "")
        self.assertEqual(HttpResponse(200, {"X-A": 1}, 5).headers, {"x-a": "1"})

    def test_webview_transport_with_preparsed_body(self):
        class Win:
            def evaluate_js(self, script):
                if "fetch(" in script:
                    return "started"
                # pywebview parsed everything, body included
                return {"done": True, "status": 200, "headers": {"X-Rate-Limit-Ip": "1:1:1"}, "body": {"result": ["a"]}}
        r = WebviewFetchTransport(lambda: Win(), sleep=lambda s: None).request("GET", "/api/trade2/data/leagues")
        self.assertEqual(r.json(), {"result": ["a"]})
        self.assertEqual(r.headers["x-rate-limit-ip"], "1:1:1")


class LoggingTests(unittest.TestCase):
    def test_secrets_are_scrubbed(self):
        s = applog.scrub("cookie POESESSID=abc123; POETOKEN=eyJ.x x-api-key: sk-ant-api03-SECRETSECRET")
        for bad in ("abc123", "eyJ.x", "SECRETSECRET"):
            self.assertNotIn(bad, s)

    def test_debug_mode_saves_last_fetch_with_names_redacted(self):
        items = odd_listings()
        c = ctx(TradeSite(items))
        c.storage.set_settings({"debug_logging": True})
        c.trade.run_search(FORM)
        p = applog.logs_dir() / "last_fetch.json"
        self.assertTrue(p.is_file())
        text = p.read_text(encoding="utf-8")
        seller = items[0]["listing"]["account"]["name"]
        self.assertNotIn(seller, text)
        self.assertIn("<redacted>", text)
        self.assertIn(mod_text(items[0]["item"].get("baseType")), text)
        p.unlink()
        c.storage.set_settings({"debug_logging": False})
        c.trade.run_search({**FORM, "max_req_level": 84})
        self.assertFalse(p.is_file())
        c.storage.close()

    def test_unexpected_api_error_is_logged_and_diagnostics_are_safe(self):
        c = ctx(TradeSite(listings()))
        c.storage.set_settings({"account_name": "SecretAccount#4242", "character_name": "SecretChar"})
        api = Api(c)
        api._m_boom = lambda: (_ for _ in ()).throw(RuntimeError("kaboom sk-ant-api03-LEAKLEAKLEAK"))
        r = api.call("boom")
        self.assertEqual(r["kind"], "bug")
        self.assertNotIn("LEAKLEAKLEAK", r["trace"])
        log = (applog.logs_dir() / "poegoat.log").read_text(encoding="utf-8")
        self.assertIn("kaboom", log)
        self.assertNotIn("LEAKLEAKLEAK", log)
        d = api.call("diagnostics")["data"]
        self.assertIn("PoeGoat diagnostics", d)
        self.assertNotIn("SecretAccount", d)
        self.assertNotIn("SecretChar", d)
        c.storage.close()


if __name__ == "__main__":
    unittest.main()
