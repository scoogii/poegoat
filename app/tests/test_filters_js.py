"""Runs the Trade Finder filter-state tests (ui/web/filters.js) in node, and checks that the requests the
UI builds are ones Python accepts. Skipped when node isn't installed."""
import json
import shutil
import subprocess
import unittest

from helpers import APP
from tradefinder_app.trade.query import QueryError, SearchRequest, build_query

NODE = shutil.which("node")
TEST_JS = APP / "tests" / "js" / "filters.test.js"


@unittest.skipUnless(NODE, "node not installed")
class FiltersJsTests(unittest.TestCase):
    def run_node(self, *args):
        return subprocess.run([NODE, str(TEST_JS), *args], capture_output=True, text=True, timeout=60)

    def test_js_state_tests_pass(self):
        p = self.run_node()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("passed", p.stdout)

    def test_requests_from_the_ui_build_valid_queries(self):
        p = self.run_node("--requests")
        self.assertEqual(p.returncode, 0, p.stderr)
        reqs = json.loads(p.stdout)
        with self.assertRaises(QueryError):                 # cleared form: asks for a category / name / stat first
            build_query(SearchRequest.from_dict(reqs["empty"]))
        q = build_query(SearchRequest.from_dict(reqs["filled"]))["query"]
        self.assertEqual([g["type"] for g in q["stats"]], ["and", "count", "not"])
        self.assertEqual(q["stats"][0]["filters"][0]["value"], {"min": 117, "max": 200})
        self.assertEqual(len(q["stats"][1]["filters"]), 1)    # the unticked Strength row isn't sent
        self.assertEqual(q["filters"]["trade_filters"]["filters"]["price"], {"max": 60, "option": "divine"})
        self.assertEqual(q["filters"]["type_filters"]["filters"]["rarity"], {"option": "rare"})
        q = build_query(SearchRequest.from_dict(reqs["base"]))["query"]
        self.assertEqual(q["type"], "Amethyst Ring")


if __name__ == "__main__":
    unittest.main()
