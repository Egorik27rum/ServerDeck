param(
    [Parameter(Mandatory)][string]$InnoCompiler,
    [Parameter(Mandatory)][string]$OpenSshDirectory,
    [string]$Python = 'python',
    [string]$OutputDirectory = 'dist',
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = '0.3.8'
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python -m PyInstaller --noconfirm --onedir --windowed --name GameServerClient --icon modes/zomboid/mc_client/assets/app.ico --add-data 'modes/zomboid/mc_client/assets:modes/zomboid/mc_client/assets' --add-data 'modes/minecraft/mc_client/assets:modes/minecraft/mc_client/assets' game_server_client.py
    if ($LASTEXITCODE -ne 0) { throw 'Application build failed' }
    $target = New-Item -ItemType Directory -Force 'dist/GameServerClient/openssh'
    foreach ($file in 'ssh.exe','ssh-keygen.exe','ssh-sk-helper.exe','ssh-pkcs11-helper.exe','libcrypto.dll','LICENSE.txt','NOTICE.txt') {
        Copy-Item (Join-Path $OpenSshDirectory $file) $target.FullName
    }
    & $InnoCompiler "/O$OutputDirectory" "/DAppVersion=$Version" setup.iss
    if ($LASTEXITCODE -ne 0) { throw 'Installer build failed' }
} finally {
    Pop-Location
}
