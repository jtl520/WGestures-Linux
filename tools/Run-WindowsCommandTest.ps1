# Isolated terminal commands, panel editor, model and native regressions.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$share = $PSScriptRoot
$deadline = [DateTime]::UtcNow.AddMinutes(20)
$token = 'payload-1'
function Run-CommandSuite([string]$payloadName) {
    if ($payloadName -notmatch '^payload-[0-9]+$') { throw 'Invalid test revision' }
    $payload = Join-Path $share $payloadName
    $runId = [DateTime]::Now.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
    $work = Join-Path $env:TEMP ('CrossGestures-PanelCommand-' + $runId)
    $reports = Join-Path (Join-Path $share 'results') $runId
    New-Item -ItemType Directory -Path $work,$reports -Force | Out-Null
    $summary = [ordered]@{passed=$false;runId=$runId;payload=$payloadName;workDirectory=$work;started=[DateTime]::UtcNow.ToString('o');error=$null;details=[ordered]@{}}
    $snip = $null; $test = $null
    $summary | ConvertTo-Json -Depth 20 | Set-Content (Join-Path $share 'running.json') -Encoding UTF8
    try {
        if (@(Get-Process -Name Snipaste,CrossGestures,WGestures -ErrorAction SilentlyContinue).Count) {
            throw 'Snipaste or CrossGestures is already running. Close it and restart this test. No existing process was stopped.'
        }
        $manifest = Get-Content (Join-Path $payload 'binary-manifest.json') -Raw | ConvertFrom-Json
        foreach ($entry in $manifest.PSObject.Properties) {
            $source = Join-Path $payload $entry.Name
            if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw ('Source checksum mismatch: ' + $entry.Name) }
            $destination = Join-Path $work $entry.Name
            New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination
            if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw ('Copied checksum mismatch: ' + $entry.Name) }
        }
        $env:CROSSGESTURES_USER_DATA_DIRECTORY = Join-Path $work 'profile'
        $env:CROSSGESTURES_SKIP_AUTOSTART = '1'
        foreach ($suite in @('command','model','settings','menu','navigation','screenshot','ctrl')) {
            $detailDirectory = Join-Path $work $suite
            $arguments = '"' + (Join-Path $work 'WGestures.exe') + '" "' + $detailDirectory + '"'
            $executable = 'WindowsPanelBehaviorSmoke.exe'
            if ($suite -eq 'command') {
                $executable = 'WindowsPanelCommandSmoke.exe'
            } elseif ($suite -eq 'model') {
                $executable = 'WindowsPanelModelSmoke.exe'
                $arguments = '"' + $detailDirectory + '"'
            } elseif ($suite -eq 'ctrl') {
                $executable = 'WindowsCtrlPanelSmoke.exe'
            } elseif ($suite -eq 'settings') {
                $executable = 'WindowsSharedSettingsSmoke.exe'
                $arguments = '"' + $detailDirectory + '" --adapter-only'
            } elseif ($suite -eq 'menu') { $executable = 'WindowsPanelMenuSmoke.exe' }
            if ($suite -eq 'screenshot') {
                $ini = Join-Path $work 'snipaste-test.ini'
                [IO.File]::WriteAllText($ini,"[General]`nfirst_run=false`nlanguage=en`n`n[Hotkey]`nsnip=F1`npaste=`n",(New-Object Text.UTF8Encoding($false)))
                $snipPath = Join-Path $work 'snipaste\Snipaste.exe'
                $snip = Start-Process -FilePath $snipPath -WorkingDirectory (Split-Path $snipPath) -ArgumentList ('--config="'+$ini+'"') -PassThru
                Start-Sleep -Seconds 2
                if ($snip.HasExited) { throw 'The isolated Snipaste did not stay running.' }
                $executable = 'WindowsPanelScreenshotSmoke.exe'
                $arguments += ' "' + $snipPath + '" ' + $snip.Id
            }
            Write-Host ('Running ' + $suite + '. Please leave Windows keyboard and mouse idle.')
            $test = Start-Process -FilePath (Join-Path $work $executable) -WorkingDirectory $work -ArgumentList $arguments -PassThru -RedirectStandardOutput (Join-Path $work ($suite+'.stdout.log')) -RedirectStandardError (Join-Path $work ($suite+'.stderr.log'))
            $null = $test.Handle
            if (-not $test.WaitForExit(180000)) { throw ($suite + ' exceeded three minutes.') }
            $test.WaitForExit(); $test.Refresh()
            $detail = [ordered]@{exitCode=$test.ExitCode;passed=$false}
            $detailPath = Join-Path $detailDirectory 'result.json'
            if (Test-Path $detailPath) {
                $detail['report'] = Get-Content $detailPath -Raw | ConvertFrom-Json
                $detail.passed = $test.ExitCode -eq 0 -and $detail.report.passed
            }
            if ($suite -eq 'model') {
                # This model-only executable reports assertions through its
                # exit status and stdout; its temporary directory self-cleans.
                $detail.passed = $test.ExitCode -eq 0
                $detail['report'] = [ordered]@{passed=$detail.passed;scope='model, normalization and concurrent persistence';log='model.stdout.log'}
            }
            $summary.details[$suite] = $detail
            if (Test-Path $detailDirectory) { Copy-Item -LiteralPath $detailDirectory -Destination $reports -Recurse -Force }
            $summary | ConvertTo-Json -Depth 30 | Set-Content (Join-Path $share 'progress.json') -Encoding UTF8
            if ($null -ne $snip -and -not $snip.HasExited) { Stop-Process -Id $snip.Id -Force -ErrorAction SilentlyContinue }
            $snip = $null; $test = $null
        }
        $summary.passed = $summary.details.command.passed -and $summary.details.model.passed -and $summary.details.ctrl.passed -and $summary.details.settings.passed -and $summary.details.menu.passed -and $summary.details.navigation.passed -and $summary.details.screenshot.passed
    } catch { $summary.error = $_.ToString(); Write-Host $summary.error -ForegroundColor Red }
    finally {
        foreach ($owned in @($test,$snip)) { if ($null -ne $owned -and -not $owned.HasExited) { Stop-Process -Id $owned.Id -Force -ErrorAction SilentlyContinue } }
        foreach ($file in @(Get-ChildItem -LiteralPath $work -Filter '*.log')) { Copy-Item -LiteralPath $file.FullName -Destination $reports -Force }
        foreach ($suite in @('command','model','settings','menu','navigation','screenshot','ctrl')) {
            $detail = Join-Path $work $suite
            if (Test-Path $detail) { Copy-Item -LiteralPath $detail -Destination $reports -Recurse -Force }
        }
        $summary['ended'] = [DateTime]::UtcNow.ToString('o')
        $json = $summary | ConvertTo-Json -Depth 30
        $json | Set-Content (Join-Path $reports 'result.json') -Encoding UTF8
        $json | Set-Content (Join-Path $share 'last-result.json') -Encoding UTF8
        Write-Host ('Completed. Reports: ' + $reports)
    }
}
try {
    Run-CommandSuite $token
    Write-Host 'Waiting for a bounded test rerun. Leave this window open; you may close it to stop.'
    while ([DateTime]::UtcNow -lt $deadline -and -not (Test-Path (Join-Path $share 'stop.request'))) {
        $file = Join-Path $share 'rerun.token'
        if (Test-Path $file) {
            $next = [IO.File]::ReadAllText($file).Trim()
            if ($next -ne $token) { $token = $next; Run-CommandSuite $next }
        }
        Start-Sleep -Milliseconds 500
    }
} finally {
    [DateTime]::UtcNow.ToString('o') | Set-Content (Join-Path $share 'runner-finished.txt') -Encoding UTF8
    Write-Host 'Panel command test runner stopped.'
}
