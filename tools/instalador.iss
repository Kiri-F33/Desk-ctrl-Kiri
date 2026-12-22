; Instalador do Desk-ctrl, só para o usuário atual (sem pedir administrador).
; Gerado por tools/build_exe.py, que informa a versão.
#ifndef Versao
  #error Rode tools/build_exe.py
#endif
#define Nome "Desk-ctrl"
#define Pagina "https://github.com/Kiri-F33/Desk-ctrl-Kiri"

[Setup]
AppId={{6E0B7C52-3C0B-4E0C-9A57-2F0C7B1D8E41}
AppName={#Nome}
AppVersion={#Versao}
AppVerName={#Nome}
AppPublisher=Kiri-F33
AppPublisherURL={#Pagina}
AppSupportURL={#Pagina}/issues
AppUpdatesURL={#Pagina}/releases
VersionInfoVersion={#Versao}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Nome}
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
LicenseFile=..\LICENSE
SetupIconFile=..\assets\desk-ctrl.ico
UninstallDisplayIcon={app}\{#Nome}.exe
OutputDir=..\dist
OutputBaseFilename={#Nome}-Setup-{#Versao}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern dynamic
CloseApplications=no
AppMutex=Local\{#Nome}.Tray

[Languages]
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ptbr.ComWindows=Abrir junto com o Windows
en.ComWindows=Start with Windows
ptbr.ApagarDados=Apagar também as suas configurações do Desk-ctrl (apelidos, horários, atalhos e cor)?
en.ApagarDados=Also delete your Desk-ctrl settings (names, schedules, hotkeys and color)?
ptbr.DevolverLuzes=O Desk-ctrl pausou o serviço de luzes da ASUS. Quer religá-lo agora? O Windows vai pedir permissão.
en.DevolverLuzes=Desk-ctrl paused the ASUS lighting service. Turn it back on now? Windows will ask for permission.

[Tasks]
Name: "comwindows"; Description: "{cm:ComWindows}"; Check: PrimeiraVez
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Sobras de uma versão anterior não podem se misturar com a nova.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\{#Nome}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
; Textos completos da GPL v3 (AltSnap) e da LGPL v3 (Qt e PySide6).
Source: "..\licenses\*.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#Nome}"; Filename: "{app}\{#Nome}.exe"; AppUserModelID: "{#Nome}.Tray"; Comment: "Brilho, baterias e luzes"
Name: "{userdesktop}\{#Nome}"; Filename: "{app}\{#Nome}.exe"; AppUserModelID: "{#Nome}.Tray"; Tasks: desktopicon
Name: "{userprograms}\{cm:UninstallProgram,{#Nome}}"; Filename: "{uninstallexe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#Nome}"; ValueData: """{app}\{#Nome}.exe"""; Tasks: comwindows

[Run]
Filename: "{app}\{#Nome}.exe"; Description: "{cm:LaunchProgram,{#Nome}}"; Flags: nowait postinstall skipifsilent
; Atualização pedida dentro do app: sem perguntas, e o app abre de novo no fim.
Filename: "{app}\{#Nome}.exe"; Flags: nowait skipifnotsilent; Check: PedidaPeloApp

[Code]
const
  ChaveRun = 'Software\Microsoft\Windows\CurrentVersion\Run';
  ChaveAprovado = 'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run';
  ChaveDesinstalar = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0B7C52-3C0B-4E0C-9A57-2F0C7B1D8E41}_is1';
  ChaveApp = 'Software\{#Nome}';

procedure FecharApp(Pasta: String);
var
  Codigo: Integer;
begin
  if FileExists(Pasta + '{#Nome}.exe') then
    Exec(Pasta + '{#Nome}.exe', '--quit', '', SW_HIDE, ewWaitUntilTerminated, Codigo);
end;

function PrimeiraVez: Boolean;
begin
  { Na atualização vale o que a pessoa já escolheu nas Configurações. }
  Result := not RegKeyExists(HKCU, ChaveDesinstalar);
end;

function PedidaPeloApp: Boolean;
begin
  Result := ExpandConstant('{param:ATUALIZAR|0}') = '1';
end;

function InitializeSetup: Boolean;
var
  Pasta: String;
begin
  if RegQueryStringValue(HKCU, ChaveDesinstalar, 'InstallLocation', Pasta) then
    FecharApp(AddBackslash(Pasta));
  Result := True;
end;

function InitializeUninstall: Boolean;
begin
  FecharApp(ExpandConstant('{app}\'));
  Result := True;
end;

procedure CurUninstallStepChanged(Etapa: TUninstallStep);
var
  Codigo: Integer;
  Marca: Cardinal;
  Valor: String;
begin
  if Etapa <> usPostUninstall then
    exit;
  { Só tira o início automático se ele for desta instalação. }
  if RegQueryStringValue(HKCU, ChaveRun, '{#Nome}', Valor) and
     (Pos(Uppercase(ExpandConstant('{app}\')), Uppercase(Valor)) > 0) then
  begin
    RegDeleteValue(HKCU, ChaveRun, '{#Nome}');
    RegDeleteValue(HKCU, ChaveAprovado, '{#Nome}');
  end;
  if RegQueryDWordValue(HKCU, ChaveApp, 'LuzesDaAsusPausadas', Marca) and (Marca = 1) then
    if SuppressibleMsgBox(CustomMessage('DevolverLuzes'), mbConfirmation, MB_YESNO, IDNO) = IDYES then
      if ShellExec('runas', ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), '-NoProfile -WindowStyle Hidden -Command "Set-Service LightingService -StartupType Automatic; Start-Service LightingService"', '', SW_HIDE, ewWaitUntilTerminated, Codigo) then
        RegDeleteKeyIncludingSubkeys(HKCU, ChaveApp);
  if SuppressibleMsgBox(CustomMessage('ApagarDados'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
  begin
    DelTree(ExpandConstant('{userappdata}\{#Nome}'), True, True, True);
    DelTree(ExpandConstant('{localappdata}\desk-ctrl'), True, True, True);
  end;
end;
