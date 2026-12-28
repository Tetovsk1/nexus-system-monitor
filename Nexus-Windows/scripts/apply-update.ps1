# Aplica uma atualização depois de a aplicação fechar.
# Uso interno (a app chama este script com o zip já descarregado e verificado).
param(
    [Parameter(Mandatory = $true)][string]$Zip,
    [string]$AppDir = (Split-Path -Parent $PSScriptRoot),
    [string]$Launcher = '',
    [string]$Sha256 = '',
    [int]$WaitSeconds = 90,
    [switch]$NoRestart
)

$ErrorActionPreference = 'Stop'
if (-not $Launcher) { $Launcher = Join-Path $AppDir 'ABRIR-NEXUS.vbs' }

$logDir = Join-Path $env:LOCALAPPDATA 'NexusSystemMonitor'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logPath = Join-Path $logDir 'update.log'

function Write-Log([string]$Message) {
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
}

Write-Log "Atualização iniciada: $Zip"
if (-not (Test-Path -LiteralPath $Zip)) {
    Write-Log 'Zip não encontrado; a abortar.'
    exit 1
}
if ($Sha256) {
    $actualHash = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $Sha256.ToLowerInvariant()) {
        Write-Log 'SHA256 do zip não corresponde ao esperado; a abortar.'
        exit 2
    }
}

# 1. Espera que a aplicação feche.
$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
    $running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$AppDir*" }
    if (-not $running) { break }
    Start-Sleep -Milliseconds 700
}
Write-Log 'Aplicação fechada (ou tempo de espera esgotado).'

# 2. Backup dos ficheiros que vão ser substituídos.
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $AppDir "backup-update-$stamp"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach ($pattern in @('*.pyw', '*.py', '*.md', '*.txt', '*.vbs', '*.ico')) {
    Get-ChildItem -LiteralPath $AppDir -Filter $pattern -File -ErrorAction SilentlyContinue |
        Copy-Item -Destination $backup -Force
}
Write-Log "Backup: $backup"

# 3. Extrai e copia por cima, preservando configuração/logs/backups.
$temp = Join-Path $env:TEMP ("NexusUpdate-" + $stamp)
if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
Expand-Archive -LiteralPath $Zip -DestinationPath $temp -Force
$source = $temp
$children = @(Get-ChildItem -LiteralPath $temp)
if ($children.Count -eq 1 -and $children[0].PSIsContainer) { $source = $children[0].FullName }

$robocopyArgs = @(
    $source, $AppDir, '/E',
    '/XF', 'nexus_config.json', 'kraken_config.json', '*.log', '*.pyc',
    '/XD', 'backup*', '__pycache__', '.git', 'tests', 'dependencies\librehardwaremonitor',
    '/NFL', '/NDL', '/NJH', '/NJS', '/NP'
)
& robocopy @robocopyArgs | Out-Null
if ($LASTEXITCODE -ge 8) {
    Write-Log "robocopy falhou com código $LASTEXITCODE"
    exit 1
}
Write-Log 'Ficheiros atualizados.'

# 4. Mantém apenas os 2 backups mais recentes.
Get-ChildItem -LiteralPath $AppDir -Directory -Filter 'backup-*' -ErrorAction SilentlyContinue |
    Sort-Object Name -Descending | Select-Object -Skip 2 |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }

# 5. Reabre a aplicação.
$wscript = Join-Path $env:WINDIR 'System32\wscript.exe'
if ($NoRestart) {
    Write-Log 'Reinício desativado (-NoRestart).'
} elseif (Test-Path -LiteralPath $Launcher) {
    Start-Process -FilePath $wscript -ArgumentList ('"' + $Launcher + '"') -WorkingDirectory $AppDir
    Write-Log 'Aplicação reaberta.'
} else {
    Write-Log "Launcher não encontrado: $Launcher"
}

Write-Log 'Atualização concluída.'
exit 0
