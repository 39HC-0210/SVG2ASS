# Windows x64, isolated Python environment with pip install ".[build]".
[CmdletBinding()]
param(
    [string]$Python = "python",
    [string]$NSIS,
    [string]$QtSources,
    [string]$Licenses,
    [string]$Output = "release",
    [switch]$RuntimeOnly
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$OldConfig = $env:PYINSTALLER_CONFIG_DIR
$OldUTF8 = $env:PYTHONUTF8
$OldPath = $env:PYTHONPATH
$OldPlatform = $env:QT_QPA_PLATFORM
Push-Location -LiteralPath $Root
try {
    $env:PYTHONUTF8 = "1"
    $env:PYTHONPATH = Join-Path $Root "src"
    $env:QT_QPA_PLATFORM = "offscreen"
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $Root "build\pyi_local"
    if (Test-Path -LiteralPath (Join-Path $Output "SVG2ASS")) {
        throw "Use -Output with a new staging folder."
    }
    if ($NSIS -and !(Test-Path -LiteralPath $NSIS -PathType Leaf)) { throw "Invalid makensis path." }
    if ($QtSources -and !(Test-Path -LiteralPath $QtSources -PathType Container)) { throw "Invalid Qt source path." }
    if ($Licenses -and !(Test-Path -LiteralPath $Licenses -PathType Container)) { throw "Invalid license directory." }
    if (!$Licenses -and !(Test-Path -LiteralPath "licenses" -PathType Container)) {
        if ($NSIS -or $QtSources) { throw "Include third-party notices with -Licenses for release builds." }
        $RuntimeOnly = $true
    }
    & $Python -I -X utf8 -m pip check
    if ($LASTEXITCODE -ne 0) { throw "Broken Python environment." }
    & $Python -I -X utf8 tools\icon.py
    if ($LASTEXITCODE -ne 0) { throw "Icon export failed." }
    & $Python -I -X utf8 -m PyInstaller --noconfirm --log-level WARN --distpath build\dist --workpath build\cache-win64 tools\SVG2ASS.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    $Options = @("--output", $Output)
    if ($NSIS) { $Options += @("--nsis", $NSIS) }
    if ($QtSources) { $Options += @("--qt-sources", $QtSources) }
    if ($Licenses) { $Options += @("--licenses", $Licenses) }
    if ($RuntimeOnly) { $Options += "--runtime-only" }
    & $Python -I -X utf8 tools\distribute.py @Options
    if ($LASTEXITCODE -ne 0) { throw "Distribution failed." }
    $cli = Join-Path $Output "SVG2ASS\SVG2ASS-CLI.exe"
    & $cli --version
    if ($LASTEXITCODE -ne 0) { throw "Packaged CLI failed to start." }
} finally {
    Pop-Location
    $env:PYINSTALLER_CONFIG_DIR = $OldConfig
    $env:PYTHONUTF8 = $OldUTF8
    $env:PYTHONPATH = $OldPath
    $env:QT_QPA_PLATFORM = $OldPlatform
}
