; Script de Inno Setup para Socius Desktop
; Genera el instalador único SociusDesktop_Setup.exe

#define MyAppName "Socius Desktop"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Socius AI"
#define MyAppExeName "Socius Desktop.exe"

[Setup]
AppId={{8B47E319-3F21-4889-80BA-D15E9381A632}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\SociusDesktop
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=dist\installer
OutputBaseFilename=SociusDesktop_Setup_v{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "startupicon"; Description: "Iniciar Socius Desktop al arrancar Windows"; GroupDescription: "Inicio automático:"

[Files]
; Archivos principales de la aplicación
Source: "dist\win-unpacked\*"; DestDir: "{app}"; Excludes: ".env,.env.*,settings*.json,memory\*,*.pem,*.key,.socius-token"; Flags: ignoreversion recursesubdirs createallsubdirs
; Servidor silencioso compilado
Source: "dist\server\socius-server\*"; DestDir: "{app}\resources\server"; Excludes: ".env,.env.*,settings*.json,memory\*,*.pem,*.key,.socius-token"; Flags: ignoreversion recursesubdirs createallsubdirs
; Archivos de configuración y modelos 3D
Source: "models\*"; DestDir: "{app}\models"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: ".env.example"; DestDir: "{app}"; DestName: ".env"; Flags: onlyifdoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: startupicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent


