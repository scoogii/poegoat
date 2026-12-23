"""v0.4.6 passive tree: tree data, connectivity, path finding, clusters, build_diff, respec simulator (fake and
real Path of Building), suggest_respec, snapshots with builds, and the Ask Claude tree tools."""
import json
import re
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app.builddiff import build_diff, mod_diff
from tradefinder_app.passives import Spec, Tree, TreeError, parse_spec, refund_cost
from tradefinder_app.pob_engine import PobEngine
from tradefinder_app.scoring.adapter import ScorerAdapter
from tradefinder_app.storage import Storage

FIX = Path(__file__).with_name("fixtures")
MINE = (FIX / "gemling_l87.xml").read_text(encoding="utf-8")         # sanitized: no account/character data
REF = (FIX / "gemling_l96_reference.xml").read_text(encoding="utf-8")
MOD = ScorerAdapter().mod
TREE = Tree.from_scorer(MOD)
ARMOUR_CLUSTER = ["Heavy Armour", "Made to Last", "Tempered Defences"]


def named(spec, name):
    return next(n for n in spec.alloc if TREE.name(n) == name)


class TreeData(unittest.TestCase):
    def test_tree_loads_with_graph(self):
        self.assertGreater(len(TREE.nodes), 4000)
        self.assertGreater(len(TREE.adj), 4000)
        self.assertEqual(TREE.class_starts["Mercenary"], TREE.class_starts["Duelist"])       # shared start
        self.assertIn("Gemling Legionnaire", TREE.asc_starts)
        self.assertEqual(TREE.kind(TREE.class_starts["Mercenary"]), "C")
        for a, links in list(TREE.adj.items())[:500]:                                          # undirected
            for b in links:
                self.assertIn(a, TREE.adj[b])
        hv = TREE.find("Heavy Armour")
        self.assertEqual(len(hv), 1)
        self.assertEqual(TREE.kind(hv[0]), "N")
        self.assertTrue(TREE.stats(hv[0]))
        self.assertGreater(len(TREE.find("Armour")), 5)          # many smalls share a name

    def test_tree_json_is_bundled_and_sane(self):
        spec = (helpers.APP / "poegoat.spec").read_text(encoding="utf-8")
        self.assertIn("tree_nodes.json", spec)
        self.assertIn("tree_nodes.json", (helpers.APP.parent / "installer" / "check_bundle.py").read_text())
        size = (helpers.APP.parent / "scorer" / "tree_nodes.json").stat().st_size
        self.assertLess(size, 1_500_000)
        d = json.loads((helpers.APP.parent / "scorer" / "tree_nodes.json").read_text(encoding="utf-8"))
        self.assertIn("graph", d)
        self.assertIn("0.27.0", d["_source"])

    def test_missing_graph_is_a_clear_error(self):
        with self.assertRaises(TreeError):
            Tree({"1": ["x", "s", "", []]}, {})


class SpecAndPoints(unittest.TestCase):
    def test_points_match_path_of_building(self):
        me, ref = parse_spec(MINE), parse_spec(REF)
        self.assertEqual((me.cls, me.ascendancy, me.level), ("Mercenary", "Gemling Legionnaire", 87))
        p = TREE.points(me)
        self.assertEqual((p["used"], p["available"], p["unspent"]), (110, 110, 0))      # PoB: 110 / 110
        self.assertEqual(p["ascendancy"], 6)
        r = TREE.points(ref)
        self.assertEqual(r["weapon_set"], {1: 24, 2: 24})
        self.assertEqual((r["used"], r["available"]), (119, 119))                   # set nodes paid once
        self.assertEqual(r["ascendancy"], 8)
        self.assertEqual(len(ref.sockets), 3)
        self.assertTrue(any(v == "int" for v in me.attr.values()))

    def test_exported_trees_are_connected(self):
        for xml in (MINE, REF):
            self.assertEqual(TREE.orphans(parse_spec(xml)), set())

    def test_character_sheet_passives(self):
        sh = MOD.character_sheet(REF, "passives")["passives"]
        self.assertEqual(sh["points"]["used"], 119)
        self.assertEqual(sh["points"]["weapon_set"], {1: 24, 2: 24})
        names = {x["name"]: x["count"] for x in sh["small_by_name"]}
        self.assertGreaterEqual(names.get("Armour", 0), 3)
        self.assertTrue(any(k.startswith("+5 ") for k in names))           # attribute picks by attribute
        self.assertEqual(len(sh["jewels"]), 3)
        self.assertTrue(all("socket_id" in j for j in sh["jewels"]))
        txt = MOD.character_sheet_text(MOD.character_sheet(REF, "passives"), "passives")
        self.assertIn("points used 119/119", txt)
        self.assertIn("Armour ×", txt)
        # the class start is not counted as a small passive any more
        self.assertNotIn("DUELIST", txt)


