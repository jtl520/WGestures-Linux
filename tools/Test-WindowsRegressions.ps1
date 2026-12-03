param([string]$AppPath = "$PSScriptRoot\..\WGestures.App\bin\Release\CrossGestures.exe")
# Requires an interactive Windows test session for the hook lifecycle case.
# The test does not synthesize input or read/write the user's configuration.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$AppPath = [IO.Path]::GetFullPath($AppPath)
$appDirectory = Split-Path -Parent $AppPath
$compiler = @(
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
    (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $compiler) { throw 'The .NET Framework C# compiler was not found.' }
# Place the smoke executable next to the built assemblies so the CLR resolves
# the application's exact dependency versions without touching user profiles.
$output = Join-Path $appDirectory 'WindowsRegressionSmoke.exe'
try {
    & $compiler /nologo /target:exe "/out:$output" `
        /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.Core.dll `
        "/r:$(Join-Path $appDirectory 'WGestures.Core.dll')" `
        "/r:$(Join-Path $appDirectory 'WGestures.Common.dll')" `
        "/r:$(Join-Path $appDirectory 'WindowsInput.dll')" `
        (Join-Path $PSScriptRoot 'WindowsRegressionSmoke.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Windows regression tests failed to compile.' }
    & $output $AppPath
    if ($LASTEXITCODE -ne 0) { throw 'Windows regression tests failed.' }
} finally {
    Remove-Item -LiteralPath $output -Force -ErrorAction SilentlyContinue
}
