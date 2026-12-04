Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$output = Join-Path $env:TEMP 'CrossGesturesCapabilitiesSmoke.exe'
try {
    & $compiler /nologo /target:exe "/out:$output" `
        (Join-Path $root 'WGestures.Common\OsSpecific\Windows\RuntimeCapabilities.cs') `
        (Join-Path $PSScriptRoot 'WindowsCapabilitiesSmoke.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Capability test compilation failed' }
    & $output
    if ($LASTEXITCODE -ne 0) { throw 'Capability tests failed' }
    $report = Join-Path $env:TEMP 'CrossGesturesCapabilities.json'
    $app = Join-Path $root 'WGestures.App\bin\Release\CrossGestures.exe'
    $process = Start-Process $app -ArgumentList '--diagnose', "--output=`"$report`"" -PassThru -Wait
    if ($process.ExitCode -ne 0) { throw 'Native API capability probe failed' }
    $data = Get-Content $report -Raw -Encoding UTF8 | ConvertFrom-Json
    if (!$data.apiReady -or !$data.capabilities.inputInjection) { throw 'Required Win32 APIs missing' }
    if (!$data.hookRegistrationReady -or !$data.inputHooks.mouseHookInstalled -or
        !$data.inputHooks.keyboardHookInstalled -or $data.probeScope -ne 'diagnostic-process' -or
        $data.inputDelivery -ne 'not-probed') {
        throw 'Diagnostics must verify temporary hook registration without claiming physical input delivery.'
    }
} finally {
    Remove-Item $output -Force -ErrorAction SilentlyContinue
}