class Connectivity(unittest.TestCase):
    def setUp(self):
        self.me = parse_spec(MINE)

    def test_path_to_notables(self):
        hv = TREE.find("Heavy Armour")[0]
        p = TREE.path_to(self.me, hv)
        self.assertEqual(p[-1], hv)
        self.assertEqual(TREE.path_cost(p), 3)
        self.assertTrue(all(n not in self.me.alloc for n in p))
        # the path is connected: first node touches the tree, each next touches the previous
        self.assertTrue(any(o in self.me.alloc for o in TREE.adj[p[0]]))
        for a, b in zip(p, p[1:]):
            self.assertIn(b, TREE.adj[a])
        self.assertEqual(TREE.path_to(self.me, named(self.me, "Searing Heat")), [])
        other_asc = next(n for n, v in TREE.nodes.items() if v[2] == "Deadeye" and v[1] == "A")
        self.assertIsNone(TREE.path_to(self.me, other_asc))

    def test_validate_add_remove_orphans_points(self):
        hv = TREE.find("Heavy Armour")[0]
        v = TREE.validate(self.me, [hv], [])
        self.assertFalse(v["ok"])
        self.assertIn(hv, v["unconnected"])
        add, notes = TREE.with_paths(self.me, [hv])
        self.assertEqual(notes, [])
        v = TREE.validate(self.me, add, [])
        self.assertFalse(v["ok"])                              # 3 more points than the build has
        self.assertTrue(any("needs 113 points" in e for e in v["errors"]))
        branch = next(b for b in TREE.removable_branches(self.me) if len(b) >= 3)
        v = TREE.validate(self.me, add, branch)
        self.assertTrue(v["ok"], v["errors"])
        self.assertEqual(v["refunded_points"], len(branch))
        self.assertIn("gold", v["refund_cost"]["text"])
        # refunding a node in the middle of the tree disconnects what hangs on it
        mid = branch[-1]
        hub = next(o for o in TREE.adj[mid] if o in self.me.alloc and o not in branch)
        v = TREE.validate(self.me, [], [hub])
        if v["orphans"]:
            self.assertFalse(v["ok"])
            self.assertTrue(any("disconnect" in e for e in v["errors"]))

    def test_removable_branches_never_orphan(self):
        br = TREE.removable_branches(self.me)
        self.assertGreater(len(br), 10)
        for b in br:
            self.assertEqual(TREE.orphans(self.me, set(self.me.alloc) - set(b)), set(), [TREE.name(n) for n in b])
            self.assertTrue(all(not TREE.asc(n) for n in b))

    def test_resolve_names(self):
        nid, notes = TREE.resolve(self.me, "Tempered Defences")
        self.assertEqual(TREE.name(nid), "Tempered Defences")
        nid, notes = TREE.resolve(self.me, "armour", want_allocated=False)       # ambiguous: nearest
        self.assertEqual(TREE.name(nid), "Armour")
        self.assertTrue(notes and "nearest" in notes[0])
        self.assertEqual(TREE.path_cost(TREE.path_to(self.me, nid)), 1)
        with self.assertRaises(TreeError):
            TREE.resolve(self.me, "Heavy Armour", want_allocated=True)          # not allocated
        with self.assertRaises(TreeError):
            TREE.resolve(self.me, "No Such Passive")
        self.assertEqual(TREE.resolve(self.me, str(named(self.me, "Searing Heat")))[0], named(self.me, "Searing Heat"))

    def test_clusters_and_areas(self):
        ref = parse_spec(REF)
        only = {n for n in ref.alloc - self.me.alloc if not TREE.asc(n) and TREE.kind(n) != "C"}
        cl = TREE.clusters(only, ref)
        names = [c["name"] for c in cl]
        self.assertTrue(any("Heavy Armour" in n for n in names), names)
        self.assertTrue(any("Tempered Defences" in n for n in names), names)
        self.assertEqual(sum(c["points"] for c in cl), TREE.path_cost(only))
        areas = TREE.areas(self.me)
        self.assertEqual(sum(a["points"] for a in areas), TREE.points(self.me)["used"])
        self.assertTrue(any("Cluster Bombs" in a["name"] for a in areas))


