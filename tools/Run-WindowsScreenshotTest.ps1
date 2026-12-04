# Package runner: temporary profile, portable Snipaste, no production install.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$share = $PSScriptRoot
$deadline = [DateTime]::UtcNow.AddMinutes(20)
$token = 'initial'
function Run-ScreenshotSuite([string]$payloadName) {
    if ($payloadName -notmatch '^payload-[0-9]+$') { throw 'Invalid test revision' }
    $payload = Join-Path $share $payloadName
    $runId = [DateTime]::Now.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    $work = Join-Path $env:TEMP ('CrossGestures-Screenshot-' + $runId)
    $reports = Join-Path (Join-Path $share 'results') $runId
    New-Item -ItemType Directory -Path $work,$reports -Force | Out-Null
    $summary = [ordered]@{passed=$false;runId=$runId;workDirectory=$work;started=[DateTime]::UtcNow.ToString('o');error=$null}
    $snip = $null; $test = $null
    try {
        if (@(Get-Process -Name Snipaste,CrossGestures,WGestures -ErrorAction SilentlyContinue).Count) {
            throw 'An existing Snipaste or CrossGestures is running. No process was stopped; close it before rerunning the isolated test.'
        }
        $manifest = Get-Content (Join-Path $payload 'binary-manifest.json') -Raw | ConvertFrom-Json
        foreach ($entry in $manifest.PSObject.Properties) {
            $source = Join-Path $payload $entry.Name
            if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw ('Checksum mismatch: ' + $entry.Name) }
            $destination = Join-Path $work $entry.Name
            New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination
        }
        $env:CROSSGESTURES_USER_DATA_DIRECTORY = Join-Path $work 'profile'
        $env:CROSSGESTURES_SKIP_AUTOSTART = '1'
        $ini = Join-Path $work 'snipaste-test.ini'
        [IO.File]::WriteAllText($ini,"[General]`nfirst_run=false`nlanguage=en`n`n[Hotkey]`nsnip=F1`npaste=`n",(New-Object Text.UTF8Encoding($false)))
        $snipPath = Join-Path $work 'snipaste\Snipaste.exe'
        $snip = Start-Process -FilePath $snipPath -WorkingDirectory (Split-Path $snipPath) -ArgumentList ('--config="'+$ini+'"') -PassThru
        Start-Sleep -Seconds 2
        if ($snip.HasExited) { throw 'The isolated Snipaste did not stay running.' }
        Write-Host 'Testing screenshot keys, image contents, Escape, and menus. Please leave Windows input idle.'
        $arguments = '"' + (Join-Path $work 'WGestures.exe') + '" "' + (Join-Path $work 'report') + '" "' + $snipPath + '" ' + $snip.Id
        $test = Start-Process -FilePath (Join-Path $work 'WindowsPanelScreenshotSmoke.exe') -WorkingDirectory $work -ArgumentList $arguments -PassThru -RedirectStandardOutput (Join-Path $work 'test.stdout.log') -RedirectStandardError (Join-Path $work 'test.stderr.log')
        $null = $test.Handle
        if (-not $test.WaitForExit(120000)) { throw 'Screenshot test exceeded two minutes.' }
        $test.WaitForExit(); $test.Refresh()
        $summary['exitCode'] = $test.ExitCode
        $detailPath = Join-Path $work 'report\result.json'
        if (Test-Path $detailPath) { $summary['details'] = Get-Content $detailPath -Raw | ConvertFrom-Json }
        $summary.passed = $test.ExitCode -eq 0
    } catch { $summary.error = $_.ToString(); Write-Host $summary.error -ForegroundColor Red }
    finally {
        foreach ($owned in @($test,$snip)) { if ($null -ne $owned -and -not $owned.HasExited) { Stop-Process -Id $owned.Id -Force -ErrorAction SilentlyContinue } }
        foreach ($file in @(Get-ChildItem -LiteralPath $work -Filter '*.log')) { Copy-Item -LiteralPath $file.FullName -Destination $reports -Force }
        $detail = Join-Path $work 'report'
        if (Test-Path $detail) { Copy-Item -LiteralPath $detail -Destination $reports -Recurse -Force }
        $summary['ended'] = [DateTime]::UtcNow.ToString('o')
        $json = $summary | ConvertTo-Json -Depth 20
        $json | Set-Content (Join-Path $reports 'result.json') -Encoding UTF8
        $json | Set-Content (Join-Path $share 'last-result.json') -Encoding UTF8
        Write-Host ('Completed. Reports: ' + $reports)
    }
}
try {
    Run-ScreenshotSuite 'payload-1'
    # A short-lived rerun switch for this one suite, not a general command relay.
    # It allows reading the first result and updating the test without another launch.
    Write-Host 'Waiting for a test rerun request. You can close this window at any time.'
    while ([DateTime]::UtcNow -lt $deadline -and -not (Test-Path (Join-Path $share 'stop.request'))) {
        $file = Join-Path $share 'rerun.token'
        if (Test-Path $file) {
            $next = [IO.File]::ReadAllText($file).Trim()
            if ($next -ne $token) { $token = $next; Run-ScreenshotSuite $next }
        }
        Start-Sleep -Milliseconds 500
    }
} finally { Write-Host 'Screenshot test runner stopped.' }
