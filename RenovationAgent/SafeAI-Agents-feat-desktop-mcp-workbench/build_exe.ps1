# Build agent.exe (console app) with PyInstaller. Run from the repo root in the venv:
#   pip install -e ".[desktop]"
#   .\build_exe.ps1
# Output: dist\agent.exe  -> upload it to a GitHub Release (v1.0.0).

$ErrorActionPreference = "Stop"
pyinstaller --noconfirm --onefile --console --name agent `
  --add-data "config\default.yaml;config" `
  --add-data "core\agents\renovation\agent.yaml;core\agents\renovation" `
  --add-data "core\agents\renovation\corpus;core\agents\renovation\corpus" `
  --add-data "core\agents\renovation\skills;core\agents\renovation\skills" `
  --collect-submodules langgraph `
  --collect-data langgraph `
  --hidden-import truststore `
  agent\cli.py
Write-Host "Built: dist\agent.exe"
