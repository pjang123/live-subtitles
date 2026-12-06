# Installs or updates Live Subtitles on Windows. Paste into PowerShell:
#
#   irm https://raw.githubusercontent.com/pjang123/live-subtitles/main/install.ps1 | iex
#
# It downloads the app into %LOCALAPPDATA%\Programs\Live Subtitles, adds Start menu and
# desktop shortcuts, and starts it. Run the same line again to update: your settings
# (config.yaml in that folder) are kept.
#
# Optional, set before running it:
#   $env:LIVE_SUBTITLES_NO_START = "1"                  don't start the app at the end
#   $env:LIVE_SUBTITLES_ARCHIVE = <URL or .zip path>    install from somewhere else

& {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"  # Windows PowerShell downloads very slowly with it on
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $Name = "Live Subtitles"
    $Dir = Join-Path $env:LOCALAPPDATA "Programs\$Name"
    $Archive = $env:LIVE_SUBTITLES_ARCHIVE
    if (-not $Archive) { $Archive = "https://github.com/pjang123/live-subtitles/archive/refs/heads/main.zip" }
    $Launcher = "run.bat"

    function Install-Files {
        $temp = Join-Path ([IO.Path]::GetTempPath()) ("live-subtitles-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $temp | Out-Null
        try {
            $zip = Join-Path $temp "app.zip"
            if (Test-Path $Archive) {
                Copy-Item $Archive $zip
            } else {
                Write-Host "Downloading $Name..."
                Invoke-WebRequest -Uri $Archive -OutFile $zip -UseBasicParsing
            }
            Expand-Archive -Path $zip -DestinationPath (Join-Path $temp "x")
            $source = @(Get-ChildItem (Join-Path $temp "x") -Directory)[0].FullName  # GitHub's ZIP has one top folder
            $files = @(Get-ChildItem $source -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($source.Length + 1) })

            New-Item -ItemType Directory -Force -Path $Dir | Out-Null
            # Remove files an older version installed that this one no longer has. Only files
            # listed by the installer are touched: config.yaml is never in the list.
            $manifest = Join-Path $Dir ".installed-files"
            if (Test-Path $manifest) {
                foreach ($old in Get-Content $manifest) {
                    if (-not $old -or $old.Contains("..") -or [IO.Path]::IsPathRooted($old)) { continue }
                    if ($files -notcontains $old) { Remove-Item (Join-Path $Dir $old) -Force -ErrorAction SilentlyContinue }
                }
            }
            Copy-Item -Path (Join-Path $source "*") -Destination $Dir -Recurse -Force
            Set-Content -Path $manifest -Value $files -Encoding UTF8
        } finally {
            Remove-Item $temp -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    function Add-Shortcuts {
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))) {
            if (-not $folder) { continue }
            $link = $shell.CreateShortcut((Join-Path $folder "$Name.lnk"))
            $link.TargetPath = Join-Path $Dir $Launcher
            $link.WorkingDirectory = $Dir
            $link.Description = "Start $Name (close its window to quit)"
            $link.Save()
        }
    }

    try {
        $updating = Test-Path (Join-Path $Dir ".installed-files")
        Install-Files
        Add-Shortcuts

        Write-Host ""
        if ($updating) { Write-Host "$Name is updated." -ForegroundColor Green }
        else { Write-Host "$Name is installed." -ForegroundColor Green }
        Write-Host "  Folder:    $Dir"
        Write-Host "  Start it:  the '$Name' shortcut on the desktop or in the Start menu"
        if ("$env:LIVE_SUBTITLES_NO_START" -eq "1") { return }
        Write-Host ""
        Write-Host "Starting it in a new window. The first start takes a minute or two (it downloads"
        Write-Host "about 300 MB once); then the setup page opens in your browser. Keep that window"
        Write-Host "open while you use the app: closing it quits the app."
        Start-Process -FilePath (Join-Path $Dir $Launcher) -WorkingDirectory $Dir
    } catch {
        Write-Host ""
        Write-Host "Installing $Name failed: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "Check your internet connection and try again. Other ways to install are in the README."
    }
}
