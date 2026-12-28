$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectFile = Join-Path $ProjectDir 'NexusLhmBridge.csproj'
$RootDir = Split-Path -Parent (Split-Path -Parent $ProjectDir)
$OutputDir = Join-Path $RootDir 'dependencies\librehardwaremonitor'

$dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
if (-not $dotnet) {
    throw '.NET 10 SDK not found. Install the .NET 10 SDK, then run this script again.'
}

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$Bridge = Join-Path $OutputDir 'NexusLhmBridge.exe'
$TempOutput = Join-Path $env:TEMP ('NexusLhmBridge-publish-' + [guid]::NewGuid().ToString('N'))
try {
    dotnet publish $ProjectFile `
        --configuration Release `
        --runtime win-x64 `
        --self-contained true `
        -p:PublishSingleFile=true `
        -p:IncludeNativeLibrariesForSelfExtract=true `
        -p:DebugType=None `
        -p:DebugSymbols=false `
        --output $TempOutput

    if ($LASTEXITCODE -ne 0) { throw 'NexusLhmBridge publish failed.' }
    $BuiltBridge = Join-Path $TempOutput 'NexusLhmBridge.exe'
    if (-not (Test-Path $BuiltBridge)) { throw "Published bridge not found: $BuiltBridge" }
    Copy-Item -Force $BuiltBridge $Bridge
}
finally {
    if (Test-Path $TempOutput) { Remove-Item -Recurse -Force $TempOutput }
}

if (-not (Test-Path $Bridge)) { throw "Bridge output missing: $Bridge" }
Write-Host "Nexus LHM bridge ready: $Bridge" -ForegroundColor Green
Write-Host 'Protocol v2 adds parent hardware identifiers for generic device association.'
Write-Host 'The bridge is managed by Nexus and does not open a monitoring GUI.'
