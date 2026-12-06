@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PROFILE=%~1"

if "%PROFILE%"=="" (
    echo =======================================================
    echo   🖥️ Socius Desktop - Abrir Ventana de Perfil en PC
    echo =======================================================
    set /p PROFILE="Introduce el nombre del perfil (ej: lucas): "
)

if "%PROFILE%"=="" (
    echo [ERROR] No se indico un nombre de perfil. Cancelando...
    timeout /t 2 >nul
    exit /b 1
)

:: Obtener puerto WS del perfil
for /f "tokens=*" %%a in ('python -c "
import os, json
root = r'%~dp0'.rstrip('\\')
s_file = os.path.join(root, 'settings_%PROFILE%.json')
ws_p = '8765'
if os.path.exists(s_file):
    try:
        with open(s_file, 'r', encoding='utf-8') as f:
            ws_p = str(json.load(f).get('ws_port', '8765'))
    except Exception: pass
print(ws_p)
"') do set "WS_PORT=%%a"

echo Iniciando ventana flotante para %PROFILE% en puerto WS %WS_PORT%...

if exist ".\node_modules\electron\dist\electron.exe" (
    start "Socius-UI-%PROFILE%" ".\node_modules\electron\dist\electron.exe" . --profile %PROFILE% --ws-port %WS_PORT%
) else (
    start "Socius-UI-%PROFILE%" npx electron . --profile %PROFILE% --ws-port %WS_PORT%
)
