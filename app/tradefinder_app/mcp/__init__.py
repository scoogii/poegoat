"""How Claude Code reaches PoeGoat's tools when Ask Claude runs on the user's Claude plan (v0.6.0).

  PoeGoat --starts--> claude -p --starts--> poegoat-mcp.exe --HTTP 127.0.0.1 + token--> PoeGoat (bridge.py)

Internal plumbing only. The v0.5.0 connector for the Claude desktop app is gone; desktop_config.py removes the
entry it added to that app's settings.
"""
