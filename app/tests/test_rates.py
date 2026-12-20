"""One currency-rates source: override > live poe.ninja > last live (cache) > defaults."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import helpers  # noqa: F401
from tradefinder_app.context import build_context
from tradefinder_app.rates import DEFAULTS, CurrencyRates
from tradefinder_app.storage import Storage
from tradefinder_app.service import Row, budget_in_ex
from tradefinder_app.trade.query import SearchRequest


def db(div=150.0, chaos=12.5, loaded=True, from_cache=False):
    return SimpleNamespace(loaded=loaded, ex_per_div=div, ex_per_chaos=chaos, updated=1000.0,
                           from_cache=from_cache, league="Conquerors of Wraeclast")


class RatesTests(unittest.TestCase):
    def setUp(self):
        self.st = Storage(":memory:")
        self.prices = SimpleNamespace(db=db())
        self.r = CurrencyRates(self.st.get_settings, self.st.set_settings, self.prices)

    def tearDown(self):
        self.st.close()

    def test_live_rates_are_used_and_remembered(self):
        g = self.r.get()
        self.assertEqual((g["divine"], g["chaos"], g["source"]), (150.0, 12.5, "poe.ninja"))
        self.assertEqual(self.st.get_settings()["last_rates"]["divine"], 150.0)

    def test_override_beats_live_rates(self):
        self.st.set_settings({"rates_override": True, "divine_to_ex": 99.0, "chaos_to_ex": 2.0})
        g = self.r.get()
        self.assertEqual((g["divine"], g["chaos"], g["source"]), (99.0, 2.0, "override"))
        self.assertEqual(g["auto"]["divine"], 150.0)
        self.st.set_settings({"rates_override": False})          # manual values only win while ticked
        self.assertEqual(self.r.get()["divine"], 150.0)

    def test_missing_live_rates_fall_back_to_cache_then_defaults(self):
        self.r.get()                                              # remembers 150 / 12.5
        self.prices.db = db(loaded=False)
        g = self.r.get()
        self.assertEqual((g["divine"], g["chaos"], g["source"]), (150.0, 12.5, "cache"))
        st2 = Storage(":memory:")
        fresh = CurrencyRates(st2.get_settings, lambda v: None, SimpleNamespace(db=db(0, 0)))
        g = fresh.get()
        st2.close()
        self.assertEqual((g["divine"], g["chaos"], g["source"]), (DEFAULTS["divine"], DEFAULTS["chaos"], "default"))

    def test_budget_filter_and_scorer_share_the_source(self):
        c = build_context(transport=None, data_dir=Path(tempfile.mkdtemp(prefix="tf-rates-")))
        c.prices.db = db(div=200.0, chaos=5.0)
        table = c.trade._rates()
        self.assertEqual(table, {"exalted": 1.0, "divine": 200.0, "chaos": 5.0})
        req = SearchRequest.from_dict({"slot": "ring", "max_price": 2, "currency": "divine"})
        self.assertEqual(budget_in_ex(req, table), 400.0)
        c.trade._apply_rates()
        self.assertEqual(c.scorer.price_in_ex(1, "divine", table), 200.0)
        cfg = getattr(c.scorer.mod, "CONFIG", {})
        self.assertEqual(cfg["currency_to_exalted"]["divine"], 200.0)
        c.storage.set_settings({"rates_override": True, "divine_to_ex": 120.0})
        self.assertEqual(c.trade._rates()["divine"], 120.0)
        c.storage.close()


if __name__ == "__main__":
    unittest.main()
