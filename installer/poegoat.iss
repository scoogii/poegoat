; PoeGoat installer (Inno Setup 6). Built by .github/workflows/release.yml; you never need to run it.
;
;   iscc installer\poegoat.iss                      (after building app\dist\PoeGoat with PyInstaller)
;   iscc /DAppVersion=1.2.3 /DRepo=owner/repo installer\poegoat.iss
;
; - Per-user install to %LOCALAPPDATA%\Programs\PoeGoat; PrivilegesRequired=lowest, so no admin prompt.
; - Start-menu shortcut "PoeGoat" (shows up in Windows search), optional desktop shortcut, uninstaller.
; - User data lives in %LOCALAPPDATA%\PoeGoat and is NOT removed on uninstall or upgrade.
; - Upgrades in place: closes the running app first (named mutex + Restart Manager), and when
;   started by the in-app updater (/UPDATED=1) starts PoeGoat again afterwards.

#define AppName "PoeGoat"
#define AppExe "PoeGoat.exe"
#define SourceDir "..\app\dist\PoeGoat"
; Must match APP_MUTEX in app/tradefinder_app/ui/gui.py.
#define AppMutexName "PoeGoatAppMutex"

; The version comes from app/tradefinder_app/__init__.py (__version__): PyInstaller stamps it into
; PoeGoat.exe and we read it back here. The workflow also passes /DAppVersion=... explicitly.
#ifndef AppVersion
  #define AppVersion GetStringFileInfo(AddBackslash(SourcePath) + SourceDir + "\" + AppExe, "ProductVersion")
#endif
#if AppVersion == ""
  #error Could not read the version from PoeGoat.exe. Build the app first or pass /DAppVersion=X.Y.Z
#endif
#ifndef Repo
  #define Repo "scoogii/poegoat"
#endif

[Setup]
; Never change AppId: Windows uses it to recognise upgrades and the uninstaller.
AppId={{8A01A3DE-28EB-44FD-A405-DB58F3CE084A}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=PoeGoat
AppPublisherURL=https://github.com/{#Repo}
AppSupportURL=https://github.com/{#Repo}/issues
AppUpdatesURL=https://github.com/{#Repo}/releases/latest
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} installer
PrivilegesRequired=lowest
; With PrivilegesRequired=lowest, {autopf} is %LOCALAPPDATA%\Programs
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableReadyPage=yes
UsePreviousAppDir=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=poegoat.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir=..\dist-installer
OutputBaseFilename=PoeGoat-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=yes
SetupMutex=PoeGoatSetupMutex

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; onedir upgrade: drop the previous version's library folder so no stale files remain
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID must match winstyle.APP_USER_MODEL_ID so a pinned shortcut and every PoeGoat window
; share one taskbar button.
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Path of Exile 2 companion"; AppUserModelID: "PoeGoat.App"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "PoeGoat.App"

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Started by the in-app updater (/SILENT /UPDATED=1): reopen PoeGoat after the upgrade.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsUpdate

[Code]
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATED|0}') = '1';
end;

function AppIsRunning: Boolean;
begin
  Result := CheckForMutexes('{#AppMutexName}');
end;

{ Waits up to Seconds for PoeGoat to exit (the updater quits right after starting us). }
procedure WaitForApp(Seconds: Integer);
var
  I: Integer;
begin
  for I := 1 to Seconds * 4 do
  begin
    if not AppIsRunning then
      Exit;
    Sleep(250);
  end;
end;

function AskUntilClosed(const What: String): Boolean;
begin
  Result := True;
  while AppIsRunning do
  begin
    if SuppressibleMsgBox('PoeGoat is still running. Close it (also check the taskbar), then click Retry to ' + What + '.',
                          mbError, MB_RETRYCANCEL, IDCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

{ The Claude app keeps poegoat-mcp.exe running while its PoeGoat connector is on, which would lock the file. }
procedure StopConnector;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM poegoat-mcp.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopConnector;
  Result := '';
end;

function InitializeSetup: Boolean;
begin
  if IsUpdate then
    WaitForApp(20);
  Result := AskUntilClosed('continue');
end;

function InitializeUninstall: Boolean;
begin
  Result := AskUntilClosed('uninstall');
  if Result then
    StopConnector;
end;
