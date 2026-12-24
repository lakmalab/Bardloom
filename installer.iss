; Inno Setup script for the Clapboard Windows installer.
; Build:  ISCC /DAppVersion=7u installer.iss   (after:  pyinstaller clapboard.spec --noconfirm)
#ifndef AppVersion
  #define AppVersion "7u"
#endif

[Setup]
AppId={{1A89F4B7-3695-40FE-8EF7-5A7A14FE0BD1}
AppName=Clapboard
AppVersion={#AppVersion}
AppPublisher=Ratnesh Jha
AppPublisherURL=https://github.com/ratneshjha/Clapboard
AppSupportURL=https://github.com/ratneshjha/Clapboard/issues
DefaultDirName={autopf}\Clapboard
DefaultGroupName=Clapboard
DisableProgramGroupPage=yes
; installs for the current user only, so no administrator password is needed
PrivilegesRequired=lowest
LicenseFile=LICENSE
SetupIconFile=assets\clapboard.ico
UninstallDisplayIcon={app}\Clapboard.exe
OutputDir=installer_out
OutputBaseFilename=ClapboardSetup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "dist\Clapboard\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Clapboard"; Filename: "{app}\Clapboard.exe"
Name: "{autodesktop}\Clapboard"; Filename: "{app}\Clapboard.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Clapboard.exe"; Description: "Start Clapboard now"; Flags: nowait postinstall skipifsilent

; The uninstaller removes the program only. Your projects, settings and API keys stay in
; %APPDATA%\Clapboard\data, so reinstalling or updating never loses them.
