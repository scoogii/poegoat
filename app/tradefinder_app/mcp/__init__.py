"""How Claude reaches PoeGoat's tools.

  PoeGoat --starts--> claude -p --starts--> poegoat-mcp.exe --HTTP 127.0.0.1 + token--> PoeGoat (bridge.py)
      Ask Claude on the user's Claude plan (v0.6.0), through Claude Code.
  Claude desktop app --starts--> poegoat-mcp.exe --desktop --HTTP 127.0.0.1 + token--> PoeGoat (connector.py)
      Off until the user turns it on in Settings (v0.7.0); desktop_config.py adds and removes the entry in that
      app's settings file.
"""
