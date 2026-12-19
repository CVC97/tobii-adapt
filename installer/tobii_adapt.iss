; Inno Setup script for the Windows installer.
; Built by .github/workflows/release.yml:
;   ISCC.exe /DAppVersion=X.Y.Z installer\tobii_adapt.iss
; Installs per user (no admin rights needed), so the in-app updater can
; replace the installation on lab PCs without IT.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; Never change AppId: it is how Windows recognises updates of the same app.
AppId={{7643B87C-DFF1-48BE-8915-F1AAA981C29C}
AppName=tobii_adapt
AppVersion={#AppVersion}
AppPublisher=PER working group
DefaultDirName={autopf}\tobii_adapt
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=tobii_adapt-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\tobii_adapt.exe

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
; Remove the previous build first, so files dropped in a new version (old
; modules, removed stimuli) do not linger. Session data lives elsewhere
; (Documents\tobii_adapt) and is never touched.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\tobii_adapt\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\tobii_adapt"; Filename: "{app}\tobii_adapt.exe"
Name: "{autodesktop}\tobii_adapt"; Filename: "{app}\tobii_adapt.exe"; Tasks: desktopicon

[Run]
; Normal install: offer to start the app at the end.
Filename: "{app}\tobii_adapt.exe"; Description: "Start tobii_adapt"; Flags: nowait postinstall skipifsilent
; Silent install (in-app update): restart the app automatically.
Filename: "{app}\tobii_adapt.exe"; Flags: nowait; Check: WizardSilent
