; LitManager installer (Inno Setup 6). Build with installer\build.ps1, which passes:
;   AppVersion, AddinAssembly (full .NET name of the add-in), AddinDll, AppSource (PyInstaller folder).
; Installs for all users in Program Files by default (administrator approval); setup also offers
; "install for me only" (no administrator rights). The Word add-in and start-with-Windows are set up
; for the Windows account that runs setup. The library, the database and %APPDATA%\LitManager
; (settings) are never touched by install, update or uninstall.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef AddinAssembly
  #error AddinAssembly not defined - build with installer\build.ps1
#endif

[Setup]
AppId={{5DD5C9D6-6946-473A-9272-21FEB0E21503}
AppName=LitManager
AppVersion={#AppVersion}
AppVerName=LitManager {#AppVersion}
AppPublisher=Pingdong Liang
AppPublisherURL=https://github.com/pingdongliang/LitManager
AppSupportURL=https://github.com/pingdongliang/LitManager/issues
AppUpdatesURL=https://github.com/pingdongliang/LitManager/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\LitManager
DisableDirPage=auto
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
; the Word add-in and start-with-Windows are registered per user on purpose
UsedUserAreasWarning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=LitManager-Setup-{#AppVersion}
SetupIconFile=..\litman.ico
UninstallDisplayIcon={app}\LitManager.exe
UninstallDisplayName=LitManager
Compression=lzma2/max
SolidCompression=yes
; compress on several threads in a separate process (much faster than one thread)
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"
Name: "autostart"; Description: "Start LitManager when I sign in"; Flags: unchecked

[Files]
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#AddinDll}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[InstallDelete]
; files of the previous version that a new build may no longer contain
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\LitManager"; Filename: "{app}\LitManager.exe"
Name: "{autodesktop}\LitManager"; Filename: "{app}\LitManager.exe"; Tasks: desktopicon

[Registry]
#include "addin-registry.iss"
Root: HKCU; Subkey: "Software\Microsoft\Office\Word\Addins\LitManager.WordAddin"; ValueType: string; ValueName: "FriendlyName"; ValueData: "LitManager"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Office\Word\Addins\LitManager.WordAddin"; ValueType: string; ValueName: "Description"; ValueData: "Citations from your LitManager library"
Root: HKCU; Subkey: "Software\Microsoft\Office\Word\Addins\LitManager.WordAddin"; ValueType: dword; ValueName: "LoadBehavior"; ValueData: 3
; the add-in finds the app through InstallDir
Root: HKCU; Subkey: "Software\LitManager"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "LitManager"; ValueData: """{app}\LitManager.exe"" --tray"; Tasks: autostart

[Run]
Filename: "{app}\LitManager.exe"; Description: "Start LitManager"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM LitManager.exe /F"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
function AddinCodeBase(Param: String): String;
begin
  Result := 'file:///' + ExpandConstant('{app}\LitManagerWord.dll');
  StringChangeEx(Result, '\', '/', True);
end;

function WordIsOpen(): Boolean;
begin
  Result := FindWindowByClassName('OpusApp') <> 0;
end;

function WaitForWordClosed(): Boolean;
begin
  Result := True;
  while WordIsOpen() do
    if SuppressibleMsgBox('Close Word to continue.', mbInformation, MB_OKCANCEL, IDCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
end;

const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{5DD5C9D6-6946-473A-9272-21FEB0E21503}_is1';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

var
  KeepAutostart: Boolean;

{ An all-users install replaces an earlier "for me only" install (settings and library are kept). }
function RemovePerUserCopy(): String;
var
  Cmd, OldDir, Dummy: String;
  Code, I: Integer;
begin
  Result := '';
  if not RegQueryStringValue(HKCU, UninstKey, 'UninstallString', Cmd) then Exit;
  RegQueryStringValue(HKCU, UninstKey, 'InstallLocation', OldDir);
  KeepAutostart := RegQueryStringValue(HKCU, RunKey, 'LitManager', Dummy);
  if not Exec(RemoveQuotes(Cmd), '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE,
              ewWaitUntilTerminated, Code) then
  begin
    Result := 'Could not remove the earlier LitManager installed for this user only. ' +
              'Uninstall it in Settings > Apps, then run setup again.';
    Exit;
  end;
  { the uninstaller finishes in a second process; wait until it is done }
  for I := 1 to 60 do
  begin
    if not RegKeyExists(HKCU, UninstKey) then Break;
    Sleep(500);
  end;
  { leftovers only; never anything outside the old LitManager program folder }
  if (Pos('\programs\litmanager', Lowercase(OldDir)) > 0) and DirExists(OldDir) then
    DelTree(OldDir, True, True, True);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not WaitForWordClosed() then
  begin
    Result := 'Word is open. Close Word and run setup again.';
    Exit;
  end;
  if IsAdminInstallMode() then
    Result := RemovePerUserCopy()
  else if RegKeyExists(HKLM, UninstKey) then
    Result := 'LitManager is already installed for all users. Run setup again and choose to install for all users.';
end;

{ True when the UTF-16 data names LitManager, in any letter case. }
function NamesLitManager(const Data: AnsiString): Boolean;
var
  I: Integer;
  S: AnsiString;
begin
  S := '';
  { keep every other byte (the low byte of each UTF-16 character) }
  for I := 1 to Length(Data) do
    if (I mod 2) = 1 then
      S := S + Data[I];
  Result := Pos('litmanager', Lowercase(S)) > 0;
end;

{ Word turns off an add-in that failed once; clear that flag for LitManager. }
procedure ClearWordDisabledItems();
var
  Versions, Names: TArrayOfString;
  I, J: Integer;
  Key: String;
  Data: AnsiString;
begin
  if not RegGetSubkeyNames(HKCU, 'Software\Microsoft\Office', Versions) then Exit;
  for I := 0 to GetArrayLength(Versions) - 1 do
  begin
    Key := 'Software\Microsoft\Office\' + Versions[I] + '\Word\Resiliency\DisabledItems';
    if RegGetValueNames(HKCU, Key, Names) then
      for J := 0 to GetArrayLength(Names) - 1 do
        if RegQueryBinaryValue(HKCU, Key, Names[J], Data) then
          if NamesLitManager(Data) then
            RegDeleteValue(HKCU, Key, Names[J]);
  end;
end;

{ Moving from a development copy (the code folder run with its own Python): keep its settings and start-with-Windows. }
procedure MigrateFromDevCopy();
var
  OldDir, NewCfg, Bat: String;
begin
  NewCfg := ExpandConstant('{userappdata}\LitManager\config.json');
  if RegQueryStringValue(HKCU, 'Software\LitManager', 'InstallDir', OldDir) then
    if (CompareText(OldDir, ExpandConstant('{app}')) <> 0) and FileExists(OldDir + '\config.json')
       and not FileExists(NewCfg) then
    begin
      ForceDirectories(ExtractFileDir(NewCfg));
      FileCopy(OldDir + '\config.json', NewCfg, True);
    end;
  Bat := ExpandConstant('{userstartup}\LitManager.bat');
  if FileExists(Bat) then
  begin
    DeleteFile(Bat);
    RegWriteStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'LitManager',
      '"' + ExpandConstant('{app}\LitManager.exe') + '" --tray');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    MigrateFromDevCopy();
  if CurStep = ssPostInstall then
  begin
    ClearWordDisabledItems();
    if KeepAutostart then
      RegWriteStringValue(HKCU, RunKey, 'LitManager', '"' + ExpandConstant('{app}\LitManager.exe') + '" --tray');
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := WaitForWordClosed();
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKCU, RunKey, 'LitManager');
end;
