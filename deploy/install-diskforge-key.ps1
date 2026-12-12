#Requires -RunAsAdministrator
<#
Копирует закрытый ключ издателя DiskForge в папку, доступную только администраторам и SYSTEM (Windows).

  powershell -ExecutionPolicy Bypass -File deploy\install-diskforge-key.ps1 `
      -Source C:\project\df-commercial\publisher-secrets\signing-private.pem

Запускать из PowerShell «от имени администратора», из каталога сайта. Скрипт проверяет, что ключ совпадает
с открытым ключом DiskForge (deploy\diskforge-publisher-public-key.hex), копирует его в
C:\ProgramData\TechVault\diskforge и снимает доступ у всех, кроме Administrators и SYSTEM. Исходный файл
не трогает. Сам ключ на экран не выводится.

Учтите: процесс, запущенный без прав администратора (например, обычный runserver), ключ прочитать не сможет.
#>
param(
    [Parameter(Mandatory = $true)][string]$Source,
    [string]$Destination = "C:\ProgramData\TechVault\diskforge",
    [string]$Python = (Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe")
)
$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "Нет файла ключа: $Source" }
$publicHex = Join-Path $PSScriptRoot "diskforge-publisher-public-key.hex"
$siteRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([IO.Path]::GetFullPath($Destination).StartsWith($siteRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "Папка ключа не должна быть внутри каталога сайта"
}

Write-Host "==> Проверка ключа"
$check = @'
import hmac, sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
key = serialization.load_pem_private_key(Path(sys.argv[1]).read_bytes(), password=None)
if not isinstance(key, Ed25519PrivateKey):
    sys.exit("Not an Ed25519 DiskForge publisher key")
actual = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
if not hmac.compare_digest(actual, Path(sys.argv[2]).read_text().strip()):
    sys.exit("Key does not match the DiskForge public key")
print("    Ed25519, matches the DiskForge public key")
'@
$check | & $Python -I - $Source $publicHex
if ($LASTEXITCODE -ne 0) { throw "Проверка ключа не пройдена" }

Write-Host "==> Копирование в $Destination"
New-Item -ItemType Directory -Force -Path $Destination | Out-Null
$target = Join-Path $Destination "signing-private.pem"
Copy-Item -LiteralPath $Source -Destination $target -Force

Write-Host "==> Доступ только Administrators и SYSTEM"
# *S-1-5-32-544 — Administrators, *S-1-5-18 — SYSTEM (SID, чтобы работало на любом языке Windows)
icacls $Destination /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" /T /C | Out-Null
icacls $target /inheritance:r /grant:r "*S-1-5-32-544:F" "*S-1-5-18:F" /C | Out-Null
icacls $Destination
icacls $target

Write-Host "==> Готово. Путь для настроек: DISKFORGE_LICENSE_PRIVATE_KEY=$target"
