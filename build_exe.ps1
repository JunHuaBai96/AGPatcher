param(
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$entry = Join-Path $root "ag_patcher\__main__.py"
$assets = Join-Path $root "ag_patcher\assets"
$icon = Join-Path $assets "icon.ico"
$dist = Join-Path $root "dist"
$work = Join-Path $root "build"

$excludes = @(
    "unittest", "pydoc", "doctest", "sqlite3", "xmlrpc",
    "ftplib", "imaplib", "poplib", "smtplib", "telnetlib",
    "turtle", "turtledemo", "lib2to3", "ensurepip", "venv",
    "distutils", "setuptools", "pytest", "numpy", "scipy", "matplotlib"
)
$excludeArgs = $excludes | ForEach-Object { "--exclude-module", $_ }

& $Python -m PyInstaller `
    --noconfirm --clean --onefile --windowed --noupx `
    --name AGPatcher `
    --icon $icon `
    --add-data "$assets;assets" `
    @excludeArgs `
    --paths $root `
    --distpath $dist `
    --workpath $work `
    --specpath $work `
    $entry

if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-Item (Join-Path $dist "AGPatcher.exe") | Select-Object Name, Length
