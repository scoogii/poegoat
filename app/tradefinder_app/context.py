"""Wires the modules together. Used by the real GUI and by the demo server."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

from . import GITHUB_REPO, __version__, applog, paths
from .pricecheck.service import PriceCheckService
from .scoring.adapter import ScorerAdapter
from .service import TradeFinderService
from .storage import Storage
from .trade.transport import Transport
from .updater import Updater


class Shell(Protocol):
    """What the GUI layer provides. Real: pywebview windows. Demo: no-ops."""
    def open_url(self, url: str, where: str) -> str: ...
    def open_signin(self) -> Dict[str, Any]: ...
    def signin_status(self) -> Dict[str, Any]: ...
    def sign_out(self) -> Dict[str, Any]: ...
    def read_clipboard(self) -> Dict[str, Any]: ...
    def copy_text(self, text: str) -> bool: ...
    def restart_hotkey(self) -> Dict[str, Any]: ...
    def quit_app(self) -> None: ...


@dataclass
class AppContext:
    storage: Storage
    trade: TradeFinderService
    prices: PriceCheckService
    scorer: ScorerAdapter
    updater: Optional[Updater] = None
    keys: Any = None                  # assistant.keystore.KeyStore (Ask Claude API key)
    claude: Any = None                # assistant.chat.ChatSession (one conversation per session)
    connector: Any = None             # mcp.connector.DesktopConnector (PoeGoat's tools in the Claude desktop app)
    shell: Any = None
    pob: Any = None                   # pobcompare.PobService (Path of Building's engine, headless)
    tree: Any = None                  # treeservice.TreeService (passive tree, diffs, respec; v0.4.6)
    demo: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)

    def close(self) -> None:
        """Release the database and log file. Safe to call more than once."""
        try:
            if self.pob is not None:
                self.pob.engine.stop()
            if self.connector is not None:
                self.connector.shutdown()
            if self.claude is not None:
                self.claude.shutdown()
            self.storage.close()
        finally:
            applog.shutdown()


def build_context(transport: Transport, data_dir: Optional[Path] = None, *, demo: bool = False,
                  scorer: Optional[ScorerAdapter] = None, ninja_fetcher=None,
                  intervals: Optional[Dict[str, float]] = None, keystore=None, claude_opener=None) -> AppContext:
    d = Path(data_dir) if data_dir else paths.data_dir()
    d.mkdir(parents=True, exist_ok=True)
    storage = Storage(d / "tradefinder.sqlite3")
    applog.setup(d, debug=bool(storage.get_settings().get("debug_logging")))
    sc = scorer or ScorerAdapter()
    sc.configure_refs(d / "refs")
    trade = TradeFinderService(storage, transport, sc, intervals=intervals)
    prices = PriceCheckService(d / "ninja_cache.json", storage.get_settings, fetcher=ninja_fetcher,
                               history_sink=storage.add_price_check)
    trade.rates.prices = prices          # budget filter, scorer and Ask Claude share these rates
    trade._apply_rates()
    updater = Updater(__version__, GITHUB_REPO, d / "update_check.json", enabled=False if demo else None)
    from .assistant.chat import ChatSession
    from .assistant.claude_api import ClaudeClient
    from .assistant.keystore import KeyStore
    keys = keystore or KeyStore(d)
    ctx = AppContext(storage=storage, trade=trade, prices=prices, scorer=sc, updater=updater, demo=demo, keys=keys)
    from .assistant.claude_code import ClaudeCode
    ctx.claude = ChatSession(ctx, ClaudeClient(keys.get, opener=claude_opener), keys.get,
                             code=ClaudeCode(d / "claude-code"), data_dir=d)
    from .mcp.connector import DesktopConnector
    ctx.connector = DesktopConnector(ctx, d)
    from .pobcompare import PobService
    ctx.pob = PobService(trade)               # starts LuaJIT only when first asked for a number
    trade.pob_weights = ctx.pob.weapon_weights  # "Best for my build" weapon weights from PoB (falls back itself)
    from .treeservice import TreeService
    ctx.tree = TreeService(trade, ctx.pob)
    return ctx
