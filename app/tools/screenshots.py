"""Capture UI screenshots from the demo server with headless Chromium (Playwright).

  python tools/screenshots.py [--chrome /path/to/chrome]
Writes screenshots/*.png at 1440x900.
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

        page.goto(url + "#trade"); page.wait_for_selector("#stat-list .stat-row")
        page.fill("#req-text", "ring 80 life, chaos 10 under 50 ex"); page.click("#btn-parse"); time.sleep(0.3)
        page.click("#btn-search")
        page.wait_for_selector(".toast.warn", timeout=15000); time.sleep(0.6)
        page.evaluate("document.querySelector('#content').scrollTo(0,0)"); shot("02-trade-rate-limited")
        page.wait_for_selector(".result", timeout=30000); time.sleep(0.5)
        page.click(".result:nth-child(2) .result-main .item-name"); time.sleep(0.4)
        page.evaluate("document.querySelectorAll('.toast').forEach(t=>t.remove()); document.querySelector('#content').scrollTo(0,0)"); time.sleep(0.2); shot("03-trade-results-expanded")

        page.goto(url + "#prices"); page.wait_for_selector(".hist"); time.sleep(0.3)
        page.fill("#pc-text", "Item Class: Belts\nRarity: Unique\nHeadhunter\nHeavy Belt"); page.click("#btn-pc-check"); time.sleep(0.6)
        shot("04-price-check")

        page.goto(url + "#settings"); page.wait_for_selector("#btn-save-settings"); time.sleep(0.3); shot("05-settings")
        page.evaluate("document.querySelector('#claude-settings').scrollIntoView({block:'start'})"); time.sleep(0.3)
        shot("05b-settings-claude-build")

        # What-if plan tray: a listing from the search above + an amulet without Dex (one violation)
        page.goto(url + "#trade"); page.wait_for_selector("#stat-list .stat-row")
        page.evaluate("""async () => { await backend.call('plan_clear');
            await backend.call('plan_add', {change: {slot: 'Amulet', label: 'Amulet → Plain Charm (Jade Amulet)',
              item: 'Item Class: Amulets\\nRarity: Rare\\nPlain Charm\\nJade Amulet\\n--------\\n+150 to maximum Life\\n+23% to Fire Resistance\\n+20% to Chaos Resistance'}}); }""")
        page.fill("#req-text", "ring 80 life, chaos 10 under 50 ex"); page.click("#btn-parse"); time.sleep(0.3)
        page.click("#btn-search"); page.wait_for_selector(".result", timeout=30000); time.sleep(0.4)
        page.click(".result:nth-child(1) [data-act=plan]"); page.wait_for_selector(".plan-sheet"); time.sleep(0.5)
        page.evaluate("document.querySelectorAll('.toast').forEach(t=>t.remove()); document.querySelector('#content').scrollTo(0,0)")
        time.sleep(0.2); shot("08-plan-tray")

        # Ask Claude: a mocked conversation (fake api.anthropic.com) with a trade card and a plan card
        page.evaluate("backend.call('plan_clear')")
        page.goto(url + "#claude"); page.wait_for_selector("#chat-text"); time.sleep(0.3); shot("09a-ask-claude-empty")
        page.fill("#chat-text", "Find a ring that fixes my chaos res under 100 ex"); page.click("#chat-send")
        page.wait_for_selector(".tool.running", timeout=15000); time.sleep(0.2)
        page.wait_for_function("document.querySelectorAll('.tool.done').length >= 2 && !document.querySelector('.chat-status')", timeout=60000)
        time.sleep(0.4); page.evaluate("document.querySelectorAll('.toast').forEach(t=>t.remove())")
        page.evaluate("document.querySelector('#chat-log').scrollTo(0, 0)"); time.sleep(0.2); shot("09-ask-claude")
        page.evaluate("document.querySelector('#chat-log').scrollTo(0, 99999)"); time.sleep(0.2); shot("09b-ask-claude-plan")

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
