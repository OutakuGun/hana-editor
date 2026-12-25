# Hana Editor 安装包构建脚本
# 需要: Python 3.10+、PyInstaller (pip install pyinstaller)、Inno Setup 6
# 用法: 在 PowerShell 中运行  .\installer\build.ps1
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here

# 1. 生成图标
python "$here\make_icon.py" $root
if ($LASTEXITCODE -ne 0) { throw "生成图标失败" }

# 2. 打包成 exe（目录形式，启动比单文件快）
python -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name HanaEditor `
    --icon "$root\hana.ico" `
    --add-data "$root\hana.ico;." `
    --distpath "$root\dist" `
    --workpath "$here\build" `
    --specpath "$here\build" `
    "$root\main.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败" }

# 3. 生成安装包
$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "找不到 Inno Setup 6（ISCC.exe）。可用 winget install JRSoftware.InnoSetup 安装。" }
& $iscc /Q "$here\HanaEditor.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败" }

Get-Item "$root\dist\HanaEditor-Setup-*.exe" | Select-Object Name, @{n = "MB"; e = { [math]::Round($_.Length / 1MB, 1) } }
