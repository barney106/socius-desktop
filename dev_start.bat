@echo off
cd /d "%~dp0"
title Socius Desktop - Launcher (Dev Mode)

echo =======================================================
echo   1. Iniciando Servidor Socius (Voz, IA y Control)...
echo =======================================================
start "Socius-Server" cmd /k "python scripts\server.py"

echo Esperando a que el backend WebSocket este listo...
timeout /t 2 /nobreak >nul

echo =======================================================
echo   2. Iniciando Socius Desktop 3D...
echo =======================================================
if exist ".\node_modules\electron\dist\electron.exe" (
    start "Socius-UI" ".\node_modules\electron\dist\electron.exe" .
) else (
    start "Socius-UI" npx electron .
)

echo.
echo =======================================================
echo   Todo en ejecucion. Para cerrar ambos rapidamente,
echo   ejecuta: dev_stop.bat
echo =======================================================
