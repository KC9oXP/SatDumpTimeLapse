# Builds the Windows installer and portable zip into dist\.
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File "packaging\windows\build.ps1"
# Needs Python 3. Inno Setup 6 is installed with winget if it is missing.
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $repo

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    # Windows PowerShell 5.1 turns stderr text into errors under "Stop", so go by the exit code
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Exe @Arguments
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0) { throw "$Exe failed with exit code $code" }
}

function Find-InnoSetup {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($dir in @(${env:ProgramFiles(x86)}, $env:ProgramFiles, "$env:LOCALAPPDATA\Programs")) {
        $exe = Join-Path $dir "Inno Setup 6\ISCC.exe"
        if (Test-Path $exe) { return $exe }
    }
}

$match = Select-String -Path "src\timelapse_maker.py" -Pattern '^VERSION = "(.+)"' | Select-Object -First 1
$version = $match.Matches[0].Groups[1].Value
Write-Host "Building GOES Time-lapse Maker $version"

foreach ($dir in "build\venv", "build\pyi", "build\portable") {
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
}
New-Item -ItemType Directory -Force -Path "build", "dist" | Out-Null

Invoke-Checked "python.exe" @("-m", "venv", "build\venv")
Invoke-Checked "build\venv\Scripts\python.exe" @("-m", "pip", "install", "--quiet", "--disable-pip-version-check", "pyinstaller==6.22.3")
Invoke-Checked "build\venv\Scripts\pyinstaller.exe" @(
    "--noconfirm", "--clean", "--windowed", "--name", "SatDumpTimeLapse",
    "--icon", "$repo\src\assets\icon.ico", "--add-data", "$repo\src\assets\icon.png;assets",
    "--distpath", "build\pyi\dist", "--workpath", "build\pyi\work", "--specpath", "build\pyi",
    "src\timelapse_maker.py")
$app = "$repo\build\pyi\dist\SatDumpTimeLapse"

Write-Host "Checking that the app starts"
$test = Start-Process "$app\SatDumpTimeLapse.exe" -ArgumentList "--self-test" -PassThru
$null = $test.Handle      # keeps ExitCode readable in Windows PowerShell 5.1
if (-not $test.WaitForExit(60000)) { $test.Kill(); throw "The app did not close by itself" }
if ($test.ExitCode -ne 0) { throw "The app failed its self-test" }

Copy-Item "LICENSE", "README.md" $app

# Portable zip: portable.txt makes the app keep its settings in its own folder
New-Item -ItemType Directory -Force -Path "build\portable" | Out-Null
Copy-Item $app "build\portable" -Recurse
Set-Content "build\portable\SatDumpTimeLapse\portable.txt" "Settings are kept in this folder. Delete this file to keep them in your user profile."
$zip = "dist\SatDumpTimeLapse-$version-windows-x64-portable.zip"
Compress-Archive -Path "build\portable\SatDumpTimeLapse" -DestinationPath $zip -Force

$iscc = Find-InnoSetup
if (-not $iscc) {
    Invoke-Checked "winget.exe" @("install", "--id", "JRSoftware.InnoSetup", "-e", "--accept-source-agreements", "--accept-package-agreements")
    $iscc = Find-InnoSetup
}
if (-not $iscc) { throw "Inno Setup 6 was not found" }
Invoke-Checked $iscc @("/Qp", "/DAppVersion=$version", "/DAppFiles=$app", "/DOutDir=$repo\dist", "packaging\windows\installer.iss")

Get-ChildItem "dist" | Select-Object Name, Length
