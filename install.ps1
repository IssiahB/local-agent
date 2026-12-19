<#
  Local Agent installer for Windows 10/11.

  Run it from PowerShell in the project folder:
      powershell -ExecutionPolicy Bypass -File .\install.ps1

  Options:
      -Yes          don't ask: use the suggested answers
      -All          set up every optional feature
      -Minimal      core only (add features later with: local-agent setup)
      -Model NAME   use a specific Ollama model (default: picked for your GPU)
#>
param([switch]$Yes, [switch]$All, [switch]$Minimal, [string]$Model = "")

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$RepoDir = $PSScriptRoot
$DataDir = Join-Path $env:LOCALAPPDATA "local-agent"
$Venv = Join-Path $DataDir "venv"
$BinDir = Join-Path $DataDir "bin"
$Assume = if ($All) { "--all" } elseif ($Minimal) { "--none" } elseif ($Yes) { "--yes" } else { "" }

function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Warn($msg) { Write-Host " ! $msg" -ForegroundColor Yellow }
function Die($msg) { Write-Host " X $msg" -ForegroundColor Red; exit 1 }
function Ask($question) {
    if ($Assume) { return $true }
    $a = Read-Host "$question [Y/n]"
    return ($a -eq "" -or $a -match "^[yY]")
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Has-Winget { return [bool](Get-Command winget -ErrorAction SilentlyContinue) }

Write-Host @"

  Local Agent: a personal AI agent that runs on this computer.

  This installs the core app (chat window, files, PowerShell, web search, memory), Ollama
  (which runs the AI model) and one AI model. Afterwards it asks you about each optional
  feature (voice, browser, Gmail, screen control, images, video...) one at a time.
"@

# ---------------------------------------------------------------- disk space
$drive = (Get-Item $env:LOCALAPPDATA).PSDrive
$freeGb = [math]::Floor($drive.Free / 1GB)
Say "Disk: $freeGb GB free on $($drive.Name):. The core needs about 8 GB (mostly the AI model)."
if ($freeGb -lt 10) { Warn "That's tight."; if (-not (Ask "Continue anyway?")) { exit 1 } }

# ---------------------------------------------------------------- Python 3.11+
function Find-Python {
    foreach ($cmd in @(@("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("python"))) {
        $exe = $cmd[0]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        $pyArgs = @($cmd | Select-Object -Skip 1) + @("-c", "import sys; print(sys.executable) if sys.version_info >= (3, 11) else sys.exit(1)")
        try {
            $out = & $exe @pyArgs 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -and ($out -notmatch "WindowsApps")) { return $out.Trim() }
        } catch { }
    }
    return $null
}
$Python = Find-Python
$PythonAdded = $false
$OllamaAdded = ""
if (-not $Python) {
    Say "Installing Python 3.12…"
    if (-not (Has-Winget)) { Die "Please install Python 3.12 from https://www.python.org/downloads/ (tick 'Add to PATH'), then run this again." }
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
    $PythonAdded = $true
    Refresh-Path
    $Python = Find-Python
    if (-not $Python) { Die "Python was installed but isn't found yet. Close this window, open a new PowerShell and run the installer again." }
}
Say "Using Python: $Python"

# ---------------------------------------------------------------- Ollama
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
    Say "Installing Ollama (runs the AI model locally)…"
    if (Has-Winget) {
        winget install -e --id Ollama.Ollama --accept-package-agreements --accept-source-agreements
        $OllamaAdded = "winget"
    } else {
        $setup = Join-Path $env:TEMP "OllamaSetup.exe"
        Invoke-WebRequest "https://ollama.com/download/OllamaSetup.exe" -OutFile $setup
        Start-Process $setup -ArgumentList "/SILENT" -Wait
        $OllamaAdded = "setup"
    }
    Refresh-Path
}
Say "Tuning Ollama: flash attention, 8-bit context cache, one model in memory at a time…"
foreach ($kv in @(@("OLLAMA_FLASH_ATTENTION", "1"), @("OLLAMA_KV_CACHE_TYPE", "q8_0"), @("OLLAMA_MAX_LOADED_MODELS", "1"))) {
    [Environment]::SetEnvironmentVariable($kv[0], $kv[1], "User")
    Set-Item -Path "env:$($kv[0])" -Value $kv[1]
}
# Restart Ollama so it picks up the settings
Get-Process -Name "ollama*" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
$ollamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
if (Test-Path $ollamaApp) { Start-Process $ollamaApp } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
$up = $false
for ($i = 0; $i -lt 40; $i++) {
    try { Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null; $up = $true; break } catch { Start-Sleep 1 }
}
if (-not $up) { Die "Ollama isn't responding. Start 'Ollama' from the Start menu, then run this installer again." }

# ---------------------------------------------------------------- the app
Say "Installing the app into $Venv…"
New-Item -ItemType Directory -Force -Path $DataDir, $BinDir | Out-Null
& $Python -m venv $Venv
$VPy = Join-Path $Venv "Scripts\python.exe"
& $VPy -m pip install -q --upgrade pip
& $VPy -m pip install -q -e "$RepoDir[gui]"
if ($LASTEXITCODE -ne 0) { Die "Installing the app failed (see above)." }
& $VPy -c "from agent.config import ensure_user_files; ensure_user_files()"
# Remember what this installer added, so `local-agent uninstall` can remove exactly that
if ($PythonAdded) { & $VPy -m agent.uninstall --record python Python.Python.3.12 }
if ($OllamaAdded) { & $VPy -m agent.uninstall --record ollama $OllamaAdded }

# `local-agent` command: a small launcher in its own folder on your PATH (not the whole Python folder)
$shim = Join-Path $BinDir "local-agent.cmd"
# (`& exit /b` on the same line: cmd never reads this file again, so uninstall can delete it while it runs)
Set-Content -Path $shim -Encoding ASCII -Value "@`"$(Join-Path $Venv 'Scripts\local-agent.exe')`" %* & exit /b"
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not ($userPath -split ";" | Where-Object { $_ -eq $BinDir })) {
    [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $BinDir), "User")
}
$env:Path = "$BinDir;$env:Path"

# ---------------------------------------------------------------- the AI model
if (-not $Model) {
    $Model = (& $VPy -c "from agent.models import recommend; print(recommend())").Trim()
    Say "Suggested AI model for this computer: $Model"
    & $VPy -c "from agent.models import gpu_memory_gb as g; v=g(); print(f'    (graphics memory: {v} GB)' if v else '    (no NVIDIA GPU found: a small model runs best)')"
    if (-not $Assume) {
        $other = Read-Host "Press Enter to use it, or type another Ollama model name"
        if ($other) { $Model = $other.Trim() }
    }
}
& $shim model use $Model --yes
if ($LASTEXITCODE -ne 0) { Die "Couldn't download $Model. Retry later with: local-agent model use $Model" }

# ---------------------------------------------------------------- optional features
& $shim setup menu --yes | Out-Null
Say "Optional features"
if ($Assume) { & $shim setup $Assume } else { & $shim setup }

Say "Checking everything…"
& $shim doctor

Write-Host @"

  Done. Open "Local Agent" from the Start menu, or run:  local-agent
  (open a NEW PowerShell window first so the local-agent command is found)

    Add features later:     local-agent setup          (or: local-agent setup voice)
    Switch the AI model:    local-agent model          (or the model button in the app)
    Remove it all again:    local-agent uninstall      (or the menu: Uninstall Local Agent...)
"@ -ForegroundColor Green
