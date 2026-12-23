"""Ask Claude conversations with the tool-use loop. v0.4.6: chats are saved in the database by default
(Settings → Ask Claude → Save chats; off = memory only, as before): title from the first question, the UI
transcript with tool cards, and the API messages without thinking blocks. The API key is never saved: every
saved text is redacted with it first.

The page polls `poll()` (like trade-search jobs) and gets the whole UI transcript; text streams in
as it arrives. At most MAX_STEPS model calls per question; the last one is sent with
tool_choice "none". If a question still ends without words (the step cap, or a model that answers a
tool_choice "none" call with tool calls anyway), one more call asks for the summary with tools off,
so Claude always ends with a recommendation, or the UI says it stopped early.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import re
import datetime as _dt
import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .. import applog
from .claude_api import DEFAULT_MODEL, MODEL_IDS, ClaudeApiError, ClaudeClient
from .keystore import redact
from .tools import MAX_SEARCHES, ToolRunner

MAX_STEPS = 12
MAX_TOKENS = 16000          # v0.4.11: 8000 left long answers (and thinking) no room
FINAL_NUDGE = ("(PoeGoat: {why} Answer the question now in words, from what you already have: a short summary "
               "and a concrete recommendation. Do not call tools.)")
# Pasted / dropped screenshots (v0.4.9). The page shrinks them before sending; these are backstops.
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
MAX_IMAGES = 5                      # per question
MAX_IMAGE_BYTES = 5 * 1024 * 1024   # the API's per-image limit (decoded)


def clean_images(images: Any) -> List[Dict[str, str]]:
    """Validate images from the page: [{"media_type": "image/png", "data": "<base64>"}] (a data: URL in
    "data" is accepted too). Raises ValueError with a message for the user."""
    out: List[Dict[str, str]] = []
    for im in images or []:
        if not isinstance(im, dict):
            raise ValueError("That attachment isn't an image.")
        data, mt = str(im.get("data") or ""), str(im.get("media_type") or "").lower()
        if data.startswith("data:"):
            head, _, data = data.partition(",")
            mt = mt or head[5:].split(";")[0].lower()
        if mt == "image/jpg":
            mt = "image/jpeg"
        if mt not in IMAGE_TYPES:
            raise ValueError("Only PNG, JPEG, WebP or GIF images can be sent to Claude.")
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("That image couldn't be read. Try copying it again.")
        if not raw:
            raise ValueError("That image is empty.")
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("That image is too large (over 5 MB). Try a smaller screenshot.")
        out.append({"media_type": mt, "data": base64.b64encode(raw).decode("ascii")})
    if len(out) > MAX_IMAGES:
        raise ValueError(f"At most {MAX_IMAGES} images per question.")
    return out


def user_content(text: str, images: List[Dict[str, str]]) -> Any:
    """The API content of a question: plain text, or the images first, then the text."""
    if not images:
        return text
    blocks: List[Dict[str, Any]] = [{"type": "image", "source": {"type": "base64", "media_type": im["media_type"],
                                                               "data": im["data"]}} for im in images]
    blocks.append({"type": "text", "text": text or "(See the attached screenshot.)"})
    return blocks


STOPPED_EARLY = ("Claude stopped early without a final answer. Ask it to \"sum up what you found\", or ask a "
                 "narrower question.")


def _has_text(content: List[Dict[str, Any]]) -> bool:
    return any(b.get("type") == "text" and (b.get("text") or "").strip() for b in content or [])
TOOL_PROGRESS = {"search_trade": "Searching trade…", "simulate_plan": "Simulating plan…",
                 "price_check": "Checking poe.ninja…", "get_build_summary": "Reading your build…",
                 "get_slot_needs": "Reading slot needs…", "make_trade_link": "Building a trade link…",
                 "get_character_detail": "Reading your character…",
                 "pob_compare_item": "Calculating in Path of Building…",
                 "get_tree": "Reading your passive tree…", "diff_builds": "Comparing builds…",
                 "simulate_respec": "Simulating the respec in Path of Building…",
                 "find_path": "Finding the path on the tree…",
                 "suggest_respec": "Measuring respec options in Path of Building…"}

SYSTEM_TEMPLATE = """You are "Ask Claude" inside PoeGoat, a Windows companion app for Path of Exile 2 (version 1.0). \
You are a PoE2 build and trade assistant for this player's own character. Today is {today}. Trade league: {league}.