class BuildDiff(unittest.TestCase):
    def test_diff_tree_gear_skills_stats(self):
        d = build_diff(MINE, REF, MOD, TREE, labels=("You", "Reference"))
        t = d["tree"]
        self.assertEqual(t["points_a"]["used"], 110)
        self.assertEqual(t["only_b_points"], 39)
        self.assertTrue(any("Heavy Armour" in c["name"] for c in t["only_b"]))
        self.assertTrue(any("Danger Close" in c["name"] for c in t["only_a"]))
        self.assertEqual(t["only_a_points"] + t["shared_points"], 110)
        self.assertIn("Gem Studded", d["ascendancy"]["only_b"])
        gear = {g["slot"]: g for g in d["gear"]}
        self.assertEqual(gear["Weapon 1"]["a"], "Gloom Core (Engraved Crossbow)")
        self.assertEqual(gear["Weapon 1"]["b"], "Redemption (Trarthan Cannon)")
        self.assertTrue(gear["Weapon 1"]["mods"])
        helm = gear["Helmet"]["mods"]
        self.assertTrue(any(m["a"] and m["b"] and "maximum Life" in m["a"] for m in helm))
        sk = d["skills"]
        self.assertIn("Oil Grenade", [c["skill"] for c in sk["changed"]] + sk["same"])
        st = {x["stat"]: x for x in d["stats"]}
        self.assertGreater(st["Armour"]["delta"], 0)
        self.assertEqual(st["Armour"]["delta"], round(st["Armour"]["b"] - st["Armour"]["a"], 2))
        self.assertTrue(st["TotalEHP"]["key"])
        txt = d["text"]
        for s in ("PASSIVE TREE", "Only Reference has", "GEAR", "SKILLS", "STATS", "Heavy Armour"):
            self.assertIn(s, txt)

    def test_mod_diff(self):
        out = mod_diff(["+80 to maximum Life", "+20% to Fire Resistance", "Adds 1 to 2 Fire Damage"],
                       ["+120 to maximum Life", "+20% to Fire Resistance", "+15% to Cold Resistance"])
        self.assertEqual(out[0]["delta"], 40)
        kinds = {(m["a"] is None, m["b"] is None) for m in out}
        self.assertEqual(kinds, {(False, False), (True, False), (False, True)})
        self.assertFalse(any(m["a"] == "+20% to Fire Resistance" for m in out))      # same roll: not a difference

    def test_same_build_has_no_differences(self):
        d = build_diff(MINE, MINE, MOD, TREE)
        self.assertEqual(d["tree"]["only_a"], [])
        self.assertTrue(all(g["same"] for g in d["gear"]))
        self.assertFalse(any(x.get("delta") for x in d["stats"]))


