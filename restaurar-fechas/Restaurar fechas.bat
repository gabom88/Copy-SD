@echo off
rem Devuelve a los archivos copiados con la version JavaScript su fecha original.
rem Lee fechas.txt. Solo cambia la fecha de modificacion, nunca el contenido.
setlocal DisableDelayedExpansion
chcp 65001 >nul
title Restaurar fechas
set "RF_CARPETA=%~1"
set "RF_AQUI=%~dp0"
set "RF_YO=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -STA -Command "$t=[IO.File]::ReadAllText($env:RF_YO,[Text.Encoding]::UTF8); $m='#--- POWER'+'SHELL ---'; & ([ScriptBlock]::Create($t.Substring($t.IndexOf($m))))"
set "RF_COD=%ERRORLEVEL%"
echo.
if not defined RF_SIN_PAUSA pause
exit /b %RF_COD%
#--- POWERSHELL ---
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
$dir = if ($env:RF_CARPETA) { $env:RF_CARPETA } else { $env:RF_AQUI }
$lista = Join-Path $dir 'fechas.txt'
if (-not $env:RF_CARPETA -and -not (Test-Path -LiteralPath $lista)) {
    Write-Host 'No hay fechas.txt junto a este script. Elige la carpeta donde copiaste los archivos.'
    Add-Type -AssemblyName System.Windows.Forms
    $d = New-Object System.Windows.Forms.FolderBrowserDialog
    $d.Description = 'Elige la carpeta donde copiaste los archivos (la que tiene fechas.txt)'
    if ($d.ShowDialog() -ne 'OK') { Write-Host 'Cancelado. No se cambió nada.'; exit 1 }
    $dir = $d.SelectedPath
    $lista = Join-Path $dir 'fechas.txt'
}
if (-not (Test-Path -LiteralPath $lista)) {
    Write-Host "No encuentro fechas.txt en: $dir" -ForegroundColor Red
    Write-Host 'No se cambió nada.'
    exit 1
}
$epoca = New-Object DateTime 1970, 1, 1, 0, 0, 0, ([DateTimeKind]::Utc)
$ok = 0; $faltan = 0; $mal = 0
foreach ($ln in [IO.File]::ReadAllLines($lista, [Text.Encoding]::UTF8)) {
    if ($ln -notmatch '^(\d+)\t(.+)$') { continue }
    $ms = [double]$matches[1]; $n = $matches[2]
    # Solo nombres simples: nunca tocar nada fuera de esta carpeta.
    if ($n -match '[\\/:]' -or $n -eq '..') { $mal++; continue }
    $f = Join-Path $dir $n
    if (-not [IO.File]::Exists($f)) { $faltan++; continue }
    try {
        [IO.File]::SetLastWriteTimeUtc($f, $epoca.AddMilliseconds($ms))
        $ok++
    } catch {
        $mal++
        Write-Host "No se pudo: $n  ($($_.Exception.Message))" -ForegroundColor Red
    }
}
Write-Host "Fechas restauradas: $ok" -ForegroundColor Green
if ($faltan) { Write-Host "Ya no están en la carpeta: $faltan" }
if ($mal) { Write-Host "Con error: $mal" -ForegroundColor Red; exit 1 }
exit 0