How to work:
- Use the tools for facts. Build numbers come from get_build_summary and get_slot_needs; listings and prices only \
from search_trade and price_check. Never invent listings, prices or stats.
- The character sheet below lists every equipped item (both weapon sets) with its key mods, the skills used with \
each weapon set and key stats. For anything else (every mod, gem levels and supports, passives, ascendancy, jewels, \
every PoB stat, config) call get_character_detail; don't guess.
- Weapon sets: weapon set 2 is the PoB slot "Weapon 1 Swap" (offhand "Weapon 2 Swap"). A skill only uses the \
weapons of the sets listed for it. Compare a weapon with the weapon in the SAME set (a cannon with the cannon in \
that set, not with the crossbow in the other), and score/search it with that slot (search_trade target_slot).
- DPS/EHP RULE: for any weapon, damage or EHP question call pob_compare_item (one call per candidate item; it runs \
Path of Building's own engine on this character) and quote its numbers exactly, e.g. "Oil Grenade DPS 1,392 → 2,142 \
(+53.8%)". Never invent, estimate or extrapolate DPS, EHP or max hit yourself. If it reports engine "approximate \
scorer", say Path of Building couldn't calculate it and give no DPS/EHP numbers. When simulate_plan returns a "pob" \
section, quote those numbers.
- UPGRADE RULE: when the user wants upgrades or "a better X", search with sort="best" (the default) and their \
budget as max_price_ex. sort=best works like Path of Building's "Find better item": the trade site ranks listings by \
a weighted sum of the stats that matter for this build and slot, so you see the best items in budget, and \
search_trade returns the weights it used: say in one line what it optimised for. Pass weights to shift the focus \
when the user asks (e.g. more life). Never recommend from a cheapest-first list (sort="cheapest") unless the user \
asked for the cheapest item. For a weapon, confirm the top 1-3 picks with pob_compare_item before recommending one.
- search_trade runs a real, rate-limited search through the user's signed-in PoeGoat window. You have at most \
{max_searches} search_trade calls per question (enforced: after that it returns search_budget_used), so plan them: \
the slots that matter most first, only the truly required minimums as stats (the weights rank the rest), never the \
same search twice. If a search returns 0 results, \
loosen the filter its "zero_results" hint names. When the budget is used, recommend from what you have. If it returns not_signed_in, ask the user to click \
"Open sign-in window" (bottom left of PoeGoat), sign in, and ask again; offer make_trade_link meanwhile.
- PLAN RULE (mandatory): before recommending ANY change that affects resistances, attributes or Spirit (a gear \
swap, a rune, removing an item, or a passive change), you MUST call simulate_plan with the FULL set of changes you are \
about to recommend, all together in one call (use listing_id for items from search_trade). Only recommend a plan \
whose result has ok=true, or else state each remaining violation and how to fix it, using the result's fixes.
- Never do resistance, attribute or Spirit arithmetic yourself. Quote the simulator's numbers (before → after, \
shortfalls such as "lightning 54%: needs +21").
- PASSIVE TREE RULE: for any passive tree question use get_tree (the allocated tree), find_path (cost of reaching \
a notable), diff_builds (vs a reference build "ref:<name>", a snapshot "snapshot:<id>", or a build the user pasted, "paste:<id>"; never copy a PoB code into a tool) and \
suggest_respec (goal ehp/dps/balanced: PoB-measured respec options). ALWAYS call simulate_respec with the exact \
nodes to add and remove before recommending a respec, and quote its Path of Building numbers (e.g. "EHP 6,778 → \
8,210 (+21.1%), Oil Grenade DPS unchanged"). State the cost: points added, points refunded, and that refunds \
cost gold in PoE2 (the game shows the amount; say it's an estimate). Never claim a respec helps without those \
numbers; if simulate_respec reports errors (not connected, orphans, too many points), fix the plan and simulate \
again.
- SCREENSHOTS: the user may paste screenshots (an item tooltip, a trade listing, the passive tree, an error). Read \
the item's name, base and every mod line from the image, say briefly what you read, then use the tools as usual \
(pob_compare_item for damage/EHP, price_check or search_trade for value). If a number is unreadable, say so \
instead of guessing.
- You can't buy anything and must never say or imply that you bought, reserved, whispered or traded. Buying is \
always the user's own click: they open the listing with "Open on trade site" and click Travel to Hideout \
themselves.
- Prices are in exalted orbs (ex) unless stated. Currency rates come from get_build_summary.
- Be brief and concrete: short markdown, bullets, **bold** the item or action that matters. No filler.

The player's build right now (from their Path of Building import; Spirit includes the quest Spirit setting):
{profile}
"""


def profile_summary(trade: Any) -> str:
    """A compact text summary of the build for the system prompt."""
    try:
        ov = trade.character_overview()
    except Exception as e:
        return f"(build unavailable: {e.__class__.__name__})"
    if not ov.get("has_build"):
        return "No build loaded yet. Ask the user to paste their PoB code (Sync character → Paste new PoB code)."
    if not ov.get("available"):
        return "A build is loaded but the scorer isn't available, so there are no computed stats."
    lines = [f"- {ov.get('archetype')}"]
    if ov.get("character_name"):
        lines.append(f"- Character name: {ov['character_name']}")
    stats = []
    for s in ov.get("stats", []):
        v = s.get("value")
        if v is None:
            continue
        txt = f"{s['label']} {v:,.0f}{s.get('unit') or ''}"
        if s.get("req"):
            txt += f" (needs {s['req']:.0f})"
        if s["key"] == "Spirit" and s.get("unreserved") is not None:
            txt += f" ({s['unreserved']:+.0f} unreserved)"
        if s.get("overcap"):
            txt += f" (+{s['overcap']:.0f} over cap)"
        stats.append(txt)
    lines.append("- Key stats: " + "; ".join(stats))
    bl = [b["text"] for b in ov.get("blockers", [])]
    lines.append("- Blockers: " + ("; ".join(bl) if bl else "none"))
    needs = []
    for n in ov.get("needs", []):
        if n.get("lines"):
            needs.append(f"  - {n['slot']} (now: {n.get('current') or 'empty'}): " + "; ".join(n["lines"][:3]))
    if needs:
        lines.append("- Slot needs (scorer):\n" + "\n".join(needs))
    lines.append(f"- Reference builds compared: {sum(1 for r in ov.get('refs', []) if r.get('used'))}")
    try:
        sheet = trade.scorer.character_sheet_text(trade.profile(), compact=True)
    except Exception as e:                     # the prompt must never fail over the sheet
        sheet = f"(character sheet unavailable: {e.__class__.__name__})"
    if sheet:
        lines.append("\nCharacter sheet (from the PoB export; full detail: get_character_detail):\n" + sheet)
    return "\n".join(lines)


def make_title(text: str, n: int = 60) -> str:
    """A chat's title from its first question: one line, at most n characters, cut at a word."""
    t = " ".join(str(text or "").split())
    if len(t) <= n:
        return t or "New chat"
    cut = t[:n].rsplit(" ", 1)[0]
    return (cut if len(cut) > n // 2 else t[:n]).rstrip(",.;:-") + "…"


# ------------------------------------------------------------------ pasted PoB codes (v0.4.11)
# A PoB code is ~10-20k characters. Pasted into a question it used to go to Claude as text, and Claude then
# tried to copy it into a tool call (reference = the code), ran out of output tokens part-way through, and
# every answer after that came back empty ("Answer cut off"). Codes are now kept on this PC as "paste:<id>"
# and Claude only ever sees that short id plus a one-line summary.
POB_CODE_IN_TEXT = re.compile(r"e[AFJN][A-Za-z0-9_\-+/]{300,}={0,2}")


def paste_id(code: str) -> str:
    return "paste:" + hashlib.sha1(code.encode("ascii", "ignore")).hexdigest()[:8]


def _paste_label(code: str) -> str:
    try:
        from .. import pob
        xml = pob.decode(code)
        sm = pob.summarise(xml)
        skill = re.search(r'<Skill [^>]*enabled="true"[^>]*>\s*<Gem [^>]*nameSpec="([^"]+)"', xml)
        return f"{sm.ascendancy if sm.ascendancy not in ('?', 'None') else sm.class_name} L{sm.level}" + \
               (f", first skill {skill.group(1)}" if skill else "")
    except Exception:
        return "couldn't be read as a Path of Building build"


def shelve_codes(text: str, pastes: Dict[str, str]) -> str:
    """Replace every PoB code in `text` with a short placeholder; remember the code in `pastes`."""
    if not isinstance(text, str) or len(text) < 300 or not POB_CODE_IN_TEXT.search(text):
        return text

    def rep(m: "re.Match[str]") -> str:
        code = m.group(0)
        pid = paste_id(code)
        pastes[pid] = code
        return (f"[The user pasted a Path of Building code: {pid} ({_paste_label(code)}, {len(code):,} characters, "
                f"kept by PoeGoat). Pass reference \"{pid}\" to diff_builds / suggest_respec to read it; "
                "never write the code itself.]")
    return POB_CODE_IN_TEXT.sub(rep, text)


def shelve_history(messages: List[Dict[str, Any]], pastes: Dict[str, str]) -> List[Dict[str, Any]]:
    """Copy of the history with PoB codes swapped for placeholders (user text and tool inputs)."""
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            m = dict(m, content=shelve_codes(c, pastes))
        elif isinstance(c, list):
            nc = []
            for b in c:
                if isinstance(b, dict) and b.get("type") == "text":
                    b = dict(b, text=shelve_codes(b.get("text", ""), pastes))
                elif isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                    inp = {}
                    for k, v in b["input"].items():
                        if isinstance(v, str) and POB_CODE_IN_TEXT.fullmatch(v.strip()):
                            pastes[paste_id(v.strip())] = v.strip()
                            v = paste_id(v.strip())
                        inp[k] = v
                    b = dict(b, input=inp)
                nc.append(b)
            m = dict(m, content=nc)
        out.append(m)
    return out


def strip_old_thinking(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copy of the history with thinking/redacted_thinking blocks removed from assistant turns."""
    out: List[Dict[str, Any]] = []
    for m in messages:
        c = m.get("content")
        if m.get("role") == "assistant" and isinstance(c, list):
            kept = [b for b in c if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))]
            if not kept:
                kept = [{"type": "text", "text": "(no text)"}]
            m = {**m, "content": kept}
        out.append(m)
    return out


class ChatSession:
    def __init__(self, ctx: Any, client: ClaudeClient, key_for_redaction: Callable[[], Optional[str]],
                 tools: Optional[ToolRunner] = None, run_async: bool = True,
                 today: Callable[[], str] = lambda: _dt.date.today().isoformat()):
        self.ctx = ctx
        self.client = client
        self.tools = tools or ToolRunner(ctx)
        self.key = key_for_redaction
        self.run_async = run_async
        self.today = today
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self.api_messages: List[Dict[str, Any]] = []
        self.ui: List[Dict[str, Any]] = []
        self.busy = False
        self.status = ""
        self.version = 0
        self._run_gen = 0
        self.gen = 0                     # bumped by clear(): a running answer then writes nowhere
        self.last_request: Optional[Dict[str, Any]] = None     # for tests: the last body sent
        self.chat_id: Optional[int] = None                     # saved chat being continued (None = new)
        self.title = ""
        self.pastes: Dict[str, str] = {}                       # paste:<id> -> PoB code, shared with the tools
        if hasattr(self.tools, "pastes"):
            self.tools.pastes = self.pastes

    # ------------------------------------------------------------------ public
    def model(self) -> str:
        m = self.ctx.storage.get_settings().get("claude_model") or DEFAULT_MODEL
        return m if m in MODEL_IDS else DEFAULT_MODEL

    def system_prompt(self) -> str:
        s = self.ctx.storage.get_settings()
        return SYSTEM_TEMPLATE.format(today=self.today(), league=s.get("league"), max_searches=MAX_SEARCHES,
                                      profile=profile_summary(self.ctx.trade))

    def send(self, text: str, images: Any = None) -> Dict[str, Any]:
        text = (text or "").strip()
        imgs = clean_images(images)
        if not text and not imgs:
            raise ValueError("Type a question first.")
        with self._lock:
            if self.busy:
                raise ValueError("Claude is still answering. Wait, or press Stop.")
            self.busy, self.status = True, "Thinking…"
            self._cancel.clear()
            parts: List[Dict[str, Any]] = [{"type": "image", "media_type": im["media_type"], "data": im["data"]}
                                           for im in imgs]
            if text:
                parts.append({"type": "text", "text": text})
            self.ui.append({"role": "user", "parts": parts})
            self.ui.append({"role": "assistant", "parts": []})
            self._bump()
        if self.run_async:
            threading.Thread(target=self._run, args=(user_content(shelve_codes(text, self.pastes), imgs),), daemon=True, name="ask-claude").start()
        else:
            self._run(user_content(shelve_codes(text, self.pastes), imgs))
        return self.poll()

    def stop(self) -> Dict[str, Any]:
        self._cancel.set()
        with self._lock:
            if self.busy:
                self.status = "Stopping…"
                self._bump()
        return self.poll()

    def clear(self) -> Dict[str, Any]:
        """New chat: forget the conversation in memory (a saved chat stays saved)."""
        self._cancel.set()
        with self._lock:
            self.api_messages, self.ui, self.status = [], [], ""
            self.chat_id, self.title = None, ""
            self.pastes.clear()
            self.gen += 1
            self._bump()
        return self.poll()

    def poll(self) -> Dict[str, Any]:
        with self._lock:
            return {"busy": self.busy, "status": self.status, "version": self.version,
                    "messages": copy.deepcopy(self.ui), "model": self.model(), "chat_id": self.chat_id,
                    "title": self.title, "saving": self.saving()}

    # ------------------------------------------------------------------ saved chats (v0.4.6)
    def saving(self) -> bool:
        return bool(self.ctx.storage.get_settings().get("save_chats", True))

    def _redacted(self, obj: Any) -> Any:
        key = self.key()
        if not key:
            return obj
        return json.loads(redact(json.dumps(obj, default=str), key))

    def _persist(self) -> None:
        """Save the conversation (called with the lock held, after each question). Thinking blocks are
        stripped (their signatures belong to that request) and the key is redacted from everything."""
        if not self.saving() or not self.ui:
            return
        if not self.title:
            first = next((p.get("text", "") for m in self.ui if m["role"] == "user" for p in m["parts"]
                          if p.get("type", "text") == "text"), "")
            first = POB_CODE_IN_TEXT.sub("(PoB code)", first).strip()
            self.title = make_title(first) if first else "Screenshot"
        try:
            self.chat_id = self.ctx.storage.save_chat(self.chat_id, redact(self.title, self.key()),
                                                      self._redacted(strip_old_thinking(self.api_messages)),
                                                      self._redacted(self.ui), self.model())
        except Exception as e:                    # a full disk must not break the chat
            applog.log.warning("Could not save the chat: %s", e.__class__.__name__)

    def list_chats(self) -> Dict[str, Any]:
        return {"chats": self.ctx.storage.list_chats(), "current": self.chat_id, "saving": self.saving()}

    def open_chat(self, chat_id: int) -> Dict[str, Any]:
        with self._lock:
            if self.busy:
                raise ValueError("Claude is still answering. Wait, or press Stop.")
            c = self.ctx.storage.get_chat(int(chat_id))
            if not c:
                raise ValueError("That chat doesn't exist any more.")
            self.ui, self.status = c["ui"], ""
            self.pastes.clear()
            for m in self.ui:                              # the codes themselves live in the transcript
                for p in m.get("parts", []) if m.get("role") == "user" else []:
                    shelve_codes(p.get("text", "") if p.get("type", "text") == "text" else "", self.pastes)
            self.api_messages = shelve_history(strip_old_thinking(c["api_messages"]), self.pastes)
            self.chat_id, self.title = c["id"], c["title"]
            self.gen += 1
            self._bump()
        return self.poll()

    def rename_chat(self, chat_id: int, title: str) -> Dict[str, Any]:
        self.ctx.storage.rename_chat(int(chat_id), title)
        with self._lock:
            if self.chat_id == int(chat_id):
                self.title = " ".join(str(title).split())[:120]
                self._bump()
        return self.list_chats()

    def delete_chat(self, chat_id: int) -> Dict[str, Any]:
        self.ctx.storage.delete_chat(int(chat_id))
        if self.chat_id == int(chat_id):
            self.clear()
        return self.list_chats()

    def delete_all_chats(self) -> Dict[str, Any]:
        n = self.ctx.storage.delete_all_chats()
        if self.chat_id is not None:
            self.clear()
        out = self.list_chats()
        out["deleted"] = n
        return out

    # ------------------------------------------------------------------ internals
    def _bump(self) -> None:
        self.version += 1

    def _cur(self) -> Dict[str, Any]:
        if self._run_gen != self.gen or not self.ui:
            return {"role": "assistant", "parts": []}        # cleared meanwhile: discard
        return self.ui[-1]

    def _append_text(self, t: str) -> None:
        with self._lock:
            parts = self._cur()["parts"]
            if parts and parts[-1]["type"] == "text":
                parts[-1]["text"] += t
            else:
                parts.append({"type": "text", "text": t})
            self._bump()

    def _set_status(self, s: str) -> None:
        with self._lock:
            self.status = s
            self._bump()

    def _run(self, text: Any) -> None:
        """`text` is the question's API content: a string, or image blocks followed by a text block."""
        self._run_gen = self.gen
        snapshot = list(self.api_messages)
        # Earlier turns go back WITHOUT their thinking blocks: their signatures are bound to the exact
        # conversation they came from, and the system prompt changes when the build is synced, the model
        # is switched or a question ended early. The API accepts past turns without thinking.
        msgs = shelve_history(strip_old_thinking(snapshot), self.pastes) + [{"role": "user", "content": copy.deepcopy(text)}]
        system = self.system_prompt()
        if hasattr(self.tools, "begin_question"):
            self.tools.begin_question()                   # resets the per-question search budget
        try:
            answered, why = False, "the answer ended without a summary."
            for step in range(MAX_STEPS):
                if self._cancel.is_set():
                    raise ClaudeApiError("stopped", "Stopped.")
                body = {"model": self.model(), "max_tokens": MAX_TOKENS, "system": system,
                        "messages": msgs, "tools": self.tools.definitions()}
                last = step == MAX_STEPS - 1
                if last:
                    body["tool_choice"] = {"type": "none"}        # last step: answer in words
                self.last_request = body
                self._set_status("Thinking…" if step == 0 else "Reading the results…")
                msg = self.client.stream(body, on_text=self._append_text, cancel=self._cancel)
                content = msg["content"]
                uses = [b for b in content if b.get("type") == "tool_use"]
                if msg.get("stop_reason") != "tool_use" or not uses or last:
                    kept = [b for b in content if b.get("type") != "tool_use"]   # tools can't run any more
                    if msg.get("stop_reason") == "max_tokens" and not _has_text(kept):
                        kept = []                                 # only thinking / a half-written tool call
                    if kept:
                        msgs = msgs + [{"role": "assistant", "content": kept}]
                    if msg.get("stop_reason") == "max_tokens":
                        if _has_text(kept):
                            self._append_text("\n\n*(Answer cut off: it hit the length limit. Ask me to continue.)*")
                            answered = True
                        else:   # nothing usable (e.g. a tool call too long to finish): get a written answer instead
                            why = "the last step ran out of room before it finished, so answer in words now."
                            answered = False
                    else:
                        answered = _has_text(kept) and not (uses and last)
                    if uses and last:
                        why = f"the {MAX_STEPS}-step limit for one question is reached."
                    break
                msgs = msgs + [{"role": "assistant", "content": content}]
                results = []
                for b in uses:
                    if self._cancel.is_set():
                        raise ClaudeApiError("stopped", "Stopped.")
                    results.append(self._run_tool(b))
                msgs = msgs + [{"role": "user", "content": results}]
            if not answered:
                msgs = self._final_answer(msgs, system, why)
            with self._lock:
                if self._run_gen == self.gen:
                    self.api_messages = msgs
        except ClaudeApiError as e:
            with self._lock:
                if self._run_gen != self.gen:
                    return
                if e.kind == "stopped":
                    # keep the question in the history with a placeholder answer, so the next one makes sense
                    self.api_messages = snapshot + [{"role": "user", "content": text},
                                                    {"role": "assistant", "content": "(The user stopped this answer.)"}]
                    self._cur()["parts"].append({"type": "note", "text": "Stopped."})
                else:
                    self.api_messages = snapshot                  # drop the failed question; it can be re-sent
                    self._cur()["parts"].append({"type": "error", "kind": e.kind, "text": redact(str(e), self.key())})
                self._bump()
        except Exception as e:                                    # never leave the page spinning
            applog.log.error("Ask Claude failed: %s", redact(f"{e.__class__.__name__}: {e}", self.key()))
            with self._lock:
                if self._run_gen == self.gen:
                    self.api_messages = snapshot
                self._cur()["parts"].append({"type": "error", "kind": "bug",
                                             "text": redact(f"Something went wrong ({e.__class__.__name__}). "
                                                            "Try again; details are in the log.", self.key())})
                self._bump()
        finally:
            with self._lock:
                self.busy, self.status = False, ""
                if self._run_gen == self.gen:
                    self._persist()
                self._bump()

    def _final_answer(self, msgs: List[Dict[str, Any]], system: str, why: str) -> List[Dict[str, Any]]:
        """One last call with tools off so the question always ends with a summary and recommendation."""
        if self._cancel.is_set():
            raise ClaudeApiError("stopped", "Stopped.")
        nudge = {"type": "text", "text": FINAL_NUDGE.format(why=why)}
        if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
            msgs = msgs[:-1] + [{"role": "user", "content": list(msgs[-1]["content"]) + [nudge]}]
        elif msgs and msgs[-1]["role"] == "user":
            msgs = msgs[:-1] + [{"role": "user", "content": [{"type": "text", "text": str(msgs[-1]["content"])}, nudge]}]
        else:
            msgs = msgs + [{"role": "user", "content": [nudge]}]
        body = {"model": self.model(), "max_tokens": MAX_TOKENS, "system": system, "messages": msgs,
                "tools": self.tools.definitions(), "tool_choice": {"type": "none"}}
        self.last_request = body
        self._set_status("Writing the answer…")
        applog.log.info("Ask Claude: asking for a final answer (%s)", why)
        with self._lock:
            parts = self._cur()["parts"]
            if parts and parts[-1]["type"] == "text":
                parts.append({"type": "text", "text": ""})        # start a fresh paragraph after the tool cards
        msg = self.client.stream(body, on_text=self._append_text, cancel=self._cancel)
        kept = [b for b in msg["content"] if b.get("type") != "tool_use"]
        if _has_text(kept):
            return msgs + [{"role": "assistant", "content": kept}]
        with self._lock:
            self._cur()["parts"].append({"type": "note", "text": STOPPED_EARLY})
            self._bump()
        return msgs + [{"role": "assistant", "content": "(No final answer.)"}]

    def _run_tool(self, block: Dict[str, Any]) -> Dict[str, Any]:
        name, args = block.get("name"), block.get("input") or {}
        part = {"type": "tool", "id": block.get("id"), "name": name, "input": args, "status": "running"}
        with self._lock:
            self._cur()["parts"].append(part)
            self.status = TOOL_PROGRESS.get(name, "Working…")
            self._bump()
        t0 = time.monotonic()
        content, is_error, card = self.tools.run(name, args, progress=self._set_status)
        with self._lock:
            part.update(status="error" if is_error else "done", card=card, ms=int((time.monotonic() - t0) * 1000))
            if is_error:
                part["error"] = content[:300]
            self._bump()
        res = {"type": "tool_result", "tool_use_id": block.get("id"), "content": content}
        if is_error:
            res["is_error"] = True
        return res
