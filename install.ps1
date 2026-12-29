# Creates a desktop shortcut for GOES Time-lapse Maker.
# Optional: .\install.ps1 -Startup   also starts it when you log in.
param([switch]$Startup)
$app = Join-Path $PSScriptRoot "src\timelapse_maker.py"
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = Join-Path (Split-Path (Get-Command python.exe).Source) "pythonw.exe" }
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and -not (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*" -ErrorAction SilentlyContinue)) {
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
}
$ws = New-Object -ComObject WScript.Shell
$targets = @([Environment]::GetFolderPath("Desktop"))
if ($Startup) { $targets += [Environment]::GetFolderPath("Startup") }
foreach ($dir in $targets) {
    $s = $ws.CreateShortcut((Join-Path $dir "GOES Time-lapse Maker.lnk"))
    $s.TargetPath = $pyw
    $s.Arguments = "`"$app`""
    $s.WorkingDirectory = Split-Path $app
    $s.Save()
    Write-Host "Shortcut created in $dir"
}
