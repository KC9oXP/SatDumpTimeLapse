; Built by build.ps1, which passes AppVersion, AppFiles and OutDir.
[Setup]
AppId={{8E0B6D0B-2B0C-4C0E-9C39-5B6D7B0F3A61}
AppName=GOES Time-lapse Maker
AppVersion={#AppVersion}
AppPublisher=KC9oXP
AppPublisherURL=https://github.com/KC9oXP/SatDumpTimeLapse
DefaultDirName={autopf}\SatDumpTimeLapse
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\..\src\assets\icon.ico
UninstallDisplayIcon={app}\SatDumpTimeLapse.exe
OutputDir={#OutDir}
OutputBaseFilename=SatDumpTimeLapse-{#AppVersion}-windows-x64-installer
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"
Name: startup; Description: "Start when I log in"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#AppFiles}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\GOES Time-lapse Maker"; Filename: "{app}\SatDumpTimeLapse.exe"
Name: "{autodesktop}\GOES Time-lapse Maker"; Filename: "{app}\SatDumpTimeLapse.exe"; Tasks: desktopicon
Name: "{userstartup}\GOES Time-lapse Maker"; Filename: "{app}\SatDumpTimeLapse.exe"; Tasks: startup

[Run]
Filename: "{app}\SatDumpTimeLapse.exe"; Description: "{cm:LaunchProgram,GOES Time-lapse Maker}"; Flags: nowait postinstall skipifsilent
