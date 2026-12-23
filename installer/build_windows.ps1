# Builds the PoeGoat Windows installer. Used by .github/workflows/release.yml and ci.yml
# (you don't need to run it yourself). Steps:
#   0. Path of Building + LuaJIT          -> app\vendor\pob (scripts/fetch_pob.py; pinned commits; skipped
#                                            if already fetched, e.g. by the workflow's own step)
#   1. PyInstaller (onedir)               -> app\dist\PoeGoat\PoeGoat.exe (+ _internal\pob)
#   2. bundle content check                (no demo/personal data, nothing missing)
#   3. packaged self-test                  (PoeGoat.exe --self-test, headless; runs Path of Building on the
#                                            demo build from this checkout, which is not bundled)
#   4. Inno Setup                          -> dist-installer\PoeGoat-Setup-X.Y.Z.exe
#   5. SHA256SUMS.txt                      (the in-app updater verifies downloads against it)
#   6. install smoke test (optional)       silent per-user install, Start-menu shortcut, self-test, uninstall
param(
  [string]$Repo = "scoogii/poegoat",
  [switch]$InstallTest
)
$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\.."
Set-Location $root
$version = (python scripts/bump_version.py --print).Trim()
Write-Host "Building PoeGoat $version for $Repo"

# 0. Path of Building (exact DPS/EHP) + LuaJIT, pinned in scripts/fetch_pob.py
if (-not (Test-Path "app\vendor\pob\pob.json") -or -not (Test-Path "app\vendor\pob\bin\luajit.exe")) {
  python scripts/fetch_pob.py
  if ($LASTEXITCODE -ne 0) { throw "Fetching Path of Building / building LuaJIT failed" }
}
$env:POEGOAT_REQUIRE_POB = "1"
$demoBuild = Join-Path $root "app\tradefinder_app\demo\build9.xml"

# 1. PyInstaller
Push-Location app
python -m PyInstaller --noconfirm --clean poegoat.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Pop-Location

# 2. content check
python installer/check_bundle.py app/dist/PoeGoat
if ($LASTEXITCODE -ne 0) { throw "Bundle content check failed" }

function Invoke-SelfTest([string]$exe) {
  $out = Join-Path $env:RUNNER_TEMP ("selftest-" + [guid]::NewGuid() + ".json")
  if (-not $env:RUNNER_TEMP) { $out = Join-Path $env:TEMP ("selftest-" + [guid]::NewGuid() + ".json") }
  # PoeGoat.exe is a GUI app (no console): run it and read the report file it writes.
  $p = Start-Process -FilePath $exe -ArgumentList @("--self-test", "`"$out`"", "--self-test-build", "`"$demoBuild`"") -Wait -PassThru
  if (Test-Path $out) { Get-Content $out | Write-Host }
  if ($p.ExitCode -ne 0) { throw "Self-test of $exe failed (exit $($p.ExitCode))" }
}

# 3. packaged self-test
Invoke-SelfTest (Resolve-Path "app/dist/PoeGoat/PoeGoat.exe")

# 3b. Claude app connector: poegoat-mcp.exe answers MCP initialize + tools/list over stdio (PoeGoat not running)
$mcp = Resolve-Path "app/dist/PoeGoat/poegoat-mcp.exe"
$req = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"ci","version":"1"}}}' + "`n" +
       '{"jsonrpc":"2.0","method":"notifications/initialized"}' + "`n" +
       '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' + "`n"
$mcpOut = $req | & $mcp 2>$null
Write-Host $mcpOut
if ($LASTEXITCODE -ne 0 -or -not ($mcpOut -match '"serverInfo"') -or -not ($mcpOut -match 'get_poegoat_context')) {
  throw "poegoat-mcp.exe smoke test failed"
}

# 4. Inno Setup (preinstalled on windows-latest; installed with Chocolatey if not)
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
  Write-Host "Inno Setup not found; installing it with Chocolatey"
  choco install innosetup -y --no-progress
  $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $iscc) { throw "Inno Setup (ISCC.exe) not found after install" }
}
& $iscc "/DAppVersion=$version" "/DRepo=$Repo" installer\poegoat.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

# 5. checksums: "<sha256>  <file name>" (sha256sum format, LF line endings)
$setupName = "PoeGoat-Setup-$version.exe"
$setup = Join-Path $root "dist-installer\$setupName"
if (-not (Test-Path $setup)) { throw "Expected $setup" }
$hash = (Get-FileHash -Algorithm SHA256 $setup).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText((Join-Path $root "dist-installer\SHA256SUMS.txt"), "$hash  $setupName`n", [System.Text.Encoding]::ASCII)
Get-ChildItem dist-installer | Format-Table Name, @{n = "MB"; e = { "{0:N1}" -f ($_.Length / 1MB) } }
Get-Content dist-installer\SHA256SUMS.txt

# 6. install smoke test: silent per-user install, check files + Start-menu shortcut, run, uninstall
if ($InstallTest) {
  $p = Start-Process -FilePath $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LOG=`"$root\dist-installer\install.log`"" -Wait -PassThru
  if ($p.ExitCode -ne 0) { Get-Content "$root\dist-installer\install.log" -Tail 40; throw "Installer exited with $($p.ExitCode)" }
  $installed = Join-Path $env:LOCALAPPDATA "Programs\PoeGoat\PoeGoat.exe"
  if (-not (Test-Path $installed)) { throw "PoeGoat.exe not installed at $installed" }
  $lnk = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\PoeGoat.lnk"
  if (-not (Test-Path $lnk)) { throw "Start-menu shortcut missing: $lnk" }
  $uninst = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8A01A3DE-28EB-44FD-A405-DB58F3CE084A}_is1" -ErrorAction SilentlyContinue
  if (-not $uninst) { throw "No per-user uninstall entry (HKCU) found" }
  Write-Host "Installed $($uninst.DisplayName) $($uninst.DisplayVersion) at $($uninst.InstallLocation)"
  Invoke-SelfTest $installed
  $u = Start-Process -FilePath (Join-Path $env:LOCALAPPDATA "Programs\PoeGoat\unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
  Start-Sleep -Seconds 3
  if (Test-Path $installed) { throw "Uninstall left PoeGoat.exe behind" }
  Write-Host "Install / uninstall smoke test passed"
  Remove-Item "$root\dist-installer\install.log" -ErrorAction SilentlyContinue
}
