; Inno Setup script — produces ProjectIQ_Setup.exe
#define AppName "ProjectIQ"
#define AppVersion "2.12.1"
#define AppPublisher "ProjectIQ"
#define AppExe "ProjectIQ.exe"

[Setup]
AppId={{6F2C1E3A-9B7D-4C51-A8E2-5D3F7B19C604}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=ProjectIQ_Setup
SetupIconFile=..\projectiq\assets\projectiq.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0
CloseApplications=yes
; ProjectIQ holds this mutex while running, so Setup and the uninstaller ask the user to close it first
AppMutex=ProjectIQ_AppMutex,Global\ProjectIQ_AppMutex
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\ProjectIQ\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; "Open with ProjectIQ" for supported project files (does not change existing default apps)
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".blend"; ValueData: ""; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".drp"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".aep"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".aepx"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\SupportedTypes"; ValueType: string; ValueName: ".uproject"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExe}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
; "Start ProjectIQ with Windows" is switched on from Settings; uninstalling removes it
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "ProjectIQ"; Flags: dontcreatekey uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.blend\OpenWithList\{#AppExe}"; ValueType: none; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\.drp\OpenWithList\{#AppExe}"; ValueType: none; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\.aep\OpenWithList\{#AppExe}"; ValueType: none; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\.uproject\OpenWithList\{#AppExe}"; ValueType: none; Flags: uninsdeletekey

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
{ Put ProjectIQ's After Effects helper (activity per task) into every installed After Effects' Scripts\Startup
  folder while the installer has administrator rights. Removed again on uninstall. }
procedure ForEachAE(Install: Boolean);
var
  FR: TFindRec;
  Base, Dest, Src: String;
begin
  Base := ExpandConstant('{commonpf}\Adobe\');
  Src := ExpandConstant('{app}\_internal\projectiq\integrations\aftereffects\ProjectIQ_Helper.jsx');
  if FindFirst(Base + 'Adobe After Effects*', FR) then
  begin
    try
      repeat
        if (FR.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          Dest := Base + FR.Name + '\Support Files\Scripts\Startup';
          if DirExists(Base + FR.Name + '\Support Files\Scripts') then
          begin
            if Install then
            begin
              ForceDirectories(Dest);
              FileCopy(Src, Dest + '\ProjectIQ_Helper.jsx', False);
            end
            else
              DeleteFile(Dest + '\ProjectIQ_Helper.jsx');
          end;
        end;
      until not FindNext(FR);
    finally
      FindClose(FR);
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    ForEachAE(True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    ForEachAE(False);
end;
