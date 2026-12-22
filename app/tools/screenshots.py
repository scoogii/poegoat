"""Capture UI screenshots from the demo server with headless Chromium (Playwright).

  python tools/screenshots.py [--chrome /path/to/chrome]
Writes screenshots/*.png at 1440x900; the Trade Finder ones also at 1000x860 (*-narrow.png).
"""
import argparse
import json
import os
import shutil
import sys
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tradefinder_app.ui.demo_server import serve  # noqa: E402

OUT = ROOT / "screenshots"


def clean(page):
    page.evaluate("document.querySelectorAll('.toast').forEach(t=>t.remove()); document.querySelector('#content').scrollTo(0,0)")


def trade_shots(page, ctx, url, sfx):
    """Trade Finder: cleared, "Fill from my build" open, stat filters filled, running, results with a card open."""
    shot = lambda name: page.screenshot(path=str(OUT / f"{name}{sfx}.png"))
    tr = ctx.trade.transport
    page.goto(url + "#trade"); page.wait_for_selector("#f-slot option", state="attached"); time.sleep(0.4)
    page.click("#btn-clear"); time.sleep(0.3); clean(page); shot("02-trade-cleared")
    page.click("#btn-fill"); page.wait_for_selector("#fill-menu:not([hidden])"); time.sleep(0.3); shot("02a-trade-fill-from-build")
    page.click('#fill-menu [data-chip="ring2"]'); time.sleep(0.3)
    page.click("#sec-trade .fsec-toggle"); page.fill('[data-f="price_max"]', "60"); time.sleep(0.2)
    page.hover("#stat-groups .why-i"); time.sleep(0.3)
    clean(page); page.hover("#stat-groups .why-i"); time.sleep(0.3); shot("02b-trade-stat-filters")
    # Running: the search window is full (4 of 4 allowed per 10 s), so the search waits with a countdown
    ctx.trade.cache.clear()
    for _ in range(4):
        ctx.trade.scheduler.request("search", "POST", "/api/trade2/search/poe2/x", {"query": {"stats": [], "filters": {}}})
    tr.latency = 2.5
    page.click("#btn-search")
    page.wait_for_selector("#search-countdown:not([hidden])", timeout=20000); time.sleep(1.1)
    clean(page); page.click("#btn-filters"); time.sleep(0.2); shot("02c-trade-running")
    tr.latency = 0.25
    page.wait_for_selector(".result", timeout=60000); time.sleep(0.6)
    # a click on the card's background (not a button) opens "Why"
    box = page.locator(".result").first.locator(".tip-head").bounding_box()
    page.mouse.click(box["x"] + 8, box["y"] + box["height"] / 2); time.sleep(0.3)
    assert page.evaluate("document.querySelector('.result').classList.contains('open')"), "card click didn't expand"
    clean(page); shot("03-trade-results-expanded")
    # Best for my build: "Optimising for" opened (the weights, each editable)
    assert page.evaluate("document.querySelector('#f-sort').value") == "best", "Fill from my build should pick Best"
    page.click("#opt-line summary"); time.sleep(0.3)
    clean(page); shot("03c-trade-best-weights")
    page.click("#opt-line summary"); time.sleep(0.2)
    page.click("#btn-filters")


