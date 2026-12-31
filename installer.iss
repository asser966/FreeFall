[Setup]
AppName=Freefall
AppVersion=2.0
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Freefall.exe
CloseApplications=yes
DefaultDirName={localappdata}\Programs\Freefall
DefaultGroupName=Freefall
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=Freefall-Setup
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"

[Files]
Source: "dist\Freefall.exe"; DestDir: "{app}"

[Icons]
Name: "{group}\Freefall"; Filename: "{app}\Freefall.exe"
Name: "{userdesktop}\Freefall"; Filename: "{app}\Freefall.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Freefall.exe"; Description: "Open Freefall"; Flags: postinstall nowait skipifsilent
