"""Ask Claude: chat with Claude about your build, with tools wired to PoeGoat's own services.

  keystore.py   the user's Anthropic API key: Windows Credential Manager (keyring) or DPAPI file
  claude_api.py Messages API over urllib (streaming SSE), errors, model list
  tools.py      tool definitions + executor (build summary, slot needs, trade search, plan, prices)
  chat.py       one in-memory conversation per app session, tool loop, stop/clear
"""
