param(
    [string]$AppPath = "$PSScriptRoot\..\WGestures.App\bin\Release\CrossGestures.exe",
    [string]$CompilerPath,
    [string]$OutputDirectory = "$PSScriptRoot\..\build\windows-panel-behavior"
)

# Run in an interactive Windows session. The smoke uses temporary configuration
# and test windows. Transfer cases synthesize native mouse/keyboard input; keep
# the isolated test desktop idle while they run.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$AppPath = [IO.Path]::GetFullPath($AppPath)
$appDirectory = Split-Path -Parent $AppPath
if (-not $CompilerPath) {
    $CompilerPath = @(
        (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
        (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $CompilerPath) { throw 'The .NET Framework C# compiler was not found.' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$output = Join-Path $OutputDirectory 'WindowsPanelBehaviorSmoke.exe'
foreach ($assembly in @('WGestures.Core.dll', 'WGestures.Common.dll', 'WindowsInput.dll', 'Newtonsoft.Json.dll')) {
    Copy-Item -LiteralPath (Join-Path $appDirectory $assembly) -Destination $OutputDirectory -Force
}
& $CompilerPath /nologo /codepage:65001 /target:exe "/out:$output" `
    /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.Core.dll `
    "/r:$(Join-Path $appDirectory 'WGestures.Core.dll')" `
    "/r:$(Join-Path $appDirectory 'WGestures.Common.dll')" `
    "/r:$(Join-Path $appDirectory 'Newtonsoft.Json.dll')" `
    (Join-Path $PSScriptRoot 'WindowsPanelBehaviorSmoke.cs')
if ($LASTEXITCODE -ne 0) { throw 'Windows panel behavior tests failed to compile.' }
& $output $AppPath (Join-Path $OutputDirectory 'report')
if ($LASTEXITCODE -ne 0) { throw 'Windows panel behavior tests failed.' }
