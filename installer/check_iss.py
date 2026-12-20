"""Static sanity check of poegoat.iss for machines without Inno Setup (Linux CI, dev boxes).
Real compilation happens on Windows in the workflows (iscc). Checks: known sections, key=value
syntax in [Setup], required keys, balanced braces/quotes in entries, preprocessor #if/#endif and
Pascal begin/end balance, referenced files, and that the mutex name matches gui.py."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
iss = (HERE / "poegoat.iss").read_text(encoding="utf-8")
errors = []
SECTIONS = {"Setup", "Languages", "Tasks", "InstallDelete", "Files", "Icons", "Run", "Code", "UninstallDelete",
            "Dirs", "Registry", "UninstallRun", "Messages", "CustomMessages", "INI", "Types", "Components"}
section = None
setup = {}
code = []
pp_depth = 0
for n, raw in enumerate(iss.splitlines(), 1):
    line = raw.strip()
    if not line or line.startswith(";") and section != "Code":
        continue
    if line.startswith("#"):
        if re.match(r"#(if|ifdef|ifndef)\b", line):
            pp_depth += 1
        elif line.startswith("#endif"):
            pp_depth -= 1
        elif not re.match(r"#(define|error|else|elif|include)\b", line):
            errors.append(f"{n}: unknown preprocessor line {line!r}")
        continue
    m = re.match(r"^\[(\w+)\]$", line)
    if m:
        section = m.group(1)
        if section not in SECTIONS:
            errors.append(f"{n}: unknown section [{section}]")
        continue
    if section == "Setup":
        m = re.match(r"^(\w+)=(.*)$", line)
        if not m:
            errors.append(f"{n}: bad [Setup] line {line!r}")
        else:
            setup[m.group(1)] = m.group(2)
    elif section == "Code":
        code.append(line)
    elif section in ("Files", "Icons", "Run", "Tasks", "InstallDelete", "Languages"):
        if line.count('"') % 2:
            errors.append(f"{n}: unbalanced quotes")
        for part in re.findall(r'"([^"]*)"', line):
            if part.count("{") != part.count("}") and not part.startswith("{{"):
                errors.append(f"{n}: unbalanced braces in {part!r}")
        if not re.match(r"^\w+:", line):
            errors.append(f"{n}: entry must start with Name:/Source:/Filename:/Type:")
if pp_depth:
    errors.append("preprocessor #if/#endif not balanced")
for k in ("AppId", "AppName", "AppVersion", "DefaultDirName", "PrivilegesRequired", "OutputBaseFilename", "SetupIconFile"):
    if k not in setup:
        errors.append(f"[Setup] missing {k}")
if setup.get("PrivilegesRequired") != "lowest":
    errors.append("PrivilegesRequired must be lowest (no admin)")
if not re.fullmatch(r"\{\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}", setup.get("AppId", "")):
    errors.append("AppId must be a fixed GUID written as {{GUID}")
if setup.get("OutputBaseFilename") != "PoeGoat-Setup-{#AppVersion}":
    errors.append("OutputBaseFilename must be PoeGoat-Setup-{#AppVersion} (the updater looks for that name)")
words = re.findall(r"\b(begin|end|case|try)\b", " ".join(re.sub(r"'[^']*'|\{[^}]*\}", "", l) for l in code).lower())
opens = sum(w in ("begin", "case", "try") for w in words)
if opens != words.count("end"):
    errors.append(f"[Code]: {opens} begin/case/try vs {words.count('end')} end")
if not (HERE / setup.get("SetupIconFile", "x")).is_file():
    errors.append("SetupIconFile not found")
gui = (HERE.parent / "app/tradefinder_app/ui/gui.py").read_text(encoding="utf-8")
mutex = re.search(r'#define AppMutexName "([^"]+)"', iss).group(1)
if f'APP_MUTEX = "{mutex}"' not in gui:
    errors.append(f"mutex {mutex!r} does not match APP_MUTEX in gui.py")
print("\n".join(errors) or f"poegoat.iss looks sane ({len(setup)} [Setup] keys, {len(code)} [Code] lines)")
sys.exit(1 if errors else 0)
