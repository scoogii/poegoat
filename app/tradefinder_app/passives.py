"""Passive tree knowledge (v0.4.6): the PoB-PoE2 1.0 tree as a graph, a build's allocated spec, points,
connectivity checks, path finding and clusters.

The data is scorer/tree_nodes.json (scripts/gen_tree_nodes.lua, from PoB's src/TreeData/1_0/tree.lua):
node names, kinds and stats plus "graph" (links, class/ascendancy starts, flags, visual groups).

Rules follow PoB's PassiveSpec.lua: the main tree is reached from the class start node and never through
another class start or an ascendancy node; an ascendancy is reached from its own start node; nodes
allocated for one weapon set connect through normal nodes or nodes of the same set; a node with an unlock
constraint needs those nodes allocated first; free nodes (isFreeAllocate) cost no point.
Points: PoB's Build.lua EstimatePlayerProgress: available = level - 1 + 24 quest points + extra points,
and a node allocated in every weapon set is paid once (only the most-used set costs points).
"""
from __future__ import annotations

import heapq
import html
import re
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

QUEST_POINTS = 24          # PoB acts table: 24 passive points from the campaign
ASCENDANCY_MAX = 8
WEAPON_SET_MAX = 24
ATTR_INDEX = {"str": 1, "dex": 2, "int": 3}
KIND_LABEL = {"K": "keystone", "N": "notable", "A": "ascendancy notable", "a": "ascendancy", "S": "jewel socket",
              "T": "attribute", "C": "start", "s": "small"}


class TreeError(ValueError):
    pass


@dataclass
class Spec:
    """A build's allocated passive tree, from the PoB export (the active <Spec>)."""
    cls: str
    ascendancy: str
    level: int
    alloc: Set[int]
    weapon_sets: Dict[int, Set[int]] = field(default_factory=dict)
    attr: Dict[int, str] = field(default_factory=dict)          # attribute node -> str | dex | int
    sockets: Dict[int, str] = field(default_factory=dict)       # jewel socket node -> item id
    tree_version: str = ""

    def set_of(self, nid: int) -> Optional[int]:
        for k, ids in self.weapon_sets.items():
            if nid in ids:
                return k
        return None


def _attrs(s: str) -> Dict[str, str]:
    return {k: html.unescape(v) for k, v in re.findall(r'([\w:]+)="([^"]*)"', s)}


def parse_spec(xml: str) -> Spec:
    bm = re.search(r"<Build ([^>]*)>", xml)
    b = _attrs(bm.group(1)) if bm else {}
    tm = re.search(r'<Tree [^>]*activeSpec="(\d+)"', xml)
    specs = re.findall(r"<Spec ([^>]*?)/?>(?:(.*?)</Spec>)?", xml, re.S)
    if not specs:
        raise TreeError("this PoB export has no passive tree")
    k = int(tm.group(1)) - 1 if tm and 0 < int(tm.group(1)) <= len(specs) else 0
    a_s, body = specs[k]
    a = _attrs(a_s)
    ids = lambda s: {int(x) for x in (s or "").split(",") if x.strip().isdigit()}
    ws = {int(n): ids(v) for n, v in re.findall(r'<WeaponSet(\d) nodes="([^"]*)"', body or "")}
    attr: Dict[int, str] = {}
    am = re.search(r"<AttributeOverride ([^>]*)/?>", body or "")
    if am:
        for key, lab in (("strNodes", "str"), ("dexNodes", "dex"), ("intNodes", "int")):
            for x in ids(_attrs(am.group(1)).get(key)):
                attr[x] = lab
    sockets = {}
    for m in re.finditer(r"<Socket ([^>]*)/?>", body or ""):
        sa = _attrs(m.group(1))
        if sa.get("nodeId", "").isdigit() and sa.get("itemId", "0") != "0":
            sockets[int(sa["nodeId"])] = sa["itemId"]
    asc = b.get("ascendClassName") or ""
    return Spec(cls=b.get("className") or "", ascendancy="" if asc in ("None", "nil") else asc,
                level=int(float(b.get("level") or 1)), alloc=ids(a.get("nodes")),
                weapon_sets={n: v for n, v in ws.items() if v}, attr=attr, sockets=sockets,
                tree_version=a.get("treeVersion", ""))


