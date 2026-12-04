# Run in an elevated Visual Studio Developer PowerShell after restoring the solution's NuGet packages.
param(
    [string]$MSBuildPath = 'msbuild.exe',
    [string[]]$MSBuildArguments = @(),
    [string]$PackagesDirectory = "$PSScriptRoot\..\packages",
    [string]$OutputDirectory = "$PSScriptRoot\..\build\windows-autostart"
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$id = [guid]::NewGuid().ToString('N')
$scratch = Join-Path $env:TEMP "CrossGestures-autostart-$id"
$output = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $scratch | Out-Null
try {
    foreach ($directory in @('WGestures.App', 'WGestures.Common', 'WGestures.Core', 'WGestures.View',
                             'WindowsInput', 'NativeMultiFileArchiveLib', 'gnome-extension\defaults', 'settings-ui')) {
        & robocopy (Join-Path $repo $directory) (Join-Path $scratch $directory) /E /XD bin obj /R:0 /W:0 /NFL /NDL /NJH /NJS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Failed to stage $directory." }
    }
    foreach ($dep in ([xml](Get-Content "$scratch\WGestures.App\packages.config" -Raw)).packages.package) {
        $dir = "$($dep.id).$($dep.version)"
        & robocopy (Join-Path $PackagesDirectory $dir) "$scratch\packages\$dir" /E /R:0 /W:0 /NFL /NDL /NJH /NJS | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "Restore NuGet package $dir before running this test." }
    }
    $constants = Join-Path $scratch 'WGestures.App\Constants.cs'
    $previous = [IO.File]::ReadAllText($constants)
    $isolated = $previous.Replace('AutoStartIdentifier = Identifier;', ('AutoStartIdentifier = "CrossGestures.AutostartTest.' + $id + '";'))
    if ($previous -eq $isolated) { throw 'Unable to isolate the scheduled task identifier.' }
    [IO.File]::WriteAllText($constants, $isolated, [Text.Encoding]::UTF8)

    & $MSBuildPath "$scratch\WGestures.App\WGestures.App.csproj" /t:Build /m:1 /nr:false /v:minimal /p:Configuration=Release /p:Platform=AnyCPU "/p:SolutionDir=$scratch/" @MSBuildArguments
    if ($LASTEXITCODE -ne 0) { throw 'Test application build failed.' }
    $bin = "$scratch\WGestures.App\bin\Release"
    $exe = "$bin\WindowsAutostartSmoke.exe"
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /target:exe "/out:$exe" /r:System.Windows.Forms.dll "/r:$bin\Newtonsoft.Json.dll" "/r:$bin\WGestures.Common.dll" "$PSScriptRoot\WindowsAutostartSmoke.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Test compilation failed.' }
    # Run the lock test on the local filesystem even when the report lives on a share.
    & $exe "$scratch\results"
    $exit = $LASTEXITCODE
    New-Item -ItemType Directory -Path $output -Force | Out-Null
    Copy-Item "$scratch\results\autostart-result.json" $output -Force
    if ($exit -ne 0) { throw "Autostart assertions failed. See $output\autostart-result.json" }
    Write-Host "Autostart assertions passed. See $output\autostart-result.json"
} finally {
    Remove-Item -LiteralPath $scratch -Recurse -Force
}
