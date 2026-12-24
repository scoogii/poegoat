# Security

## How auto-update is protected

PoeGoat updates itself from this repository's GitHub Releases (`app/tradefinder_app/updater.py`). There is no extra signing key and no other server.

1. **Version check.** The app asks `https://api.github.com/repos/<owner>/<repo>/releases/latest` over HTTPS. It checks at most every 6 hours, plus at most once a minute when you click "Check for updates". GitHub allows 60 unauthenticated requests an hour.
2. **Assets.** The app accepts only two files from that release:
   - `PoeGoat-Setup-<same version as the tag>.exe`
   - `SHA256SUMS.txt`

   Both links must be `https://github.com/<owner>/<repo>/releases/download/...`.
3. **Host allowlist.** Downloads go over HTTPS only. Every redirect hop must stay on GitHub:
   - `github.com`
   - `objects.githubusercontent.com`
   - `release-assets.githubusercontent.com`
   - `github-releases.githubusercontent.com`

   The app refuses any other host, plain HTTP, credentials in the URL and non-standard ports.
4. **Checksum.** The installer's SHA-256 must match its line in `SHA256SUMS.txt`. If it doesn't, the file is deleted and nothing runs.
5. **Install.** Only the verified file is started, with `/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /UPDATED=1`. The installer is per-user and never asks for admin rights.

### What this protects against, and what it doesn't

**It protects against:**
- Tampering in transit (HTTPS).
- Corrupted or partial downloads (SHA-256).
- Being redirected to a non-GitHub host.
- Installing an asset that belongs to a different repository or a different version.

**It relies on:**
- The security of the GitHub account and repository that publish releases.
- GitHub Actions, which builds every release from the tagged source.

Anyone who can publish a release in this repository can ship an update. The checksum file sits in the same release, so it proves integrity, not authorship.

**To keep that safe:**
- Use 2FA on the GitHub account. A passkey or security key is best.
- Don't add collaborators with write access casually.
- Optionally, protect `v*` tags under *Settings → Rules → Rulesets*.
- The release workflow only has `contents: write` on its own repository, and every third-party action is pinned to a commit SHA.

### Later: code signing

The installer and `PoeGoat.exe` are not Authenticode-signed yet. That's why Windows SmartScreen shows "Windows protected your PC" until a release has built up reputation.

Signing can be added later without changing the updater. Options:
- **Azure Trusted Signing**, about US$10/month. GitHub Action: `azure/trusted-signing-action`.
- An OV/EV code-signing certificate.

To add it, sign `app/dist/PoeGoat/PoeGoat.exe` after PyInstaller, and the setup file after Inno Setup (`SignTool=` in `installer/poegoat.iss`), both in `installer/build_windows.ps1`. The updater could then also check the signature before it runs the installer.

## PoeGoat in the Claude desktop app

Off until you turn it on in **Settings → Use PoeGoat in the Claude app**. While it's on:
- PoeGoat listens on `127.0.0.1` only, on a random port. Every request needs a random key that changes each time PoeGoat starts, and requests from web pages are refused.
- The Claude app starts `poegoat-mcp.exe`, which reads that key from `%LOCALAPPDATA%\PoeGoat\mcp-desktop.json` in your Windows profile. Other programs running as your Windows user could read it too, as they could the rest of your profile.
- The tools read, search and calculate. None of them buys, whispers, travels or touches the game, and none returns your cookies or sign-in.
- What a tool returns (your build, listings, prices) goes to Claude as part of your chat there.

## What the app stores

Everything stays on your PC, in `%LOCALAPPDATA%\PoeGoat`:
- your PoB code;
- settings;
- searches and the what-if plan;
- price history;
- the WebView2 sign-in profile (`webview-profile`, WebView2's own cookie store);
- logs (`logs\poegoat.log`, 1 MB × 3, rotated). Anything cookie- or key-shaped is scrubbed from every line, and response bodies are not logged. Only with **Settings → Debug logging** on, the last raw trade search is saved to `logs\last_fetch.json`, with seller account and character names replaced by `<redacted>`.

PoeGoat never sees or stores your pathofexile.com password, and never reads cookie values. (To notice a login it checks, inside the sign-in page, whether `/my-account` loads and whether a cookie *named* `POETOKEN` exists; the value never leaves the page.) Listing tokens and whisper strings from the trade API are removed before anything is saved.

## Ask Claude API key

Ask Claude is optional and uses the user's own Claude API key (`app/tradefinder_app/assistant/`).

- **Storage:** Windows Credential Manager through the `keyring` package (service `PoeGoat`, user `anthropic-api-key`). If keyring can't be used, a file `claude_key.dpapi` encrypted with Windows DPAPI (`CryptProtectData`, current-user scope, extra entropy). Never in SQLite, the settings JSON, logs, diagnostics or the page: the UI only receives `sk-ant-…<last 4>`. **Remove key** deletes both.
- **Where it is sent:** only `https://api.anthropic.com` (`x-api-key` header, `anthropic-version: 2023-06-01`). The client refuses any other host and never follows redirects, so the header can't be forwarded elsewhere. A new key is checked with `GET /v1/models/{model}` (costs nothing) and not stored if Anthropic rejects it.
- **No leaks in errors:** error messages are built from Anthropic's error type, not from request objects, and every error string and log line is passed through a scrubber that removes `sk-ant-…` values (tested in `tests/test_ask_claude.py`).
- **What goes to Anthropic:** the user's questions, a build summary (class, stats, blockers, slot needs) and tool results (listings with prices and scores, simulated stats, poe.ninja prices). Never cookies, the pathofexile.com session, the PoB code or account names.
- **What Claude can do:** only the read-only tools listed in `assistant/tools.py` (the respec tools calculate on a copy of the build in Path of Building; they never change your PoB code). `search_trade` uses the same rate-limited path as the Search button. No tool can buy, whisper, travel or change settings; the system prompt also tells Claude that buying is always the user's click.
- **Saved chats (v0.4.6):** by default each conversation is saved in the local SQLite database (`chats` table: title, timestamps, the transcript with tool cards, and the API messages without thinking blocks). Everything is passed through the same key scrubber before it is written, so the key is never stored even if it appears in a message (tested in `tests/test_saved_chats.py`). **Delete** / **Delete all** remove chats (Delete all also VACUUMs the database). With **Settings → Ask Claude → Save chats** off, nothing is written and the conversation is discarded when PoeGoat closes.
- **Voice typing (v0.4.6):** the 🎤 button presses Win+H (`keybd_event`) once per click, only on Windows and only while PoeGoat's own window is in the foreground, to start Windows' built-in voice typing in the chat box. PoeGoat never records or receives audio.

## Reporting a problem

Please open a GitHub issue. For anything sensitive, use *Security → Report a vulnerability* (private vulnerability reporting) on the repository instead of a public issue.
