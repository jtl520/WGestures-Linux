param(
    [string]$CompilerPath,
    [string]$NewtonsoftPath,
    [string]$OutputDirectory = "$PSScriptRoot\..\build\windows-compact-panel"
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (!$CompilerPath) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $installation = & $vswhere -latest -products * -requires Microsoft.Component.MSBuild -property installationPath
    if (!$installation) { throw 'Visual Studio compiler was not found.' }
    $CompilerPath = Join-Path $installation 'MSBuild\Current\Bin\Roslyn\csc.exe'
}
if (!$NewtonsoftPath) { $NewtonsoftPath = Join-Path $repo 'WGestures.App\bin\Release\Newtonsoft.Json.dll' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force $OutputDirectory | Out-Null
$exe = Join-Path $OutputDirectory 'WindowsCompactPanelSmoke.exe'
$source = Join-Path $repo 'WGestures.App\QuickPanel'
& $CompilerPath /nologo /target:exe "/out:$exe" /reference:System.Drawing.dll /reference:System.Windows.Forms.dll `
    "/resource:$repo\gnome-extension\defaults\panel-skins.json,CrossGestures.PanelSkins.json" "$source\PanelSkin.cs" `
    "/reference:$NewtonsoftPath" "$source\PanelConfig.cs" "$source\UrlFavicon.cs" `
    "$source\ApplicationPickerDialog.cs" "$source\PanelItemDialog.cs" "$source\QuickPanelForm.cs" `
    "$PSScriptRoot\WindowsCompactPanelSmoke.cs"
if ($LASTEXITCODE -ne 0) { throw 'Compact panel test compilation failed.' }
Copy-Item $NewtonsoftPath $OutputDirectory -Force
& $exe $OutputDirectory
if ($LASTEXITCODE -ne 0) { throw 'Compact panel visual and layout checks failed.' }
