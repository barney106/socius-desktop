@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Socius Desktop - Perfiles e Instancias

echo ======================================================================
echo   📊 SOCIUS DESKTOP - ESTADO DE PERFILES E INSTANCIAS
echo ======================================================================
echo.

python -c "
import os, glob, json, socket, subprocess

root = r'%~dp0'.rstrip('\\')
h_name = socket.gethostname().lower()

def is_port_listening(port):
    if not port: return False
    try:
        cmd = f'netstat -ano -p tcp | findstr :{port}'
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        return 'LISTENING' in proc.stdout
    except Exception:
        return False

# 1. Perfil Principal (default)
def_active = is_port_listening(8080) and is_port_listening(8765)
status_def = '🟢 ACTIVO' if def_active else '⚪ DETENIDO'
print(f'• Perfil: DEFAULT (Principal PC)')
print(f'  Estado:       {status_def}')
print(f'  Puertos:      HTTP 8080 | WS 8765 | HTTPS 8443')
print(f'  URL Tablet:   http://{h_name}.local:8080')
print('-' * 68)

# 2. Perfiles secundarios
settings_files = glob.glob(os.path.join(root, 'settings_*.json'))
if not settings_files:
    print('No hay perfiles secundarios registrados todavia.')
    print('Para crear uno, ejecuta: iniciar_perfil.bat <nombre>')
else:
    for sf in sorted(settings_files):
        fname = os.path.basename(sf)
        p_name = fname.replace('settings_', '').replace('.json', '')
        try:
            with open(sf, 'r', encoding='utf-8') as f:
                d = json.load(f)
            h_p = d.get('http_port', 'N/A')
            ws_p = d.get('ws_port', 'N/A')
            active = is_port_listening(h_p) and is_port_listening(ws_p) if h_p != 'N/A' else False
            status = '🟢 ACTIVO' if active else '⚪ DETENIDO'
            avatar = d.get('avatar_model', 'claude')
            voice = d.get('voice', 'default')
            pers = d.get('personality', 'standard')
            print(f'• Perfil: {p_name.upper()}')
            print(f'  Estado:       {status}')
            print(f'  Puertos:      HTTP {h_p} | WS {ws_p}')
            print(f'  Config:       Avatar: {avatar} | Voz: {voice} | Rol: {pers}')
            print(f'  URL Tablet:   http://{h_name}.local:{h_p}')
            print('-' * 68)
        except Exception as e:
            pass
"

echo.
echo ======================================================================
echo   COMANDOS DISPONIBLES:
echo   • Iniciar un perfil: iniciar_perfil.bat [nombre]
echo   • Detener un perfil: detener_perfil.bat [nombre]
echo ======================================================================
echo.
pause
