param(
    [Parameter(Mandatory=$true)][string]$AppDirectory,
    [Parameter(Mandatory=$true)][string]$ToolsDirectory,
    [Parameter(Mandatory=$true)][string]$ReportDirectory,
    [Parameter(Mandatory=$true)][string]$ManifestPath,
    [Parameter(Mandatory=$true)][string]$InstallerPath,
    [ValidateSet('Automated','ConsoleKeyboard','Manual')][string]$Mode = 'Automated',
    [string]$InstalledExecutable
)
# One bounded validation run against files from the newly built installer.
# This script never installs a package, reuses hardware evidence or changes user settings.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$AppDirectory = [IO.Path]::GetFullPath($AppDirectory).TrimEnd('\')
$ToolsDirectory = [IO.Path]::GetFullPath($ToolsDirectory)
$ReportDirectory = [IO.Path]::GetFullPath($ReportDirectory)
$runId = [DateTime]::Now.ToString('yyyyMMdd-HHmmss') + '-' + $Mode + '-' + [Guid]::NewGuid().ToString('N').Substring(0,8)
$reports = Join-Path $ReportDirectory $runId
$work = Join-Path $env:TEMP ('CrossGestures-CtrlHealth-' + $runId)
New-Item -ItemType Directory -Force -Path $reports,$work | Out-Null
$progressPath = Join-Path $ReportDirectory ('current-' + $Mode + '.json')
$summary = [ordered]@{
    passed=$false; runId=$runId; mode=$Mode; started=[DateTime]::UtcNow.ToString('o');
    appDirectory=$AppDirectory; workDirectory=$work; reports=$reports; phase='preparing';
    artifactSource='fresh-installer-installation'; installerSha256=$null; manifestSha256=$null;
    keyboardInputSource=$(if ($Mode -eq 'ConsoleKeyboard') {'VMware virtual-console keyboard; not human physical keyboard'} elseif ($Mode -eq 'Manual') {'human physical keyboard'} else {'automated native injected pass-through and non-injected-event fixtures'});
    reusedHardwareEvidence=$false; profilePreserved=$false; restoredInstalledApp=$false;
    details=[ordered]@{}; error=$null
}
$owned = $null
$restartInstalled = $false
$oldData = $env:CROSSGESTURES_USER_DATA_DIRECTORY
$oldAutostart = $env:CROSSGESTURES_SKIP_AUTOSTART
$profile = Join-Path $env:LOCALAPPDATA 'YingDev.com\WGestures'
$before = @{}
$profileCaptured = $false
function Save-Progress {
    $summary | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath $progressPath -Encoding UTF8
}
function Profile-Hashes {
    $hashes = @{}
    if (Test-Path -LiteralPath $profile) {
        foreach ($file in @(Get-ChildItem -LiteralPath $profile -Recurse -File | Where-Object { $_.Extension -in @('.json','.plist','.wg2') })) {
            $hashes[$file.FullName.Substring($profile.Length)] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        }
    }
    return $hashes
}
function Quoted([string]$value) { return '"' + $value + '"' }
function Run-Case([string]$name, [string]$executable, [string[]]$arguments, [string]$reportName, [int]$timeout = 180000) {
    $caseDirectory = Join-Path $reports $name
    New-Item -ItemType Directory -Path $caseDirectory -Force | Out-Null
    $summary.phase = $name
    Save-Progress
    $start = @{FilePath=$executable;WorkingDirectory=$work;PassThru=$true;
        RedirectStandardOutput=(Join-Path $caseDirectory 'stdout.log');
        RedirectStandardError=(Join-Path $caseDirectory 'stderr.log')}
    if ($arguments.Count -gt 0) { $start.ArgumentList=($arguments | ForEach-Object { Quoted $_ }) -join ' ' }
    $script:owned = Start-Process @start
    $null = $script:owned.Handle
    if ($name -eq 'ctrl-keyboard') {
        $summary.phase = 'waiting-for-keyboard-prompt'
        $summary['keyboardPrompt'] = 'Fresh prompt: tap LEFT Ctrl twice, then RIGHT Ctrl twice. One second between taps. Driver must first verify the prompt is visible.'
        Save-Progress
    }
    if (-not $script:owned.WaitForExit($timeout)) { throw ($name + ' timed out.') }
    $script:owned.WaitForExit(); $script:owned.Refresh()
    $detail = [ordered]@{exitCode=$script:owned.ExitCode;passed=$script:owned.ExitCode -eq 0;report=$null}
    if ($reportName) {
        $path = Join-Path $caseDirectory $reportName
        if (-not (Test-Path -LiteralPath $path)) { $detail.passed=$false; $detail['error']='Missing case report.' }
        else {
            $detail.report = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($name -eq 'diagnose') {
                $detail.passed = $detail.passed -and $detail.report.apiReady -and $detail.report.hookRegistrationReady -and $detail.report.probeScope -eq 'diagnostic-process' -and $detail.report.inputDelivery -eq 'not-probed'
            } elseif ($detail.report.PSObject.Properties['passed']) {
                $detail.passed = $detail.passed -and $detail.report.passed
            } elseif ($detail.report.PSObject.Properties['ok']) {
                $detail.passed = $detail.passed -and $detail.report.ok
            } else { $detail.passed=$false; $detail['error']='Case report lacks success field.' }
            if ($name -eq 'ctrl-keyboard') {
                $detail.passed = $detail.passed -and $detail.report.mode -eq 'manual-hardware' -and $detail.report.nativeHardwareCtrl -and @($detail.report.states).Count -eq 4
                $detail['interpretation'] = 'Raw harness labels non-injected guest events as physical; input source is declared separately in this run summary.'
                $detail['keyboardInputSource'] = $summary.keyboardInputSource
            }
        }
    }
    $summary.details[$name] = $detail
    $script:owned = $null
    Save-Progress
}
try {
    Save-Progress
    $summary.installerSha256 = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $summary.manifestSha256 = (Get-FileHash -LiteralPath $ManifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (@($manifest.PSObject.Properties).Count -eq 0) { throw 'Empty package manifest.' }
    foreach ($entry in $manifest.PSObject.Properties) {
        $source = [IO.Path]::GetFullPath((Join-Path $AppDirectory $entry.Name))
        if (-not $source.StartsWith($AppDirectory + '\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid package manifest path.' }
        if ((Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw ('Installed artifact checksum mismatch: ' + $entry.Name) }
        $destination = Join-Path $work $entry.Name
        New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
        Copy-Item -LiteralPath $source -Destination $destination
        if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) { throw ('Copied artifact checksum mismatch: ' + $entry.Name) }
    }
    Copy-Item -LiteralPath $ManifestPath -Destination (Join-Path $reports 'tested-production-manifest.json')
    foreach ($name in @('WindowsCtrlPanelSmoke.exe','WindowsSharedSettingsSmoke.exe','WindowsPanelBehaviorSmoke.exe','WindowsRegressionSmoke.exe','WindowsCapabilitiesSmoke.exe','WindowsHookHealthSmoke.exe')) {
        Copy-Item -LiteralPath (Join-Path $ToolsDirectory $name) -Destination (Join-Path $work $name)
    }
    $testHashes = [ordered]@{}
    foreach ($file in @(Get-ChildItem -LiteralPath $ToolsDirectory -Filter '*Smoke.exe')) { $testHashes[$file.Name]=(Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant() }
    $testHashes | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $reports 'test-binary-manifest.json') -Encoding UTF8
    Remove-Item -LiteralPath (Join-Path $work 'hardware-evidence-receipt.json') -ErrorAction SilentlyContinue
    $app = Join-Path $work 'CrossGestures.exe'
    if (-not (Test-Path -LiteralPath $app)) { throw 'CrossGestures.exe missing from distributed artifact.' }
    if ($InstalledExecutable) { $InstalledExecutable = [IO.Path]::GetFullPath($InstalledExecutable) }
    foreach ($process in @(Get-Process -Name CrossGestures,WGestures -ErrorAction SilentlyContinue)) {
        if (-not $InstalledExecutable -or -not $process.Path -or -not [string]::Equals($process.Path,$InstalledExecutable,[StringComparison]::OrdinalIgnoreCase)) { throw 'A different CrossGestures instance is running; no unrelated process was stopped.' }
    }
    $before = Profile-Hashes
    $profileCaptured = $true
    foreach ($process in @(Get-Process -Name CrossGestures,WGestures -ErrorAction SilentlyContinue)) {
        $restartInstalled = $true
        Stop-Process -Id $process.Id -Force
        if (-not $process.WaitForExit(10000)) { throw 'Installed application did not exit for the isolated test.' }
    }
    $env:CROSSGESTURES_USER_DATA_DIRECTORY = Join-Path $work 'profile'
    $env:CROSSGESTURES_SKIP_AUTOSTART = '1'
    if ($Mode -eq 'Automated') {
        $dir=Join-Path $reports 'diagnose'; New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Run-Case 'diagnose' $app @('--diagnose', ('--output=' + (Join-Path $dir 'result.json'))) 'result.json' 30000
        Run-Case 'capabilities' (Join-Path $work 'WindowsCapabilitiesSmoke.exe') @() ''
        Run-Case 'hook-faults' (Join-Path $work 'WindowsHookHealthSmoke.exe') @() ''
        Run-Case 'ctrl' (Join-Path $work 'WindowsCtrlPanelSmoke.exe') @($app,(Join-Path $reports 'ctrl')) 'result.json'
        Run-Case 'settings-ui' (Join-Path $work 'WindowsSharedSettingsSmoke.exe') @((Join-Path $reports 'settings-ui')) 'result.json'
        Run-Case 'regressions' (Join-Path $work 'WindowsRegressionSmoke.exe') @($app) ''
        Run-Case 'panel' (Join-Path $work 'WindowsPanelBehaviorSmoke.exe') @($app,(Join-Path $reports 'panel')) 'result.json'
    } else {
        Run-Case 'ctrl-keyboard' (Join-Path $work 'WindowsCtrlPanelSmoke.exe') @($app,(Join-Path $reports 'ctrl-keyboard'),'--manual') 'result.json' 90000
    }
    $summary.passed = @($summary.details.Values | Where-Object { -not $_.passed }).Count -eq 0
    $summary.phase='completed'
} catch {
    $summary.error=$_.ToString()
    $summary.phase='failed'
    $summary.passed=$false
} finally {
    if ($null -ne $owned -and -not $owned.HasExited) { Stop-Process -Id $owned.Id -Force -ErrorAction SilentlyContinue }
    $env:CROSSGESTURES_USER_DATA_DIRECTORY = $oldData
    $env:CROSSGESTURES_SKIP_AUTOSTART = $oldAutostart
    if ($profileCaptured) {
        $after=Profile-Hashes
        $summary.profilePreserved=$before.Count -eq $after.Count
        foreach ($key in $before.Keys) { if (-not $after.ContainsKey($key) -or $after[$key] -ne $before[$key]) { $summary.profilePreserved=$false } }
        if (-not $summary.profilePreserved) { $summary.passed=$false; $summary['profileError']='Original installed user configuration changed during test.' }
    } else { $summary.profilePreserved=$true }
    if ($restartInstalled) {
        try {
            $restored=Start-Process -FilePath $InstalledExecutable -WorkingDirectory (Split-Path -Parent $InstalledExecutable) -PassThru
            Start-Sleep -Seconds 2
            $restored.Refresh()
            $summary.restoredInstalledApp=-not $restored.HasExited
            if ($restored.HasExited) { $summary.passed=$false; $summary['restoreError']='Installed application exited during restart.' }
        } catch { $summary.passed=$false; $summary['restoreError']=$_.ToString() }
    }
    $summary['ended']=[DateTime]::UtcNow.ToString('o')
    $summary | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath (Join-Path $reports 'result.json') -Encoding UTF8
    Save-Progress
    Write-Host ('Native validation complete: ' + $reports)
}
if (-not $summary.passed) { exit 1 }