class SnapshotsKeepTheBuild(unittest.TestCase):
    def test_snapshot_code_and_migration(self):
        d = Path(tempfile.mkdtemp())
        db = d / "x.sqlite3"
        import sqlite3
        c = sqlite3.connect(str(db))          # a v0.4.5 database: snapshots without a code column
        c.executescript("CREATE TABLE snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, "
                        "source TEXT NOT NULL, character TEXT, level INTEGER, class TEXT, ascendancy TEXT, "
                        "archetype TEXT, stats_json TEXT, items_json TEXT, needs_json TEXT, note TEXT);"
                        "INSERT INTO snapshots(created_at, source, level) VALUES (1, 'pob', 80);")
        c.commit()
        c.close()
        st = Storage(db)
        sid = st.add_snapshot("pob", {"level": 87}, code="CODE")
        snaps = {s["id"]: s for s in st.snapshots()}
        self.assertFalse(snaps[1]["has_code"])
        self.assertTrue(snaps[sid]["has_code"])
        self.assertEqual(st.snapshot(sid)["code"], "CODE")
        self.assertIsNone(st.snapshot(999))
        st.close()


# ---------------------------------------------------------------------------------------- service + tools
def tree_ctx(engine=None):
    from tradefinder_app.ui.demo_server import build_demo_context
    ctx = build_demo_context(Path(tempfile.mkdtemp(prefix="tf-tree-")), claude=False)
    ctx.trade.save_pob(MINE)
    ctx.trade.storage.set_settings({"last_sync_source": "pob", "account_items": None})
    ctx.trade._profile = None
    if engine is not None:
        ctx.pob.engine = engine
    return ctx


