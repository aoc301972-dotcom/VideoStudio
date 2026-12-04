; استوديو الفيديو — ملف التثبيت
[Setup]
AppId={{AFBFBC72-637C-452C-8191-CEA2631866E2}
AppName=استوديو الفيديو
AppVersion=1.0.1
AppPublisher=VideoStudio
DefaultDirName={autopf}\VideoStudio
DefaultGroupName=استوديو الفيديو
OutputDir=Output
OutputBaseFilename=VideoStudio_Setup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\VideoStudio.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\VideoStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

Source: "fonts\NotoNaskhArabic.ttf"; DestDir: "{autofonts}"; FontInstall: "Noto Naskh Arabic"; Flags: onlyifdoesntexist uninsneveruninstall skipifsourcedoesntexist

[Icons]
Name: "{group}\استوديو الفيديو"; Filename: "{app}\VideoStudio.exe"
Name: "{autodesktop}\استوديو الفيديو"; Filename: "{app}\VideoStudio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoStudio.exe"; Description: "{cm:LaunchProgram,استوديو الفيديو}"; Flags: nowait postinstall skipifsilent
