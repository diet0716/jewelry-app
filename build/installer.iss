; 귀금속거래관리 설치 프로그램 (Inno Setup 6)
; 빌드: ISCC /DAppVersion=1.4.0 /DSourceDir=..\dist\귀금속거래관리 /DOutDir=..\dist build\installer.iss
; - 데이터(data, backup, exports, settings.json)는 프로그램이 처음 실행될 때 만들고, 설치·업데이트·제거 때 건드리지 않는다.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\귀금속거래관리"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif
#define AppName "귀금속거래관리"
#define AppExe "귀금속거래관리.exe"

[Setup]
AppId={{6F1B2C4E-8D3A-4F7B-9E21-5A7C3D9B0F42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppName}
DefaultDirName={code:DefaultInstallDir}
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir={#OutDir}
OutputBaseFilename=jewelry-setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
AppMutex=JewelryAppRunningMutex
CloseApplications=no
SetupLogging=yes

[Languages]
#ifexist "compiler:Languages\Korean.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로 가기 만들기"; GroupDescription: "바로 가기:"

[InstallDelete]
; 업데이트 전에 예전 프로그램 부품을 지운다(예전 버전 파일이 남아 문제를 일으키지 않도록). 데이터는 그대로.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "지금 프로그램 실행"; Flags: nowait postinstall skipifsilent
; 자동 업데이트(/RUNAFTER)로 조용히 설치했을 때는 끝나면 프로그램을 다시 연다
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: RunAfterUpdate

[Code]
function GetDriveType(lpRootPathName: String): Cardinal;
  external 'GetDriveTypeW@kernel32.dll stdcall';

function DefaultInstallDir(Param: String): String;
begin
  { 3 = 고정 디스크(하드/SSD). D 드라이브가 있으면 D:\, 없으면 C:\ }
  if GetDriveType('D:\') = 3 then
    Result := 'D:\{#AppName}'
  else
    Result := ExpandConstant('{sd}') + '\{#AppName}';
end;

function RunAfterUpdate: Boolean;
var
  i: Integer;
begin
  Result := False;
  for i := 1 to ParamCount do
    if CompareText(ParamStr(i), '/RUNAFTER') = 0 then
      Result := True;
end;
