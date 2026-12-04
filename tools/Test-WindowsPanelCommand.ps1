param(
    [ValidateSet('Debug', 'Release')]
    [string]$Configuration = 'Release',
    [string]$ApplicationPath,
    [string]$ReportDirectory
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $ApplicationPath) { $ApplicationPath = Join-Path $repoRoot "WGestures.App\bin\$Configuration\WGestures.exe" }
$ApplicationPath = (Resolve-Path -LiteralPath $ApplicationPath).Path
$applicationDirectory = Split-Path -Parent $ApplicationPath
if (-not $ReportDirectory) { $ReportDirectory = Join-Path $repoRoot ('build\windows-panel-command\' + [Guid]::NewGuid().ToString('N')) }
$ReportDirectory = [IO.Path]::GetFullPath($ReportDirectory)
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$installation = & $vswhere -latest -products * -requires Microsoft.Component.MSBuild -property installationPath
if (-not $installation) { throw 'Visual Studio MSBuild installation was not found.' }
$compiler = Join-Path $installation 'MSBuild\Current\Bin\Roslyn\csc.exe'
$directory = Join-Path $ReportDirectory 'runner'
New-Item -ItemType Directory -Path $directory -Force | Out-Null
$executable = Join-Path $directory 'WindowsPanelCommandSmoke.exe'
$newtonsoft = Join-Path $applicationDirectory 'Newtonsoft.Json.dll'
& $compiler /nologo /target:exe "/out:$executable" /reference:System.dll /reference:System.Core.dll `
    /reference:System.Drawing.dll /reference:System.Windows.Forms.dll "/reference:$newtonsoft" `
    (Join-Path $repoRoot 'tools\WindowsPanelCommandSmoke.cs')
if ($LASTEXITCODE -ne 0) { throw 'Windows command test compilation failed.' }
Copy-Item -LiteralPath $newtonsoft -Destination $directory -Force
& $executable $ApplicationPath (Join-Path $ReportDirectory 'result')
if ($LASTEXITCODE -ne 0) { throw 'Windows command tests failed.' }
