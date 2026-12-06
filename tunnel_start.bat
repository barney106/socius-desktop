@echo off
echo Acceso remoto desactivado por seguridad.
echo No hay autenticacion segura para acceso publico.
pause
exit /b 1
chcp 65001 >nul
title Socius Desktop - Tunel Remoto Cloudflare
color 0b

echo =====================================================================
echo    🌐 SOCIUS DESKTOP - ACCESO REMOTO SEGURO (CLOUDFLARE TUNNEL)
echo =====================================================================
echo.
echo Este script conecta Socius Desktop con el exterior mediante un túnel
echo cifrado gratuito de Cloudflare, permitiendo acceder a tu compañero 3D
echo desde cualquier smartphone (Android / iOS) fuera de tu red local.
echo.
echo  [+] Sin abrir puertos en tu router (cero configuración NAT).
echo  [+] Certificado SSL oficial (desbloquea el micrófono nativo en móvil).
echo  [+] Totalmente gratuito y de baja latencia.
echo.

set CLOUDFLARED_BIN=cloudflared.exe

REM 1. Verificar si cloudflared está instalado o en esta carpeta
where %CLOUDFLARED_BIN% >nul 2>&1
if %ERRORLEVEL% EQU 0 goto :RUN_TUNNEL

if exist "%~dp0cloudflared.exe" (
    set CLOUDFLARED_BIN="%~dp0cloudflared.exe"
    goto :RUN_TUNNEL
)

echo [!] No se encontró cloudflared.exe en tu sistema.
echo [!] Descargando binario oficial portátil de Cloudflare desde GitHub...
echo.

powershell -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; (New-Object System.Net.WebClient).DownloadFile('https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe', '%~dp0cloudflared.exe')"

if not exist "%~dp0cloudflared.exe" (
    echo.
    echo [ERROR] No se pudo descargar automáticamente cloudflared.exe.
    echo Puedes descargarlo manualmente desde:
    echo   https://github.com/cloudflare/cloudflared/releases/latest
    echo y colocar 'cloudflared.exe' en esta misma carpeta.
    pause
    exit /b 1
)

set CLOUDFLARED_BIN="%~dp0cloudflared.exe"
echo [OK] Cloudflared descargado con éxito.
echo.

:RUN_TUNNEL
echo =====================================================================
echo   🚀 INICIANDO TÚNEL HACIA http://localhost:8080 ...
echo =====================================================================
echo.
echo Busca abajo la línea que contiene tu enlace público:
echo   👉 https://[palabras-aleatorias].trycloudflare.com
echo.
echo Copia ese enlace y ábrelo en el navegador de tu móvil desde cualquier
echo lugar (WiFi externa, datos móviles 4G/5G, etc.).
echo.
echo Pulsa Ctrl+C para detener el túnel cuando termines.
echo =====================================================================
echo.

%CLOUDFLARED_BIN% tunnel --url http://localhost:8080
pause
