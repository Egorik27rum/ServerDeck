#ifndef AppVersion
#define AppVersion "0.3.8"
#endif

[Setup]
AppId=Egorik27rum.GameServerClient
AppName=ServerDeck
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\Game Server Client
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
SetupIconFile=modes\zomboid\mc_client\assets\app.ico
CloseApplications=yes
RestartApplications=no
OutputBaseFilename=GameServerClient-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern dark includetitlebar

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Files]
Source: "dist\GameServerClient\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{autoprograms}\Game Server Client.lnk"
Type: files; Name: "{autoprograms}\Game Server Client Setup.lnk"

Type: files; Name: "{autoprograms}\RealmDesk.lnk"
Type: files; Name: "{autoprograms}\RealmDesk Setup.lnk"

[Icons]
Name: "{autoprograms}\ServerDeck"; Filename: "{app}\GameServerClient.exe"
Name: "{autoprograms}\ServerDeck Setup"; Filename: "{app}\GameServerClient.exe"; Parameters: "--setup"

[Run]
Filename: "{app}\GameServerClient.exe"; Description: "{cm:LaunchProgram,ServerDeck}"; Flags: nowait postinstall skipifsilent
