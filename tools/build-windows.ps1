param(
    [ValidateSet('Debug', 'Release')]
    [string]$Configuration = 'Release',
    [string]$NuGetPath = 'nuget.exe',
    [string]$MSBuildPath,
    [string]$InnoCompilerPath,
    [ValidateSet('universal', 'x64')]
    [string]$TargetArchitecture = 'universal',
    [string]$WebView2X64Installer,
    [string]$WebView2X86Installer
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    $nuget = Get-Command $NuGetPath -ErrorAction SilentlyContinue
    if (-not $nuget) {
        throw 'nuget.exe was not found. Download it from https://www.nuget.org/downloads and add it to PATH.'
    }

    if (-not $MSBuildPath) {
        $vswhere = Join-Path ${env:ProgramFiles(x86)} `
            'Microsoft Visual Studio\Installer\vswhere.exe'
        if (Test-Path -LiteralPath $vswhere) {
            $installation = & $vswhere -latest -products * `
                -requires Microsoft.Component.MSBuild -property installationPath
            if ($installation) {
                $MSBuildPath = Join-Path $installation 'MSBuild\Current\Bin\MSBuild.exe'
            }
        }
    }
    if (-not $MSBuildPath) {
        $command = Get-Command msbuild.exe -ErrorAction SilentlyContinue
        if ($command) {
            $MSBuildPath = $command.Source
        }
    }
    if (-not $MSBuildPath -or -not (Test-Path -LiteralPath $MSBuildPath)) {
        throw 'MSBuild was not found. Install Visual Studio Build Tools with .NET desktop build tools.'
    }

    $nugetConfig = Join-Path $repoRoot 'NuGet.Config'
    & $nuget.Source restore WGestures.sln -PackagesDirectory packages `
        -ConfigFile $nugetConfig -NonInteractive
    if ($LASTEXITCODE -ne 0) { throw 'NuGet restore failed.' }

    $frameworkPath = Join-Path ${env:ProgramFiles(x86)} `
        'Reference Assemblies\Microsoft\Framework\.NETFramework\v4.8'
    if (-not (Test-Path -LiteralPath $frameworkPath)) {
        & $nuget.Source install Microsoft.NETFramework.ReferenceAssemblies.net48 `
            -Version 1.0.3 -OutputDirectory packages `
            -ConfigFile $nugetConfig -NonInteractive
        if ($LASTEXITCODE -ne 0) { throw 'Unable to restore .NET Framework 4.8 reference assemblies.' }
        $frameworkPath = Join-Path $repoRoot `
            'packages\Microsoft.NETFramework.ReferenceAssemblies.net48.1.0.3\build\.NETFramework\v4.8'
    }

    $staleQuickStartGuide = Join-Path $repoRoot `
        "WGestures.App\bin\$Configuration\QuickStartGuide"
    if (Test-Path -LiteralPath $staleQuickStartGuide) {
        Remove-Item -LiteralPath $staleQuickStartGuide -Recurse -Force
    }

    & $MSBuildPath WGestures.sln /t:Rebuild /m /v:minimal `
        "/p:Configuration=$Configuration" '/p:Platform=Any CPU' `
        "/p:FrameworkPathOverride=$frameworkPath"
    if ($LASTEXITCODE -ne 0) { throw 'Windows application build failed.' }

    & (Join-Path $PSScriptRoot 'Test-WindowsPanelModel.ps1')
    & (Join-Path $PSScriptRoot 'Test-WindowsWindowActions.ps1') -Configuration $Configuration
    & (Join-Path $PSScriptRoot 'Test-WindowsPanelDialogs.ps1')
    & (Join-Path $PSScriptRoot 'Test-WindowsPanelUi.ps1')
    & (Join-Path $PSScriptRoot 'Test-WindowsCompactPanel.ps1') `
        -NewtonsoftPath (Join-Path $repoRoot "WGestures.App\bin\$Configuration\Newtonsoft.Json.dll")

    if ($Configuration -ne 'Release') {
        & (Join-Path $PSScriptRoot 'Test-WindowsBuild.ps1') -SourceOnly
        Write-Host 'Debug application built; installer generation is only performed for Release.'
        return
    }

    & (Join-Path $PSScriptRoot 'Test-WindowsBuild.ps1')

    if (-not $InnoCompilerPath) {
        & $nuget.Source install Tools.InnoSetup -Version 6.4.3 `
            -OutputDirectory build\tools -ConfigFile $nugetConfig -NonInteractive
        if ($LASTEXITCODE -ne 0) { throw 'Unable to restore Inno Setup compiler.' }
        $InnoCompilerPath = Join-Path $repoRoot `
            'build\tools\Tools.InnoSetup.6.4.3\tools\ISCC.exe'
    }
    if (-not (Test-Path -LiteralPath $InnoCompilerPath)) {
        throw "Inno Setup compiler was not found: $InnoCompilerPath"
    }

    # Fetch prerequisites at build time; the generated Setup works offline.
    $runtimeDirectory = Join-Path $repoRoot 'build\tools\webview2'
    New-Item -ItemType Directory -Force -Path $runtimeDirectory | Out-Null
    function Resolve-WebView2Installer([string]$ProvidedPath, [string]$Architecture, [string]$DownloadUri) {
        $path = $ProvidedPath
        if (-not $path) {
            $path = Join-Path $runtimeDirectory ("MicrosoftEdgeWebView2RuntimeInstaller$Architecture.exe")
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                $temporary = $path + '.download'
                try {
                    Invoke-WebRequest -UseBasicParsing -Uri $DownloadUri -OutFile $temporary
                    Move-Item -LiteralPath $temporary -Destination $path -Force
                } finally {
                    Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
                }
            }
        }
        $path = (Resolve-Path -LiteralPath $path -ErrorAction Stop).ProviderPath
        if ((Get-Item -LiteralPath $path).Length -lt 50MB) {
            throw "The WebView2 $Architecture prerequisite must be the full offline installer, not the bootstrapper."
        }
        $signature = Get-AuthenticodeSignature -LiteralPath $path
        if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate -or
            $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation(?:,|$)') {
            throw "The WebView2 $Architecture installer does not have a valid Microsoft signature: $path"
        }
        Write-Host ("WebView2 $Architecture SHA-256: " + (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash)
        return $path
    }
    $runtimeX64 = Resolve-WebView2Installer $WebView2X64Installer 'X64' 'https://go.microsoft.com/fwlink/p/?LinkId=2124701'
    $innoArguments = @("/DTargetArchitecture=$TargetArchitecture", "/DWebView2X64Installer=$runtimeX64")
    if ($TargetArchitecture -eq 'universal') {
        $runtimeX86 = Resolve-WebView2Installer $WebView2X86Installer 'X86' 'https://go.microsoft.com/fwlink/p/?LinkId=2099617'
        $innoArguments += "/DWebView2X86Installer=$runtimeX86"
    }
    & $InnoCompilerPath @innoArguments 'packaging\windows\CrossGestures.iss'
    if ($LASTEXITCODE -ne 0) { throw 'Windows installer build failed.' }

    $app = Get-Item -LiteralPath 'WGestures.App\bin\Release\CrossGestures.exe'
    $architectureSuffix = if ($TargetArchitecture -eq 'x64') { '-x64' } else { '' }
    $installerName = 'CrossGestures-{0}{1}-Windows-Setup.exe' -f $app.VersionInfo.FileVersion, $architectureSuffix
    $installer = Get-Item -LiteralPath (Join-Path 'build\windows' $installerName)
    & (Join-Path $PSScriptRoot 'Test-WindowsBuild.ps1') `
        -InstallerPath $installer.FullName

    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $installer.FullName).Hash
    Write-Host "Installer: $($installer.FullName)"
    Write-Host "SHA-256:  $hash"
}
finally {
    Pop-Location
}