def tree_shots(page, ctx, url, sfx):
    """v0.4.6 Character tabs: Passive tree, Compare (vs a reference build, with PoB respec suggestions when
    Path of Building is available), and the snapshots diff."""
    shot = lambda name: page.screenshot(path=str(OUT / f"{name}{sfx}.png"))
    page.goto(url + "#character"); page.wait_for_selector(".hero"); time.sleep(0.3)
    page.click('[data-ctab="tree"]'); page.wait_for_selector(".areas"); time.sleep(0.4)
    clean(page); shot("11-character-passive-tree")
    page.click('[data-ctab="compare"]'); page.wait_for_selector("#cmp-other"); time.sleep(0.3)
    refs = page.evaluate("[...document.querySelectorAll('#cmp-other option')].map(o => o.value).filter(v => v.startsWith('ref:'))")
    page.select_option("#cmp-other", refs[-1]); page.click("#cmp-go")
    page.wait_for_selector(".diff-head", timeout=60000); time.sleep(0.5)
    clean(page); shot("12-compare")
    page.evaluate("document.querySelector('.diff-stats').scrollIntoView({block: 'start'})"); time.sleep(0.3)
    shot("12a-compare-stats-skills")
    if ctx.pob.engine.available:
        page.evaluate("document.querySelector('.diff-head').scrollIntoView({block: 'start'})")
        page.click("#copy-pob"); page.wait_for_selector(".respec-card", timeout=240000); time.sleep(0.5)
        page.evaluate("document.querySelector('.diff-head').scrollIntoView({block: 'start'})"); time.sleep(0.3)
        clean(page); shot("12b-compare-respec-suggestions")
    # snapshots: tick the oldest and the newest, compare
    page.evaluate("document.querySelector('#content').scrollTo(0, 0)")
    boxes = page.locator("[data-snap]:not([disabled])")
    n = boxes.count()
    if n >= 2:
        boxes.nth(0).check(); boxes.nth(n - 1).check(); page.click("#cmp-snaps")
        page.wait_for_function("document.querySelector('.diff-head h2') && document.querySelector('.diff-head h2').textContent.includes('Snapshot')", timeout=60000)
        time.sleep(0.4); page.evaluate("document.querySelector('#content').scrollTo(0, 0)"); clean(page)
        shot("13-snapshots-diff")
    page.click('[data-ctab="overview"]'); page.wait_for_selector(".hero")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=shutil.which("google-chrome") or shutil.which("chromium"))
    ap.add_argument("--port", type=int, default=8790)
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    OUT.mkdir(exist_ok=True)
    httpd, ctx, url = serve(a.port, block=False)
    with sync_playwright() as p:
        kw = {"executable_path": a.chrome} if a.chrome else {}
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        shot = lambda name: page.screenshot(path=str(OUT / f"{name}.png"))

        page.goto(url + "#character"); page.wait_for_selector(".hero"); time.sleep(0.4); shot("01-character")
        page.evaluate("document.querySelector('#content').scrollTo(0, 99999)"); time.sleep(0.3); shot("01b-character-needs-refs")

        # Trade Finder (laid out like the trade site), at 1440x900 and in a smaller ~1000x860 window
        tr = ctx.trade.transport
        tr.add_extra_listings()
        trade_shots(page, ctx, url, "")
        small = browser.new_page(viewport={"width": 1000, "height": 860}, device_scale_factor=1)
        trade_shots(small, ctx, url, "-narrow")
        small.close()

        # Cancelled: Esc during "Load more" keeps the listings already scored (a broader ring search: 20 listings)
        page.goto(url + "#trade"); page.wait_for_selector("#f-slot option", state="attached"); time.sleep(0.3)
        page.evaluate("""() => { T.f.keep_caps = false; applyRequest({slot: 'ring', keep_caps: false, stats: [{key: 'life', min: 40}]}); startSearch(); }""")
        page.wait_for_selector("#btn-more", timeout=30000); time.sleep(0.4)
        tr.latency = 6
        page.click("#btn-more"); page.wait_for_selector("#search-status:not([hidden])"); time.sleep(0.8)
        page.keyboard.press("Escape"); page.wait_for_selector(".banner.b-cancel", timeout=5000); time.sleep(0.4)
        tr.latency = 0.25
        clean(page); page.evaluate("document.querySelector('#results-bar').scrollIntoView({block: 'start'})"); time.sleep(0.2)
        shot("03b-trade-cancelled")

        page.goto(url + "#prices"); page.wait_for_selector(".hist"); time.sleep(0.3)
        page.fill("#pc-text", "Item Class: Belts\nRarity: Unique\nHeadhunter\nHeavy Belt"); page.click("#btn-pc-check"); time.sleep(0.6)
        shot("04-price-check")

        page.goto(url + "#settings"); page.wait_for_selector("#btn-save-settings"); time.sleep(0.3); shot("05-settings")
        page.evaluate("document.querySelector('#claude-settings').scrollIntoView({block:'start'})"); time.sleep(0.3)
        shot("05b-settings-claude-build")

        # What-if plan tray: a listing from the search above + an amulet without Dex (one violation)
        page.goto(url + "#trade"); page.wait_for_selector("#f-slot option", state="attached")
        page.evaluate("""async () => { await backend.call('plan_clear');
            await backend.call('plan_add', {change: {slot: 'Amulet', label: 'Amulet → Plain Charm (Jade Amulet)',
              item: 'Item Class: Amulets\\nRarity: Rare\\nPlain Charm\\nJade Amulet\\n--------\\n+150 to maximum Life\\n+23% to Fire Resistance\\n+20% to Chaos Resistance'}}); }""")
        page.click("#btn-typeit"); page.fill("#req-text", "ring 80 life, chaos 10 under 50 ex"); page.press("#req-text", "Enter")
        page.wait_for_selector(".result", timeout=30000); time.sleep(0.4)
        page.click(".result:nth-child(1) [data-act=plan]"); page.wait_for_selector(".plan-sheet"); time.sleep(0.5)
        page.click("#btn-filters"); clean(page); time.sleep(0.2); shot("08-plan-tray")
        page.click("#btn-filters"); page.click("#btn-typeit")

        # Ask Claude: a mocked conversation (fake api.anthropic.com) with a trade card and a plan card
        page.evaluate("backend.call('plan_clear')")
        page.goto(url + "#claude"); page.wait_for_selector("#chat-text"); time.sleep(0.3); shot("09a-ask-claude-empty")
        page.fill("#chat-text", "Find a ring that fixes my chaos res under 100 ex"); page.click("#chat-send")
        page.wait_for_selector(".tool.running", timeout=15000); time.sleep(0.2)
        page.wait_for_function("document.querySelectorAll('.tool.done').length >= 2 && !document.querySelector('.chat-status')", timeout=60000)
        time.sleep(0.4); page.evaluate("document.querySelectorAll('.toast').forEach(t=>t.remove())")
        page.evaluate("document.querySelector('#chat-log').scrollTo(0, 0)"); time.sleep(0.2); shot("09-ask-claude")
        page.evaluate("document.querySelector('#chat-log').scrollTo(0, 99999)"); time.sleep(0.2); shot("09b-ask-claude-plan")

        # v0.4.6: saved chats list + mic button (the demo shows the mic; it only presses Win+H on Windows)
        page.evaluate("document.querySelector('#chat-log').scrollTo(0, 0)"); time.sleep(0.2)
        page.wait_for_selector("#cl-items .cl-item"); time.sleep(0.3); shot("09c-ask-claude-chats")
        small = browser.new_page(viewport={"width": 1000, "height": 860}, device_scale_factor=1)
        small.goto(url + "#claude"); small.wait_for_selector("#cl-items .cl-item"); time.sleep(0.4)
        small.click('#cl-items [data-open]'); time.sleep(0.5)
        small.screenshot(path=str(OUT / "09c-ask-claude-chats-narrow.png"))
        small.close()
        tree_shots(page, ctx, url, "")
        small = browser.new_page(viewport={"width": 1000, "height": 860}, device_scale_factor=1)
        tree_shots(small, ctx, url, "-narrow")
        small.close()

        # Setup prompt when there is no key
        page.evaluate("backend.call('claude_remove_key')")
        page.goto(url + "#settings"); page.goto(url + "#claude"); page.wait_for_selector(".claude-setup"); time.sleep(0.3)
        shot("10-ask-claude-setup")

        page.goto(url + "#character"); page.wait_for_selector(".hero"); page.click("#btn-sync"); time.sleep(0.4); shot("06-sync-dialog")
        page.keyboard.press("Escape")
        # no reference builds: inline how-to instead of a column of dashes
        page.evaluate("""async () => { const c = await backend.call('character');
            for (const r of c.refs) await backend.call('remove_reference', {name: r.name}); }""")
        page.goto(url + "#trade"); page.goto(url + "#character"); page.reload(); page.wait_for_selector(".refs-prompt"); time.sleep(0.3)
        shot("01c-character-no-refs")

        tip = ctx.prices.check_text("Item Class: Belts\nRarity: Unique\nHeadhunter\nHeavy Belt", record=False).to_dict()
        tp = browser.new_page(viewport={"width": 520, "height": 160}, device_scale_factor=2)
        tp.goto(url + "tooltip.html#" + urllib.parse.quote(json.dumps(tip))); time.sleep(0.3)
        # show it over a dark, game-like backdrop like it would appear in game
        tp.evaluate("document.body.style.cssText='background:linear-gradient(135deg,#2b2418,#0f1113);padding:24px;width:520px;height:160px;box-sizing:border-box'")
        tp.screenshot(path=str(OUT / "07-ingame-tooltip.png"))
        browser.close()
    httpd.shutdown()
    print("\n".join(str(p) for p in sorted(OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
