; CrossGestures elevated Windows installer
#define ScriptDir ExtractFilePath(__PATHFILENAME__)
#define RepoRoot ScriptDir + "..\.."
#define BuildDir RepoRoot + "\WGestures.App\bin\Release"
#define AppExe BuildDir + "\CrossGestures.exe"

#ifnexist AppExe
  #error "Build the CrossGestures Windows application in Release mode before compiling the installer."
#endif

#define AppVersion GetVersionNumbersString(AppExe)

; Every release contains its WebView2 prerequisite. No downloads occur on the
; target machine. The universal package includes both supported architectures.
#ifndef TargetArchitecture
  #define TargetArchitecture "universal"
#endif
#if (TargetArchitecture != "universal") && (TargetArchitecture != "x64")
  #error "TargetArchitecture must be universal or x64."
#endif
#ifndef WebView2X64Installer
  #define WebView2X64Installer RepoRoot + "\build\tools\webview2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
#endif
#ifnexist WebView2X64Installer
  #error "The signed WebView2 x64 offline installer must be supplied before packaging."
#endif
#if TargetArchitecture == "universal"
  #ifndef WebView2X86Installer
    #define WebView2X86Installer RepoRoot + "\build\tools\webview2\MicrosoftEdgeWebView2RuntimeInstallerX86.exe"
  #endif
  #ifnexist WebView2X86Installer
    #error "A universal package also requires the signed WebView2 x86 offline installer."
  #endif
#endif

[Setup]
AppId={{1B31E2EC-F8C5-447E-81DD-AEB121781308}
AppName=CrossGestures
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
AppPublisher=YingDev contributors
AppPublisherURL=https://github.com/jtl520/WGestures-Linux
AppSupportURL=https://github.com/jtl520/WGestures-Linux/issues
AppUpdatesURL=https://github.com/jtl520/WGestures-Linux/releases/latest
DefaultDirName={autopf}\CrossGestures
DefaultGroupName=CrossGestures
DisableProgramGroupPage=yes
LicenseFile={#RepoRoot}\LICENSE
OutputDir={#RepoRoot}\build\windows
#if TargetArchitecture == "x64"
OutputBaseFilename=CrossGestures-{#AppVersion}-x64-Windows-Setup
#else
OutputBaseFilename=CrossGestures-{#AppVersion}-Windows-Setup
#endif
SetupIconFile={#RepoRoot}\WGestures.App\Resources\icon.ico
UninstallDisplayIcon={app}\CrossGestures.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
#if TargetArchitecture == "x64"
ArchitecturesAllowed=x64compatible
#else
ArchitecturesAllowed=x86compatible
#endif
ArchitecturesInstallIn64BitMode=x64compatible
UsePreviousAppDir=no
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AppMutex=com.jtl520.CrossGestures

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："; Flags: unchecked

[Files]
Source: "{#WebView2X64Installer}"; DestName: "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Flags: dontcopy nocompression
#if TargetArchitecture == "universal"
Source: "{#WebView2X86Installer}"; DestName: "MicrosoftEdgeWebView2RuntimeInstallerX86.exe"; Flags: dontcopy nocompression
#endif
Source: "{#BuildDir}\*"; DestDir: "{app}"; Excludes: "WGestures.exe,WGestures.exe.config,QuickStartGuide\*,*.pdb,*.xml"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{app}\WGestures.exe"
Type: files; Name: "{app}\WGestures.exe.config"
Type: filesandordirs; Name: "{app}\QuickStartGuide"

[UninstallDelete]
Type: files; Name: "{userstartup}\com.jtl520.CrossGestures.lnk"

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""com.jtl520.CrossGestures"" /F"; Flags: runhidden; RunOnceId: "DeleteCrossGesturesAutoStartTask"

[Icons]
Name: "{group}\CrossGestures 设置"; Filename: "{app}\CrossGestures.exe"; Parameters: "--settings"; WorkingDir: "{app}"
Name: "{group}\卸载 CrossGestures"; Filename: "{uninstallexe}"
Name: "{autodesktop}\CrossGestures"; Filename: "{app}\CrossGestures.exe"; Parameters: "--settings"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\CrossGestures.exe"; Parameters: "--settings"; Description: "启动 CrossGestures 并打开设置"; Flags: nowait postinstall skipifsilent runascurrentuser

[Code]
function IsDotNet48Installed(): Boolean;
var
  Release: Cardinal;
begin
  Result :=
    (RegQueryDWordValue(HKLM64,
      'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full',
      'Release', Release) and (Release >= 528040)) or
    (RegQueryDWordValue(HKLM32,
      'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full',
      'Release', Release) and (Release >= 528040));
end;

function InitializeSetup(): Boolean;
var
  ErrorCode: Integer;
begin
  Result := IsDotNet48Installed();
  if Result then
    exit;

  MsgBox('CrossGestures 需要 Microsoft .NET Framework 4.8。安装完成后请重新运行本安装程序。',
    mbInformation, MB_OK);
  ShellExec('open',
    'https://dotnet.microsoft.com/download/dotnet-framework/net48',
    '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
end;


function HasWebView2(): Boolean;
var
  Version: String;
  Key: String;
begin
  Key := 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result :=
    (RegQueryStringValue(HKLM32, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKLM64, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
  RuntimeInstaller: String;
begin
  Result := '';
  if HasWebView2() then
    exit;
  if IsWin64 then
    RuntimeInstaller := 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
  else
    RuntimeInstaller := 'MicrosoftEdgeWebView2RuntimeInstallerX86.exe';
  try
    ExtractTemporaryFile(RuntimeInstaller);
    if not Exec(ExpandConstant('{tmp}\') + RuntimeInstaller,
      '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then
      Result := '无法启动随包提供的 WebView2 运行库。请重新运行安装程序。'
    else begin
      Log('Offline WebView2 installer exit code: ' + IntToStr(ExitCode));
      if ExitCode = 3010 then
        NeedsRestart := True;
      if not HasWebView2() then
        Result := 'WebView2 运行库安装未完成（退出码 ' + IntToStr(ExitCode) + '）。统一设置界面需要此运行库，请完成安装后重试。';
    end;
  except
    Result := '无法安装随包提供的 WebView2 运行库：' + GetExceptionMessage();
  end;
  { A non-empty result stops application installation. Never silently install an
    application whose shared settings UI cannot run. }
  if Result <> '' then
    Log(Result);
end;
