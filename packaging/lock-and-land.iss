; Inno Setup script: per-user install, no admin rights. Built by packaging\build_windows.ps1.
#ifndef AppVersion
  #define AppVersion "0.7.1"
#endif
; legacy: the internal name from before 0.7.1 (lock_and_land/legacy.py). Remove with it in 0.7.3.
#define OldName "jobhunter"

[Setup]
AppId={{6E1F3B2A-9C4D-4F7E-8A51-2B7C0D9E4F31}
AppName=Lock & Land
AppVerName=Lock & Land {#AppVersion}
AppVersion={#AppVersion}
AppPublisher=Lock & Land (personal)
DefaultDirName={localappdata}\Programs\lock-and-land
; an update from before the rename installs into the new folder too (the old one is removed below)
UsePreviousAppDir=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=LockAndLand-setup-{#AppVersion}
SetupIconFile=..\build\assets\lock-and-land.ico
UninstallDisplayIcon={app}\LockAndLand.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible
ShowLanguageDialog=auto

[Languages]
; Inno Setup ships both message files for free. The wizard picks the one that matches Windows and lets you change it.
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[CustomMessages]
en.TaskAutostart=Start Lock && Land when I sign in to Windows (runs the background schedule)
es.TaskAutostart=Abrir Lock && Land al iniciar sesión en Windows (hace las búsquedas en segundo plano)
en.TaskDesktop=Desktop shortcut
es.TaskDesktop=Acceso directo en el escritorio
en.RunNow=Start Lock && Land now
es.RunNow=Abrir Lock && Land ahora
en.DataTitle=Data folder
es.DataTitle=Carpeta de datos
en.DataQuestion=Where should Lock & Land keep your settings, CVs, letters and encrypted database?
es.DataQuestion=¿Dónde debe guardar Lock & Land tus ajustes, CV, cartas y la base de datos cifrada?
en.DataHint=Pick a local folder (not OneDrive). Passwords and sign-ins never go here: they are stored in Windows Credential Manager.
es.DataHint=Elige una carpeta local (no OneDrive). Las contraseñas e inicios de sesión nunca van aquí: se guardan en el Administrador de credenciales de Windows.
en.Removed=Lock & Land was removed. Your data folder and the "lock-and-land" entries in Windows Credential Manager were kept. Delete them yourself if you no longer need them (keep your recovery key if you might reinstall).
es.Removed=Lock & Land se ha desinstalado. Se han conservado tu carpeta de datos y las entradas «lock-and-land» del Administrador de credenciales de Windows. Bórralas tú si ya no las necesitas (guarda tu clave de recuperación si quizá vuelvas a instalarlo).

[Tasks]
Name: "autostart"; Description: "{cm:TaskAutostart}"; Flags: checkedonce
Name: "desktopicon"; Description: "{cm:TaskDesktop}"; Flags: unchecked

[Files]
Source: "..\dist\lock-and-land\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; licence notices next to LockAndLand.exe, where people look for them (also inside _internal)
Source: "..\build\THIRD-PARTY-NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; the program folder from before the rename (your data folder is elsewhere and is moved by the app itself)
Type: filesandordirs; Name: "{localappdata}\Programs\{#OldName}"
; shortcuts from before the rename
Type: files; Name: "{userprograms}\{#OldName}.lnk"
Type: files; Name: "{userdesktop}\{#OldName}.lnk"

[Icons]
Name: "{userprograms}\Lock & Land"; Filename: "{app}\LockAndLand.exe"
Name: "{userdesktop}\Lock & Land"; Filename: "{app}\LockAndLand.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "lock-and-land"; ValueData: """{app}\LockAndLand.exe"" --tray"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\LockAndLand.exe"; Description: "{cm:RunNow}"; Flags: nowait postinstall skipifsilent runasoriginaluser
; the in-app updater installs silently with /RELAUNCH=1: start the new version when it is done
Filename: "{app}\LockAndLand.exe"; Flags: nowait runasoriginaluser; Check: WantRelaunch

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM LockAndLand.exe /F"; Flags: runhidden; RunOnceId: "StopApp"
; the AI assistant helper, if Claude Desktop is running it
Filename: "{cmd}"; Parameters: "/C taskkill /IM lock-and-land-mcp.exe /F"; Flags: runhidden; RunOnceId: "StopHelper"

[Code]
var
  DataPage: TInputDirWizardPage;

function PointerFile(): String;
begin
  Result := ExpandConstant('{userappdata}\lock-and-land\home.txt');
end;

{ legacy: where an install from before the rename keeps its pointer. The new pointer starts out naming the same
  data folder; the app moves that folder to the new name itself, once the update has proven healthy. }
function OldPointerFile(): String;
begin
  Result := ExpandConstant('{userappdata}\{#OldName}\home.txt');
end;

{ legacy: the old program must not keep running from the folder that is about to be removed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM {#OldName}.exe /F', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM lockandland-mcp.exe /F', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

procedure InitializeWizard();
var
  Existing: AnsiString;
  Def: String;
begin
  Def := ExpandConstant('{localappdata}\lock-and-land');
  if LoadStringFromFile(PointerFile(), Existing) then
    Def := Trim(String(Existing))
  else if LoadStringFromFile(OldPointerFile(), Existing) then
    Def := Trim(String(Existing))
  else if DirExists(ExpandConstant('{localappdata}\{#OldName}')) then
    Def := ExpandConstant('{localappdata}\{#OldName}');
  DataPage := CreateInputDirPage(wpSelectDir, CustomMessage('DataTitle'), CustomMessage('DataQuestion'),
    CustomMessage('DataHint'), False, '');
  DataPage.Add('');
  DataPage.Values[0] := Def;
end;

function HasAppData(Dir: String): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + 'config.yaml') or FileExists(AddBackslash(Dir) + 'data\lock-and-land.db')
    or FileExists(AddBackslash(Dir) + 'data\{#OldName}.db');
end;

function DirHasFiles(Dir: String): Boolean;
var
  F: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Dir) + '*', F) then
  begin
    try
      repeat
        if (F.Name <> '.') and (F.Name <> '..') then
        begin
          Result := True;
          Break;
        end;
      until not FindNext(F);
    finally
      FindClose(F);
    end;
  end;
end;

{ A drive root (F:\), the home folder or a folder that already holds other files never becomes the data folder
  itself: it gets its own "Lock and Land" subfolder, so the app never treats the rest as its own. A folder that
  already has Lock & Land data is kept (the app lifts data out of a drive root by itself at the next start). }
function OwnFolder(Dir: String): String;
var
  D: String;
begin
  D := RemoveBackslashUnlessRoot(Trim(Dir));
  Result := D;
  if HasAppData(D) then
    Exit;
  if (Length(D) <= 3) or (CompareText(D, RemoveBackslashUnlessRoot(ExpandConstant('{%USERPROFILE}'))) = 0)
     or (DirExists(D) and DirHasFiles(D)) then
    Result := AddBackslash(D) + 'Lock and Land';
end;

function WantRelaunch(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    DataPage.Values[0] := OwnFolder(DataPage.Values[0]);
    ForceDirectories(DataPage.Values[0]);
    ForceDirectories(ExtractFileDir(PointerFile()));
    SaveStringToFile(PointerFile(), DataPage.Values[0], False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    MsgBox(CustomMessage('Removed'), mbInformation, MB_OK);
end;
