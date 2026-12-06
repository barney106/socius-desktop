@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PROFILE=%~1"
set "HTTP_PORT=%~2"
set "WS_PORT=%~3"

if "%PROFILE%"=="" (
    echo =======================================================
    echo   🤖 Socius Desktop - Iniciar Perfil Aislado
    echo =======================================================
    echo Este lanzador arranca una instancia independiente en segundo
    echo plano (sin ventana en el monitor del PC), ideal para que
    echo tus hijos o companeros se conecten desde su tablet o movil.
    echo.
    set /p PROFILE="Introduce el nombre del perfil (ej: lucas, sofia): "
)

if "%PROFILE%"=="" (
    echo [ERROR] No se indico un nombre de perfil. Cancelando...
    timeout /t 3 >nul
    exit /b 1
)

echo.
echo =======================================================
echo   Iniciando Socius para el perfil: %PROFILE%
echo =======================================================

set "CMD_ARGS=--profile %PROFILE%"
if not "%HTTP_PORT%"=="" set "CMD_ARGS=%CMD_ARGS% --http-port %HTTP_PORT%"
if not "%WS_PORT%"=="" set "CMD_ARGS=%CMD_ARGS% --ws-port %WS_PORT%"

start "Socius-Profile-%PROFILE%" cmd /k "title Socius Server [%PROFILE%] && python scripts\server.py %CMD_ARGS%"

echo.
echo [OK] Instancia iniciada en una ventana de consola dedicada.
echo [INFO] Para detener este perfil en cualquier momento, ejecuta:
echo        detener_perfil.bat %PROFILE%
echo.
timeout /t 4 >nul
