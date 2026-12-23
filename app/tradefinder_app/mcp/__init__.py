"""PoeGoat as a connector for the Claude desktop app (v0.5.0).

The Claude app starts ``poegoat-mcp.exe`` (stdio_server.py) as a local MCP server. That small process has no
state of its own: it forwards every tool call to the running PoeGoat over a local bridge (bridge.py), so
Claude uses the same signed-in trade session, Path of Building engine and character data as the app.

  Claude app  --stdio/JSON-RPC-->  poegoat-mcp.exe  --HTTP 127.0.0.1 + token-->  PoeGoat (bridge.py)

desktop_config.py adds or removes PoeGoat in the Claude app's claude_desktop_config.json.
"""
