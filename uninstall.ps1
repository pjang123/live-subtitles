# Removes Live Subtitles installed by install.ps1. Paste into PowerShell:
#
#   irm https://raw.githubusercontent.com/pjang123/live-subtitles/main/uninstall.ps1 | iex
#
# It asks whether to keep your settings, and whether to delete the downloaded speech
# models. uv (the Python package manager) is left installed.
#
# Optional, set before running it (instead of being asked):
#   $env:LIVE_SUBTITLES_KEEP_DATA = "1" or "0"       keep settings (default 1)
#   $env:LIVE_SUBTITLES_REMOVE_MODELS = "1" or "0"   delete the downloaded models (default 0)

& {
    $ErrorActionPreference = "Stop"
    $Name = "Live Subtitles"
    $Dir = Join-Path $env:LOCALAPPDATA "Programs\$Name"
    $Environment = Join-Path $env:LOCALAPPDATA "live-subtitles"  # the app's Python packages
    $ModelPattern = "models--onnx-community--whisper-*"

    function Ask([string]$Question, [string]$Override, [bool]$Default) {
        if ($Override -eq "1") { return $true }
        if ($Override -eq "0") { return $false }
        $hint = if ($Default) { "[Y/n]" } else { "[y/N]" }
        try { $answer = Read-Host "$Question $hint" } catch { return $Default }
        if (-not $answer) { return $Default }
        return $answer.Trim().ToLower().StartsWith("y")
    }

    function Get-HubCache {
        if ($env:HF_HUB_CACHE) { return $env:HF_HUB_CACHE }
        if ($env:HF_HOME) { return Join-Path $env:HF_HOME "hub" }
        return Join-Path $env:USERPROFILE ".cache\huggingface\hub"
    }

    try {
        $running = Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match "live_subtitles" }
        if ($running) {
            Write-Host "$Name is still running. Close its window first, then run this again." -ForegroundColor Yellow
            return
        }

        $keep = $false
        if (Test-Path (Join-Path $Dir "config.yaml")) {
            $keep = Ask "Keep your settings (so a later install finds them)?" "$env:LIVE_SUBTITLES_KEEP_DATA" $true
        }
        $hub = Get-HubCache
        $models = @()
        if (Test-Path $hub) { $models = @(Get-ChildItem $hub -Directory -Filter $ModelPattern) }
        $removeModels = $false
        if ($models) {
            $bytes = ($models | ForEach-Object { Get-ChildItem $_.FullName -Recurse -File -Force | Measure-Object Length -Sum } | Measure-Object Sum -Sum).Sum
            $removeModels = Ask ("Delete the downloaded speech models ({0:N0} MB)?" -f ($bytes / 1MB)) "$env:LIVE_SUBTITLES_REMOVE_MODELS" $false
        }

        foreach ($folder in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
            if ($folder) { Remove-Item (Join-Path $folder "$Name.lnk") -Force -ErrorAction SilentlyContinue }
        }
        if (Test-Path $Dir) {
            if ($keep) {
                Get-ChildItem $Dir -Force | Where-Object { $_.Name -ne "config.yaml" } | Remove-Item -Recurse -Force
            } else {
                Remove-Item $Dir -Recurse -Force
            }
        }
        if (Test-Path $Environment) { Remove-Item $Environment -Recurse -Force }
        if ($removeModels) { $models | Remove-Item -Recurse -Force }

        Write-Host ""
        Write-Host "$Name is uninstalled." -ForegroundColor Green
        if ($keep -and (Test-Path $Dir)) { Write-Host "Your settings are still in $Dir" }
        if ($models -and -not $removeModels) { Write-Host "The speech models are still in $hub" }
        Write-Host "uv is still installed; remove it with 'uv self uninstall' if nothing else uses it."
    } catch {
        Write-Host ""
        Write-Host "Uninstalling $Name failed: $($_.Exception.Message)" -ForegroundColor Red
    }
}