class ServiceWithFakeEngine(unittest.TestCase):
    def setUp(self):
        from test_pob_engine import fake_engine
        self.ctx = tree_ctx(fake_engine())

    def tearDown(self):
        self.ctx.pob.engine.stop()
        self.ctx.close()

    def run_tool(self, name, args):
        from tradefinder_app.assistant.tools import ToolRunner
        res, err, card = ToolRunner(self.ctx).run(name, args)
        return json.loads(res), err, card

    def test_damage_skills_use_their_weapon_set(self):
        sk = dict(self.ctx.tree.damage_skills(MINE))
        self.assertEqual(sk["Incendiary Shot"], 1)
        self.assertEqual(sk["Oil Grenade"], 2)              # the Redemption set

    def test_get_tree_tool(self):
        r, err, _ = self.run_tool("get_tree", {})
        self.assertFalse(err, r)
        self.assertIn("110/110 points used", r["tree"])
        self.assertIn("Cluster Bombs", r["tree"])
        self.assertIn("Implanted Gems", r["tree"])

    def test_simulate_respec_tool(self):
        branch = next(b for b in TREE.removable_branches(parse_spec(MINE)) if len(b) == 3)
        r, err, card = self.run_tool("simulate_respec", {"add": ["Heavy Armour"], "remove": branch})
        self.assertFalse(err, r)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual([x["name"] for x in r["add"]], ["Heavy Armour"])
        self.assertEqual(len(r["path_added"]), 2)
        self.assertEqual((r["points"]["added"], r["points"]["refunded"]), (3, 3))
        self.assertIn("armour", r["pob"]["defence_and_attributes"])
        self.assertIn("3,857 → 5,057", r["pob"]["defence_and_attributes"]["armour"])        # fake: +400 per node
        self.assertEqual({d["skill"] for d in r["pob"]["damage"]}, {"Incendiary Shot", "Oil Grenade", "Explosive Grenade"})
        self.assertEqual(card["type"], "respec")
        # too many points: an error and no PoB numbers
        r, err, card = self.run_tool("simulate_respec", {"add": ["Heavy Armour"]})
        self.assertFalse(r["ok"])
        self.assertTrue(any("points" in e for e in r["errors"]))
        self.assertIn("skipped", r["pob"])
        self.assertIsNone(card)

    def test_orphans_reported_or_removed(self):
        me = parse_spec(MINE)
        # a node whose removal disconnects others
        cand = None
        for n in sorted(me.alloc):
            if TREE.kind(n) not in ("C",) and not TREE.asc(n) and TREE.orphans(me, set(me.alloc) - {n}):
                cand = n
                break
        self.assertIsNotNone(cand)
        r, _, _ = self.run_tool("simulate_respec", {"remove": [cand]})
        self.assertFalse(r["ok"])
        self.assertTrue(r["orphans"])
        self.assertIn("remove_orphans", r["orphans_hint"])
        r2, _, _ = self.run_tool("simulate_respec", {"remove": [cand], "remove_orphans": True})
        self.assertTrue(r2["ok"], r2["errors"])
        self.assertEqual(r2["points"]["refunded"], 1 + len(r["orphans"]))

    def test_find_path_and_diff_tools(self):
        r, err, _ = self.run_tool("find_path", {"notable": "Tempered Defences"})
        self.assertFalse(err, r)
        self.assertEqual(r["points"], 4)
        self.assertEqual(r["needs_refund"], 4)
        self.assertIn("Tempered Defences: path 4 points", r["text"])
        r, err, _ = self.run_tool("diff_builds", {})
        self.assertTrue(err)
        self.assertIn("available", r)
        r, err, card = self.run_tool("diff_builds", {"reference": REF})
        self.assertFalse(err, r)
        self.assertIn("Heavy Armour", r["diff"])
        self.assertEqual(card["type"], "diff")
        snaps = [s for s in self.ctx.trade.storage.snapshots() if s["has_code"]]
        self.assertTrue(snaps)
        r, err, _ = self.run_tool("diff_builds", {"reference": f"snapshot:{snaps[0]['id']}"})
        self.assertFalse(err, r)
        self.assertIn("Only You (now): 0 points", r["diff"].replace("Only You (now): 0 points", "Only You (now): 0 points"))
        r, err, _ = self.run_tool("diff_builds", {"reference": "ref:nope"})
        self.assertTrue(err)

    def test_suggest_respec_tool(self):
        r, err, card = self.run_tool("suggest_respec", {"goal": "ehp", "reference": REF})
        self.assertFalse(err, r)
        self.assertTrue(r["suggestions"])
        s = r["suggestions"][0]
        self.assertEqual(s["points_added"], s["points_after"]["used"] - 110 + s["points_refunded"])
        self.assertLessEqual(s["points_after"]["used"], 110)
        v = TREE.validate(parse_spec(MINE), s["add_ids"], s["remove_ids"])
        self.assertTrue(v["ok"], v["errors"])
        self.assertEqual(card["type"], "respec_suggestions")
        r2, _, _ = self.run_tool("suggest_respec", {"goal": "ehp", "reference": REF})
        self.assertEqual(r2["seconds"], r["seconds"])                 # cached per build
        r3, err, _ = self.run_tool("suggest_respec", {"goal": "nonsense"})
        self.assertTrue(err)

    def test_ui_api(self):
        from tradefinder_app.ui.api import Api
        api = Api(self.ctx)
        t = api.call("passive_tree")
        self.assertTrue(t["ok"], t)
        self.assertEqual(t["data"]["points"]["used"], 110)
        b = api.call("compare_sources")
        self.assertTrue(b["ok"], b)
        self.assertTrue(any(x["kind"] == "snapshot" for x in b["data"]["sources"]))
        d = api.call("build_diff", {"other": REF})
        self.assertTrue(d["ok"], d)
        self.assertIn("tree", d["data"])
        s = api.call("suggest_respec", {"goal": "ehp", "reference": REF})
        self.assertTrue(s["ok"], s)


