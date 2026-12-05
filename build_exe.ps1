$ErrorActionPreference = "Stop"

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "EldenRingSaveHelper" `
    --exclude-module numpy `
    --exclude-module fastapi `
    --exclude-module uvicorn `
    --exclude-module starlette `
    --exclude-module pydantic `
    --exclude-module frida `
    --exclude-module capstone `
    --exclude-module unicorn `
    --exclude-module psutil `
    --exclude-module httpx `
    --exclude-module pygments `
    --exclude-module prompt_toolkit `
    --exclude-module pefile `
    --exclude-module Crypto `
    --exclude-module unittest `
    .\elden_ring_save_gui.py

Write-Host "`nBuild completed: dist\EldenRingSaveHelper.exe" -ForegroundColor Green
