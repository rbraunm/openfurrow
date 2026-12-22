; SPDX-License-Identifier: Apache-2.0
; Built by scripts/windowsInstaller.py, which gives version, build (the folder of files) and output.
#define name "OpenFurrow"

[Setup]
AppId={{6F0B8C0A-0F6B-4C55-9C2E-0C6C8A5B7D21}
AppName={#name}
AppVersion={#version}
AppPublisher=The OpenFurrow project
AppPublisherURL=https://github.com/rbraunm/openfurrow
DefaultDirName={autopf}\{#name}
DefaultGroupName={#name}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile={#build}\LICENSE.txt
SetupIconFile={#build}\openfurrow.ico
UninstallDisplayIcon={app}\openfurrow.ico
UninstallDisplayName={#name}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir={#output}
OutputBaseFilename=OpenFurrow-{#version}-setup
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[Files]
Source: "{#build}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{autoprograms}\{#name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-P ""{app}\start.pyw"""; IconFilename: "{app}\openfurrow.ico"; Comment: "Agricultural trials: plan, rate, analyse, report"
Name: "{autodesktop}\{#name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-P ""{app}\start.pyw"""; IconFilename: "{app}\openfurrow.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-P ""{app}\start.pyw"""; Description: "{cm:LaunchProgram,{#name}}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{app}\python\pythonw.exe"; Parameters: "-P -m openfurrow.desktop --stop"; RunOnceId: "Stop"; Flags: runhidden

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\python\pythonw.exe')) then
    Exec(ExpandConstant('{app}\python\pythonw.exe'), '-P -m openfurrow.desktop --stop', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;