class SystemPromptAndToolDefs(unittest.TestCase):
    def test_prompt_and_definitions(self):
        from tradefinder_app.assistant.chat import SYSTEM_TEMPLATE, TOOL_PROGRESS
        from tradefinder_app.assistant.tools import TOOL_DEFS
        for w in ("PASSIVE TREE RULE", "get_tree", "find_path", "diff_builds", "suggest_respec",
                  "ALWAYS call simulate_respec", "points refunded", "gold"):
            self.assertIn(w, SYSTEM_TEMPLATE)
        defs = {t["name"]: t for t in TOOL_DEFS}
        for n in ("get_tree", "diff_builds", "simulate_respec", "find_path", "suggest_respec"):
            self.assertIn(n, defs)
            self.assertIn(n, TOOL_PROGRESS)
            self.assertEqual(defs[n]["input_schema"]["type"], "object")
        self.assertEqual(defs["suggest_respec"]["input_schema"]["properties"]["goal"]["enum"], ["ehp", "dps", "balanced"])
        self.assertIn("remove_orphans", defs["simulate_respec"]["input_schema"]["properties"])
        js = (helpers.APP / "tradefinder_app" / "ui" / "web" / "app.js").read_text(encoding="utf-8")
        for n in ("get_tree", "diff_builds", "simulate_respec", "find_path", "suggest_respec"):
            self.assertIn(n + ":", js)            # a friendly label in the chat


def _real_engine():
    e = PobEngine()
    return e if e.available else None


QUEST_IDS = (14354, 46213, 55625)            # +30, +30, +40 Spirit


def with_quest_rewards(xml):
    """The same build as PoB 0.27+ exports it: campaign rewards are allocated passives."""
    return re.sub(r'(<Spec [^>]*nodes=")', lambda m: m.group(1) + ",".join(map(str, QUEST_IDS)) + ",", xml, count=1)


class QuestRewardNodes(unittest.TestCase):
    """v0.6.2: they hang on nothing, and used to make every respec "illegal" and Spirit 100 too high."""

    def test_tree_stays_legal_and_free(self):
        a, b = parse_spec(MINE), parse_spec(with_quest_rewards(MINE))
        self.assertEqual(len(b.alloc), len(a.alloc) + 3)
        self.assertEqual(TREE.orphans(b), set())
        self.assertTrue(TREE.validate(b)["ok"])
        self.assertEqual(TREE.points(b)["used"], TREE.points(a)["used"])
        self.assertEqual((TREE.quest_spirit(a), TREE.quest_spirit(b)), (0, 100))

    def test_spirit_is_not_counted_twice(self):
        ctx = tree_ctx()
        spirit = lambda: next(s for s in ctx.trade.character_overview()["stats"] if s["key"] == "Spirit")["bonus"]
        self.assertEqual(spirit(), 100)
        ctx.trade.save_pob(with_quest_rewards(MINE))
        self.assertEqual(spirit(), 0)
        ctx.close()


@unittest.skipUnless(_real_engine(), "no LuaJIT + Path of Building here (set POEGOAT_POB_DIR / POEGOAT_LUAJIT)")
class RealAttributes(unittest.TestCase):
    """v0.6.2: attribute picks reach Path of Building, and fix_attributes closes real gaps."""

    @classmethod
    def setUpClass(cls):
        cls.ctx = tree_ctx()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.close()

    def test_switch_and_restore(self):
        e = self.ctx.tree._engine()
        spec = parse_spec(MINE)
        base = e.calc(MINE)["output"]
        nid = next(n for n, a in sorted(spec.attr.items()) if a == "int" and n in spec.alloc and not spec.set_of(n))
        r = self.ctx.tree.simulate(attr={nid: "dex"})
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(r["switched"], [{"id": nid, "from": "int", "to": "dex"}])
        d = r["pob"]["defence_and_attributes"]
        self.assertTrue(d["Dex"].startswith(f"{base['Dex']:.0f} → {base['Dex'] + 5:.0f}"), d)
        self.assertEqual(e.calc(MINE)["output"]["Dex"], base["Dex"])

    def test_fix_attributes(self):
        r = self.ctx.tree.fix_attributes()
        self.assertTrue(any(a["short"] for a in r["attributes"].values()), r["attributes"])
        self.assertTrue(r["ok"], r)
        r = self.ctx.tree.fix_attributes({"dex": 100})
        self.assertTrue(r["ok"], r)
        self.assertIn("/ 100 needed", r["after"]["dex"])


