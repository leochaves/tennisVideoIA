; Instalador do Tennis Video IA (Inno Setup 6). Gerado por instalador\montar.py.
; Instala na pasta do usuário (sem pedir administrador), então o app pode gravar na própria pasta.

#define Nome "Tennis Video IA"
#define Versao "1.0"

[Setup]
AppId={{6E4B1C2A-8F3D-4D7B-9A51-2C0E7B3F9D11}
AppName={#Nome}
AppVersion={#Versao}
AppPublisher=Leo
DefaultDirName={localappdata}\Programs\{#Nome}
DefaultGroupName={#Nome}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=build
OutputBaseFilename=TennisVideoIA-Instalador-{#Versao}
SetupIconFile=tennis.ico
UninstallDisplayIcon={app}\tennis.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "atalho"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "build\app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#Nome}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\tennis.ico"
Name: "{autodesktop}\{#Nome}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\tennis.ico"; Tasks: atalho

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\app\app.py"""; WorkingDir: "{app}"; Description: "Abrir o {#Nome}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; o que o app cria sozinho dentro da pasta dele: cache do Python, pacote do vídeo vertical, cache da IA.
; Os vídeos, marcações e gerados ficam na pasta dos vídeos e não são tocados.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\ia"
Type: filesandordirs; Name: "{app}\third_party"
Type: files; Name: "{app}\.app.lock"
Type: files; Name: "{app}\painel_config.json"

[Code]
// A janela do app é o WebView2 (vem no Windows 11 e no Windows 10 atualizado). Se faltar, avisa.
function TemWebView2(): Boolean;
var v: String;
begin
  Result :=
    RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) or
    RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) or
    RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v);
  Result := Result and (v <> '') and (v <> '0.0.0.0');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and not TemWebView2() then
    MsgBox('Falta o Microsoft Edge WebView2 neste computador. Ele é gratuito e o app precisa dele para abrir a janela.' + #13#10 + #13#10 +
           'Baixe em: https://go.microsoft.com/fwlink/p/?LinkId=2124703', mbInformation, MB_OK);
end;