class Tree:
    """The passive tree graph. ids are ints."""

    def __init__(self, nodes: Dict[str, Any], graph: Dict[str, Any]):
        if not nodes or not graph or not graph.get("adj"):
            raise TreeError("passive tree data (tree_nodes.json with its graph) isn't available")
        self.nodes = {int(k): v for k, v in nodes.items()}
        self.adj = {int(k): [int(x) for x in v] for k, v in graph["adj"].items()}
        self.class_starts = {k: int(v) for k, v in (graph.get("class_starts") or {}).items()}
        self.asc_starts = {k: int(v) for k, v in (graph.get("asc_starts") or {}).items()}
        self.flags = {int(k): v for k, v in (graph.get("flags") or {}).items()}
        self.unlock = {int(k): [int(x) for x in v] for k, v in (graph.get("unlock") or {}).items()}
        self.group = {int(k): int(v) for k, v in (graph.get("group") or {}).items()}
        self._by_name: Dict[str, List[int]] = {}
        for nid, n in self.nodes.items():
            self._by_name.setdefault(n[0].lower(), []).append(nid)

    @classmethod
    def from_scorer(cls, mod: Any) -> "Tree":
        if mod is None or not callable(getattr(mod, "tree_graph", None)):
            raise TreeError("the scorer with passive tree data isn't available")
        return cls(mod.tree_nodes(), mod.tree_graph())

    # ------------------------------------------------------------------ nodes
    def name(self, nid: int) -> str:
        n = self.nodes.get(nid)
        return n[0] if n else f"node {nid}"

    def kind(self, nid: int) -> str:
        n = self.nodes.get(nid)
        return n[1] if n else "?"

    def asc(self, nid: int) -> str:
        n = self.nodes.get(nid)
        return n[2] if n else ""

    def stats(self, nid: int) -> List[str]:
        n = self.nodes.get(nid)
        return list(n[3]) if n else []

    def cost(self, nid: int) -> int:
        """Points the node costs (starts and free nodes cost none)."""
        return 0 if self.kind(nid) == "C" or "f" in self.flags.get(nid, "") else 1

    def is_big(self, nid: int) -> bool:
        return self.kind(nid) in ("N", "K", "A", "S")

    def info(self, nid: int, spec: Optional[Spec] = None) -> Dict[str, Any]:
        d = {"id": nid, "name": self.name(nid), "kind": KIND_LABEL.get(self.kind(nid), "?"), "stats": self.stats(nid)}
        if self.asc(nid):
            d["ascendancy"] = self.asc(nid)
        if spec is not None:
            if nid in spec.attr:
                d["attribute"] = spec.attr[nid]
            ws = spec.set_of(nid)
            if ws:
                d["weapon_set"] = ws
        return d

    def find(self, name: str) -> List[int]:
        """Node ids by name: exact (any case) first, else names that contain it."""
        n = str(name or "").strip().lower()
        if not n:
            return []
        if n in self._by_name:
            return list(self._by_name[n])
        return [i for k, ids in self._by_name.items() if n in k for i in ids]

    # ------------------------------------------------------------------ spec helpers
    def roots(self, spec: Spec) -> Tuple[Optional[int], Optional[int]]:
        return self.class_starts.get(spec.cls), self.asc_starts.get(spec.ascendancy) if spec.ascendancy else None

    def _domain_ok(self, nid: int, domain: str) -> bool:
        return self.asc(nid) == domain and self.kind(nid) != "C"

    def _unlocked(self, nid: int, have: Set[int]) -> bool:
        return all(u in have for u in self.unlock.get(nid, ()))

    def reachable(self, spec: Spec, alloc: Optional[Set[int]] = None,
                  weapon_sets: Optional[Dict[int, Set[int]]] = None) -> Set[int]:
        """Allocated nodes connected to the class start (and the ascendancy start), PoB's rules."""
        alloc = set(spec.alloc if alloc is None else alloc)
        weapon_sets = spec.weapon_sets if weapon_sets is None else weapon_sets
        ws_all = set().union(*weapon_sets.values()) if weapon_sets else set()
        root, aroot = self.roots(spec)
        seen: Set[int] = set()

        def bfs(starts: Iterable[int], allowed: Set[int], domain: str) -> Set[int]:
            out = set(starts)
            q = deque(out)
            while q:
                cur = q.popleft()
                for o in self.adj.get(cur, ()):
                    if o in out or o not in allowed or not self._domain_ok(o, domain) or not self._unlocked(o, alloc):
                        continue
                    out.add(o)
                    q.append(o)
            return out
        if root is not None:
            normal = bfs([root], alloc - ws_all, "")
            seen |= normal
            for ids in weapon_sets.values():
                seen |= bfs(normal, (alloc - ws_all) | (ids & alloc), "")
        if aroot is not None:
            seen |= bfs([aroot], alloc, spec.ascendancy)
        # Campaign quest rewards (PoB 0.27+ exports them as allocated nodes): free, and linked to nothing.
        return seen | {n for n in alloc if self.is_quest_reward(n)}

    def is_quest_reward(self, nid: int) -> bool:
        return nid in self.nodes and not self.adj.get(nid) and "f" in self.flags.get(nid, "")

    def quest_spirit(self, spec: Spec) -> float:
        """Spirit the export already includes through its quest reward nodes."""
        return float(sum(int(m.group(1)) for n in spec.alloc if self.is_quest_reward(n) for s in self.stats(n)
                         for m in [re.match(r"\+(\d+) to Spirit$", s)] if m))

    def orphans(self, spec: Spec, alloc: Optional[Set[int]] = None,
                weapon_sets: Optional[Dict[int, Set[int]]] = None) -> Set[int]:
        alloc = set(spec.alloc if alloc is None else alloc)
        return {n for n in alloc - self.reachable(spec, alloc, weapon_sets) if self.kind(n) != "C"}

    def points(self, spec: Spec, alloc: Optional[Set[int]] = None, extra: int = 0,
               weapon_sets: Optional[Dict[int, Set[int]]] = None) -> Dict[str, Any]:
        alloc = set(spec.alloc if alloc is None else alloc)
        weapon_sets = spec.weapon_sets if weapon_sets is None else weapon_sets
        main = sum(self.cost(n) for n in alloc if not self.asc(n))
        asc = sum(1 for n in alloc if self.asc(n) and self.kind(n) != "C" and "m" not in self.flags.get(n, ""))
        ws = {k: len(v & alloc) for k, v in weapon_sets.items()}
        shared = sum(ws.values()) - max(ws.values()) if ws else 0
        used = main - shared
        avail = max(0, spec.level - 1) + QUEST_POINTS + int(extra or 0)
        return {"used": used, "available": avail, "unspent": avail - used, "ascendancy": asc,
                "ascendancy_max": ASCENDANCY_MAX, "weapon_set": ws, "weapon_set_max": WEAPON_SET_MAX,
                "note": "PoB's count: level - 1 + 24 quest points" + (f" + {extra} extra" if extra else "")}

    # ------------------------------------------------------------------ path finding
    def path_to(self, spec: Spec, target: int, alloc: Optional[Set[int]] = None,
                avoid: Iterable[int] = ()) -> Optional[List[int]]:
        """Cheapest list of unallocated nodes (ending with target) that connects target to the allocated tree.
        [] if it's already allocated, None if it can't be reached."""
        alloc = set(spec.alloc if alloc is None else alloc)
        if target in alloc:
            return []
        if target not in self.nodes or self.kind(target) == "C":
            return None
        domain = self.asc(target)
        if domain and domain != spec.ascendancy:
            return None
        root, aroot = self.roots(spec)
        ws_all = set().union(*spec.weapon_sets.values()) if spec.weapon_sets else set()
        reach = self.reachable(spec, alloc)
        if domain:
            sources = {n for n in reach if self.asc(n) == domain} | ({aroot} if aroot else set())
        else:
            sources = {n for n in reach if not self.asc(n) and n not in ws_all} | ({root} if root else set())
        avoid = set(avoid)
        dist: Dict[int, int] = {s: 0 for s in sources}
        prev: Dict[int, int] = {}
        heap = [(0, s) for s in sources]
        heapq.heapify(heap)
        while heap:
            d, cur = heapq.heappop(heap)
            if d > dist.get(cur, 1 << 30):
                continue
            if cur == target:
                path = []
                while cur not in sources:
                    path.append(cur)
                    cur = prev[cur]
                return list(reversed(path))
            for o in self.adj.get(cur, ()):
                if o in alloc or o in avoid or not self._domain_ok(o, domain):
                    continue
                fl = self.flags.get(o, "")
                if o != target and ("w" in fl or "m" in fl):
                    continue
                if not self._unlocked(o, alloc):
                    continue
                nd = d + self.cost(o) + 1e-3 * (o != target)        # ties: fewer nodes
                if nd < dist.get(o, 1 << 30):
                    dist[o], prev[o] = nd, cur
                    heapq.heappush(heap, (nd, o))
        return None

    def path_cost(self, path: Sequence[int]) -> int:
        return sum(self.cost(n) for n in path)

    def resolve(self, spec: Spec, ref: Any, want_allocated: Optional[bool] = None) -> Tuple[int, List[str]]:
        """A node id from an id or a name. Names can be ambiguous (many 'Armour' smalls): an allocated match
        when removing, else the one with the cheapest path. Returns (id, notes)."""
        notes: List[str] = []
        s = str(ref).strip()
        if s.isdigit():
            nid = int(s)
            if nid not in self.nodes:
                raise TreeError(f"node {nid} isn't on the 1.0 passive tree")
            return nid, notes
        cands = [c for c in self.find(s) if self.kind(c) != "C"]
        if not cands:
            raise TreeError(f"no passive named {s!r} on the 1.0 tree")
        cands = [c for c in cands if not self.asc(c) or self.asc(c) == spec.ascendancy] or cands
        if want_allocated:
            have = [c for c in cands if c in spec.alloc]
            if not have:
                raise TreeError(f"{s!r} isn't allocated in this build")
            pick = sorted(have, key=lambda c: (not self.is_big(c), c))[0]
        else:
            free = [c for c in cands if c not in spec.alloc]
            if want_allocated is False and not free:
                raise TreeError(f"{self.name(cands[0])!r} is already allocated")
            scored = []
            for c in free or cands:
                p = self.path_to(spec, c)
                scored.append((p is None, self.path_cost(p) if p else 0, c))
            scored.sort()
            pick = scored[0][2]
            if len(free) > 1:
                notes.append(f"{len(free)} passives are named {self.name(pick)!r}: picked node {pick}, the nearest "
                             f"to your tree")
        return pick, notes

    # ------------------------------------------------------------------ clusters
    def components(self, ids: Iterable[int]) -> List[Set[int]]:
        ids = set(ids)
        out = []
        while ids:
            start = ids.pop()
            comp = {start}
            q = deque([start])
            while q:
                cur = q.popleft()
                for o in self.adj.get(cur, ()):
                    if o in ids:
                        ids.discard(o)
                        comp.add(o)
                        q.append(o)
            out.append(comp)
        return out

    def describe(self, ids: Iterable[int], spec: Optional[Spec] = None) -> Dict[str, Any]:
        """Notables/keystones with stats, smalls grouped by name with counts, points."""
        ids = sorted(set(ids))
        big = [self.info(n, spec) for n in ids if self.is_big(n)]
        small = Counter()
        for n in ids:
            if not self.is_big(n) and self.kind(n) != "C":
                nm = self.name(n)
                if spec is not None and n in spec.attr:
                    nm = {"str": "Strength", "dex": "Dexterity", "int": "Intelligence"}[spec.attr[n]]
                small[nm] += 1
        notables = [b["name"] for b in big]
        if notables:
            title = " + ".join(notables[:3]) + (f" +{len(notables) - 3}" if len(notables) > 3 else "")
        elif small:
            title = ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in small.most_common(2))
        else:
            title = "(start)"
        return {"name": title, "points": self.path_cost(ids), "ids": ids, "notables": big,
                "small": [{"name": k, "count": v} for k, v in small.most_common()]}

    def clusters(self, ids: Iterable[int], spec: Optional[Spec] = None) -> List[Dict[str, Any]]:
        """Connected groups of `ids` (by tree links), each named by its notables; biggest first."""
        out = [self.describe(c, spec) for c in self.components(ids)]
        out.sort(key=lambda c: (-len(c["notables"]), -c["points"], c["name"]))
        return out

    def areas(self, spec: Spec) -> List[Dict[str, Any]]:
        """The allocated main tree split into areas: PoB's visual node groups, merged with linked groups that
        have no notable (travel paths), so each area is a notable cluster with the path that leads to it."""
        ids = {n for n in spec.alloc if not self.asc(n) and self.kind(n) != "C"}
        by_group: Dict[int, Set[int]] = {}
        for n in ids:
            by_group.setdefault(self.group.get(n, -n), set()).add(n)
        has_big = {g for g, s in by_group.items() if any(self.is_big(n) for n in s)}
        owner = {n: g for g, s in by_group.items() for n in s}
        # travel groups join the nearest notable group they link to (BFS over allocated nodes)
        for g, s in sorted(by_group.items()):
            if g in has_big:
                continue
            q, seen, found = deque(s), set(s), None
            while q and found is None:
                cur = q.popleft()
                for o in self.adj.get(cur, ()):
                    if o in ids and o not in seen:
                        if owner.get(o) in has_big:
                            found = owner[o]
                            break
                        seen.add(o)
                        q.append(o)
            if found is not None:
                owner.update({n: found for n in s})
        merged: Dict[int, Set[int]] = {}
        for n, g in owner.items():
            merged.setdefault(g, set()).add(n)
        out = [self.describe(s, spec) for s in merged.values()]
        out.sort(key=lambda c: (-len(c["notables"]), -c["points"]))
        return out

    # ------------------------------------------------------------------ respec validation
    def validate(self, spec: Spec, add: Iterable[int] = (), remove: Iterable[int] = (),
                 extra_points: int = 0) -> Dict[str, Any]:
        """Is spec + add - remove a legal tree? Connectivity (BFS from the class start), orphans, points."""
        add, remove = [int(x) for x in add], [int(x) for x in remove]
        errors: List[str] = []
        not_alloc = [n for n in remove if n not in spec.alloc]
        if not_alloc:
            errors.append("not allocated: " + ", ".join(f"{self.name(n)} ({n})" for n in not_alloc))
        starts = [n for n in remove if self.kind(n) == "C"]
        if starts:
            errors.append("start nodes can't be refunded")
        already = [n for n in add if n in spec.alloc and n not in remove]
        bad_asc = [n for n in add if self.asc(n) and self.asc(n) != spec.ascendancy]
        if bad_asc:
            errors.append("not your ascendancy: " + ", ".join(self.name(n) for n in bad_asc))
        after = (set(spec.alloc) - set(remove)) | set(add)
        ws = {k: v - set(remove) for k, v in spec.weapon_sets.items()}
        reach = self.reachable(spec, after, ws)
        unconnected = [n for n in add if n not in reach]
        orph = sorted(n for n in (set(spec.alloc) - set(remove)) - reach if self.kind(n) != "C")
        if unconnected:
            errors.append("not connected to your tree: " + ", ".join(f"{self.name(n)} ({n})" for n in unconnected))
        before_pts = self.points(spec, extra=extra_points)
        after_pts = self.points(spec, after, extra_points, ws)
        if after_pts["used"] > max(before_pts["available"], before_pts["used"]):
            errors.append(f"needs {after_pts['used']} points, you have {before_pts['available']}")
        if after_pts["ascendancy"] > ASCENDANCY_MAX:
            errors.append(f"needs {after_pts['ascendancy']} ascendancy points (max {ASCENDANCY_MAX})")
        refunded = sum(self.cost(n) for n in remove if n in spec.alloc)
        if orph:
            errors.append(f"would disconnect {len(orph)} passive(s): " + ", ".join(self.name(n) for n in orph[:8]))
        return {"ok": not errors, "errors": errors, "orphans": [self.info(n, spec) for n in orph],
                "unconnected": unconnected, "already_allocated": already,
                "points_before": before_pts, "points_after": after_pts, "refunded_points": refunded,
                "refund_cost": refund_cost(refunded)}

    def with_paths(self, spec: Spec, targets: Sequence[int], remove: Iterable[int] = ()) -> Tuple[List[int], List[str]]:
        """targets plus the cheapest paths that connect them (greedy, nearest first), avoiding `remove`."""
        remove = set(remove)
        alloc = set(spec.alloc) - remove
        sub = Spec(spec.cls, spec.ascendancy, spec.level, alloc, {k: v - remove for k, v in spec.weapon_sets.items()},
                   spec.attr, spec.sockets, spec.tree_version)
        added: List[int] = []
        notes: List[str] = []
        todo = [t for t in targets if t not in alloc]
        while todo:
            best = None
            for t in todo:
                p = self.path_to(sub, t, avoid=remove)
                if p is not None and (best is None or self.path_cost(p) < self.path_cost(best[1])):
                    best = (t, p)
            if best is None:
                notes.append("can't reach: " + ", ".join(self.name(t) for t in todo))
                break
            t, p = best
            for n in p:
                if n not in sub.alloc:
                    sub.alloc.add(n)
                    added.append(n)
            todo = [x for x in todo if x not in sub.alloc]
        return added, notes

    def removable_branches(self, spec: Spec, keep: Iterable[int] = (), limit: int = 60) -> List[List[int]]:
        """Dead-end branches of the allocated main tree that can be refunded without disconnecting anything:
        from each leaf, back along nodes with a single allocated neighbour until a fork or a notable that
        isn't the leaf. Each branch is a list (leaf first)."""
        keep = set(keep)
        ws_all = set().union(*spec.weapon_sets.values()) if spec.weapon_sets else set()
        ids = {n for n in spec.alloc if not self.asc(n) and self.kind(n) != "C"}
        root = self.class_starts.get(spec.cls)
        nb = {n: [o for o in self.adj.get(n, ()) if o in ids or o == root] for n in ids}
        out: List[List[int]] = []
        for leaf in sorted(ids):
            if leaf in keep or leaf in ws_all or len(nb[leaf]) != 1 or self.kind(leaf) == "S" and leaf in spec.sockets:
                continue
            branch = [leaf]
            prev, cur = leaf, nb[leaf][0]
            while cur in ids and cur not in keep and cur not in ws_all and len(nb[cur]) == 2 and not self.is_big(cur):
                branch.append(cur)
                prev, cur = cur, next(o for o in nb[cur] if o != prev)
            # every node of the branch must be removable without orphans (unlock constraints etc.)
            if not self.orphans(spec, set(spec.alloc) - set(branch)):
                out.append(branch)
            # the leaf alone, when the branch is long (a cheaper unit)
            if len(branch) > 1 and not self.orphans(spec, set(spec.alloc) - {leaf}):
                out.append([leaf])
        uniq, seen = [], set()
        for b in out:
            k = tuple(b)
            if k not in seen:
                seen.add(k)
                uniq.append(b)
        return uniq[:limit]


def refund_cost(points: int) -> Dict[str, Any]:
    """What refunding costs in PoE2 1.0: gold at the Hooded One, scaling with level; the game shows the exact
    amount before you confirm. PoeGoat can't compute the gold, so it reports the points (an estimate)."""
    return {"points": points,
            "text": (f"{points} refunded point{'s' if points != 1 else ''}. PoE2 refunds passives for gold at the "
                     "Hooded One; the cost grows with your level and the game shows it before you confirm. PoeGoat "
                     "can't see that amount, so treat the point count as the estimate.") if points else
                    "nothing to refund"}


def node_ids(tree: Tree, spec: Spec, refs: Iterable[Any], allocated: Optional[bool]) -> Tuple[List[int], List[str]]:
    out, notes = [], []
    for r in refs or []:
        nid, n = tree.resolve(spec, r, want_allocated=allocated)
        out.append(nid)
        notes += n
    return out, notes