@unittest.skipUnless(_real_engine(), "no LuaJIT + Path of Building here (set POEGOAT_POB_DIR / POEGOAT_LUAJIT)")
class RealRespec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = _real_engine()

    @classmethod
    def tearDownClass(cls):
        cls.e.stop()

    def test_armour_cluster_raises_armour_and_ehp(self):
        me = parse_spec(MINE)
        targets = [TREE.find(n)[0] for n in ARMOUR_CLUSTER]
        add, notes = TREE.with_paths(me, targets)
        self.assertEqual(notes, [])
        units = TREE.removable_branches(me)
        rem = []
        for b in units:                                     # pay with damage branches that keep the tree legal
            if TREE.path_cost(rem) >= TREE.path_cost(add):
                break
            if set(b) & set(rem) or TREE.validate(me, add, rem + b)["orphans"]:
                continue
            rem += b
        v = TREE.validate(me, add, rem)
        self.assertTrue(v["ok"], v["errors"])
        r = self.e.compare_tree(MINE, add, rem, [("Incendiary Shot", 1), ("Oil Grenade", 2)])
        d = r["defence"]
        self.assertGreater(d["Armour"]["after"], d["Armour"]["before"] * 1.3)
        self.assertGreater(d["TotalEHP"]["after"], d["TotalEHP"]["before"])
        self.assertEqual(r["tree_after"]["used"], v["points_after"]["used"])      # PoB counts the same points
        self.assertEqual([s["weapon_set"] for s in r["skills"]], [1, 2])

    def test_respec_calcs_restore_the_build_exactly(self):
        """Regression: PoB's RestoreUndoState shares its override table with the spec; after two respec calcs the
        Gemling's Implanted Gems variant was lost and every skill gained +2 levels (DPS +19%)."""
        base = {(s, w): self.e.calc(MINE, s, w)["output"]["CombinedDPS"] for s, w in (("Incendiary Shot", 1),
                                                                                      ("Oil Grenade", 2))}
        me = parse_spec(MINE)
        b = TREE.removable_branches(me)[:3]
        for i, br in enumerate(b):
            for (s, w) in base:
                self.e.calc_with_tree(MINE, [], br, s, w)
                again = self.e._calc(MINE, (), s, w, (f"Probe{i}",))["output"]["CombinedDPS"]   # uncached
                self.assertAlmostEqual(again, base[(s, w)], places=3, msg=f"after respec {i} on {s}")
        info = self.e.tree_info(MINE)
        self.assertEqual(info["counts"]["used"], 110)
        self.assertEqual(info["counts"]["extra_points"], 0)

    def test_suggest_ehp_picks_up_the_armour_cluster(self):
        ctx = tree_ctx(self.e)
        try:
            r = ctx.tree.suggest("ehp", REF)
            self.assertTrue(r["suggestions"])
            top = r["suggestions"][0]
            self.assertTrue(set(top["add_names"]) & {"Heavy Armour", "Tempered Defences", "Made to Last"}, top["title"])
            ehp = top["pob"]["defence_and_attributes"]["effective HP"]
            m = re.search(r"\(([+-][\d.]+)%\)", ehp)
            self.assertGreater(float(m.group(1)), 5)
            self.assertLessEqual(top["points_after"]["used"], 110)
            self.assertLess(r["seconds"], 120)
        finally:
            ctx.pob.engine = PobEngine()           # don't let ctx.close() stop the shared engine
            ctx.close()


if __name__ == "__main__":
    unittest.main()
