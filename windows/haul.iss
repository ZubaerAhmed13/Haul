; Installs for the current user only, so no administrator password is needed.
[Setup]
AppId={{6E0B1C52-6E8B-4C6D-9C39-7E1C6A3F4B10}
AppName=Haul
AppVersion={#Version}
AppPublisher=Zubaer Ahmed
DefaultDirName={localappdata}\Programs\Haul
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=Haul-Windows-Setup
SetupIconFile=haul.ico
UninstallDisplayIcon={app}\haul.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\browser"

[Files]
Source: "..\build\win\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Haul"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\app\app.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\haul.ico"
Name: "{autodesktop}\Haul"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\app\app.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\haul.ico"; Tasks: desktopicon

[Registry]
; haul://open lets the browser extension start Haul
Root: HKCU; Subkey: "Software\Classes\haul"; ValueType: string; ValueData: "URL:Haul"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\haul"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\haul\shell\open\command"; ValueType: string; ValueData: """{app}\python\pythonw.exe"" -s ""{app}\app\app.py"" ""%1"""

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\app\app.py"""; WorkingDir: "{app}\app"; Description: "{cm:LaunchProgram,Haul}"; Flags: nowait postinstall skipifsilent

; after an update that Haul started itself
Filename: "{app}\python\pythonw.exe"; Parameters: "-s ""{app}\app\app.py"""; WorkingDir: "{app}\app"; Flags: nowait; Check: Relaunch

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "-s ""{app}\app\app.py"" --quit"; Flags: runhidden; RunOnceId: "Quit"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"

[Code]
function Relaunch: Boolean;
begin
  Result := ExpandConstant('{param:relaunch|0}') = '1';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\python\python.exe')) then
    Exec(ExpandConstant('{app}\python\python.exe'), ExpandConstant('-s "{app}\app\app.py" --quit'), '',
      SW_HIDE, ewWaitUntilTerminated, Code);
end;
