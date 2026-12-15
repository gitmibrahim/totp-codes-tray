; installer.iss - Inno Setup script for TOTP Codes Tray
; Built by:  powershell -ExecutionPolicy Bypass -File build.ps1 -Installer
; Output:    dist\TOTPCodesTraySetup.exe  (the single file you ship)

#define AppName "TOTP Codes Tray"
#define AppExe "TOTP Codes Tray.exe"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "build"
#endif

[Setup]
; Fixed id: lets a newer setup upgrade an existing install in place
AppId={{FABAFEE0-E931-4F7F-9F85-B0F28E8A5157}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=TOTP Codes Tray
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
; Just me (no admin needed) or all users (asks for permission via the Windows UAC prompt)
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
ShowLanguageDialog=no
SetupIconFile={#SourceDir}\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
VersionInfoDescription={#AppName} setup
OutputDir={#SourcePath}\dist
OutputBaseFilename=TOTPCodesTraySetup
Compression=lzma2
SolidCompression=yes
; The app is a tray app with no window, so Setup closes it itself (see [Code])
CloseApplications=no

[Tasks]
Name: "startup"; Description: "Start {#AppName} when Windows starts"; GroupDescription: "Options:"
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Options:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Same entry the app's own "Start with Windows" menu item uses
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExe}"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
procedure CloseRunningApp;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM "{#AppExe}"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  CloseRunningApp;   // so the exe can be replaced when upgrading
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  CloseRunningApp;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if MsgBox('Also delete your saved 2FA accounts and settings?' + #13#10 +
              '(Choose No to keep them in case you reinstall later.)',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{userappdata}\{#AppName}'), True, True, True);
  end;
end;
