; Inno Setup script: dist\SoftRobotSim-<version>-Windows-Setup.exe from the PyInstaller folder build
; dist\SoftRobotSim\. Built by packaging\build_windows.ps1:
;   iscc /DAppVersion=0.3.0 packaging\windows\SoftRobotSim.iss
;
; Installs per user by default (no administrator rights; %LOCALAPPDATA%\Programs\SoftRobot Sim), with a
; Start-menu entry, an optional desktop shortcut and an uninstaller in "Installed apps". Your results and
; calibrations (%LOCALAPPDATA%\SoftRobotSim) are kept when uninstalling.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; never change AppId: it is how Windows recognises upgrades of the same app
AppId={{0BEDBFD0-352B-440B-816B-2B3F583ABF6B}
AppName=SoftRobot Sim
AppVersion={#AppVersion}
AppVerName=SoftRobot Sim {#AppVersion}
AppPublisher=kiranthiyagarajan
AppPublisherURL=https://github.com/kiranthiyagarajan/softrobot-sim
AppSupportURL=https://github.com/kiranthiyagarajan/softrobot-sim/issues
AppUpdatesURL=https://github.com/kiranthiyagarajan/softrobot-sim/releases
DefaultDirName={autopf}\SoftRobot Sim
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\..\dist
OutputBaseFilename=SoftRobotSim-{#AppVersion}-Windows-Setup
SetupIconFile=..\..\ui\icon.ico
UninstallDisplayIcon={app}\SoftRobotSim.exe
UninstallDisplayName=SoftRobot Sim
LicenseFile=..\..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; remove files of an older version before copying the new one
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\SoftRobotSim\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SoftRobot Sim"; Filename: "{app}\SoftRobotSim.exe"; Comment: "Design analysis for 3-D printed soft robots"
Name: "{autodesktop}\SoftRobot Sim"; Filename: "{app}\SoftRobotSim.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SoftRobotSim.exe"; Description: "{cm:LaunchProgram,SoftRobot Sim}"; Flags: nowait postinstall skipifsilent
