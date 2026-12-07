# Builds the Vorbix Clipper Windows installer.
#
#   powershell -ExecutionPolicy Bypass -File desktop\build.ps1 [-Stage X:\VorbixBuild]
#
# Needs: the project venv (.venv) with requirements.txt + pyinstaller, Rust + tauri-cli
# (cargo install tauri-cli --version "^2" --locked), and ffmpeg/ffprobe on PATH or in -FfmpegDir.
# Big build files go to -Stage (default X:\VorbixBuild); desktop\build is a link to <Stage>\stage.
param(
    [string]$Stage = "X:\VorbixBuild",
    [string]$FfmpegDir = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
$st = Join-Path $Stage "stage"

Write-Host "0/4 Icons"
& $py (Join-Path $PSScriptRoot "make_icon.py") "$Stage\logo1024.png"
Push-Location (Join-Path $PSScriptRoot "src-tauri")
cargo tauri icon "$Stage\logo1024.png"
Remove-Item -Recurse -Force icons\android, icons\ios -ErrorAction SilentlyContinue
Pop-Location

Write-Host "1/4 Packaging the engine (PyInstaller)"
& $py -m PyInstaller (Join-Path $PSScriptRoot "vorbix-engine.spec") --noconfirm --distpath "$Stage\dist" --workpath "$Stage\work" --log-level WARN
if ($LASTEXITCODE) { throw "PyInstaller failed" }
New-Item -ItemType Directory -Force "$st\ffmpeg" | Out-Null
if (Test-Path "$st\engine") { Remove-Item -Recurse -Force "$st\engine" }
Move-Item "$Stage\dist\vorbix-engine" "$st\engine"

Write-Host "2/4 Bundling ffmpeg"
if (-not $FfmpegDir) { $FfmpegDir = Split-Path -Parent (Get-Command ffmpeg).Source }
Copy-Item (Join-Path $FfmpegDir "ffmpeg.exe"), (Join-Path $FfmpegDir "ffprobe.exe") "$st\ffmpeg\" -Force
# ffmpeg builds like gyan.dev's are GPL: ship their license next to the binaries
$lic = Join-Path (Split-Path -Parent $FfmpegDir) "LICENSE"
if (Test-Path $lic) { Copy-Item $lic "$st\ffmpeg\LICENSE.txt" -Force }
$link = Join-Path $PSScriptRoot "build"
if (-not (Test-Path $link)) { New-Item -ItemType Junction -Path $link -Target $st | Out-Null }

Push-Location (Join-Path $PSScriptRoot "src-tauri")
try {
    Write-Host "3/4 Building the app and installer"
    if (-not $env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR = "$Stage\target" }
    cargo tauri build
    if ($LASTEXITCODE) { throw "tauri build failed" }
} finally { Pop-Location }
Write-Host "4/4 Done"
Get-ChildItem "$env:CARGO_TARGET_DIR\release\bundle\nsis\*.exe" | Select-Object FullName, @{n = "MB"; e = { [math]::Round($_.Length / 1MB) } }
