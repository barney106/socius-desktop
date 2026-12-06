import os
import re
import sys
import json
import time
import base64
import ctypes
import asyncio
import socket
import webbrowser
import subprocess
import threading
import struct
import urllib.parse
import warnings
from functools import partial
import secrets
import hmac
from datetime import datetime

# Silenciar avisos de ciclo de vida / depreciación de Python en bibliotecas de Google
warnings.filterwarnings("ignore", category=FutureWarning, module="google.api_core")
warnings.filterwarnings("ignore", message=".*Python version.*Google will stop supporting.*")

import edge_tts
import websockets
import pyaudio
import speech_recognition as sr
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

PROJECT_ROOT = (os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(sys.executable))))
                if getattr(sys, "frozen", False)
                else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

def load_access_token():
    token_path = os.path.join(PROJECT_ROOT, ".socius-token")
    try:
        with open(token_path, "x", encoding="ascii") as f:
            token = secrets.token_urlsafe(32)
            f.write(token)
            return token
    except FileExistsError:
        with open(token_path, encoding="ascii") as f:
            token = f.read().strip()
        if len(token) < 32:
            raise RuntimeError("Invalid Socius access token; remove it only after stopping all instances.")
        return token

ACCESS_TOKEN = load_access_token()

PROFILE = "default"
SETTINGS_FILE = os.path.join(PROJECT_ROOT, "settings.json")
HTTP_PORT = 8080
HTTPS_PORT = 8443
WS_PORT = 8765
WSS_PORT = 8766

CONNECTED_CLIENTS = set()
VOICE = os.getenv("VOICE", "es-ES-AlvaroNeural")

# Variables de estado multi-proveedor de IA
AI_PROVIDER = (os.getenv("AI_PROVIDER") or "").lower().strip()
ACTIVE_MODEL_NAME = os.getenv("AI_MODEL") or os.getenv("GEMINI_MODEL")

gemini_model = None
gemini_chat = None
openai_client = None
anthropic_client = None

OPENAI_HISTORY = []
CLAUDE_HISTORY = []

# ==============================================================
# GESTOR DE AUTORIZACIÓN DE COMANDOS DE TERMINAL (AGY, CLAUDE, ETC.)
# ==============================================================
import tempfile
PENDING_APPROVALS = {}
APPROVAL_LOCK = threading.Lock()
GUARD_IPC_DIR = os.path.join(tempfile.gettempdir(), "claude_mascot_ipc")
try:
    os.makedirs(GUARD_IPC_DIR, exist_ok=True)
except Exception:
    pass

def _guard_ipc_watcher():
    """Vigila solicitudes de autorización basadas en archivos IPC para entornos sin acceso de red local (sandboxes)."""
    while True:
        try:
            if os.path.exists(GUARD_IPC_DIR):
                for fname in os.listdir(GUARD_IPC_DIR):
                    if fname.startswith("req_") and fname.endswith(".json"):
                        fpath = os.path.join(GUARD_IPC_DIR, fname)
                        try:
                            with open(fpath, "r", encoding="utf-8") as f:
                                payload = json.load(f)
                            os.remove(fpath)
                        except Exception:
                            continue

                        req_id = payload.get("id") or f"ipc_{int(time.time()*1000)}"
                        agent = payload.get("agent", "Agente AI")
                        command = payload.get("command", "")
                        timeout = float(payload.get("timeout", 60.0))

                        ev = threading.Event()
                        item = {
                            "id": req_id,
                            "agent": agent,
                            "command": command,
                            "event": ev,
                            "approved": False,
                            "resolved": False,
                            "reason": "Tiempo agotado"
                        }

                        with APPROVAL_LOCK:
                            PENDING_APPROVALS[req_id] = item

                        if MAIN_LOOP and MAIN_LOOP.is_running():
                            asyncio.run_coroutine_threadsafe(
                                broadcast_command_approval(req_id, agent, command),
                                MAIN_LOOP
                            )

                        def _wait_and_write(rid, e, t):
                            e.wait(timeout=t)
                            with APPROVAL_LOCK:
                                final_item = PENDING_APPROVALS.pop(rid, None)
                            appr = final_item.get("approved", False) if final_item else False
                            reas = final_item.get("reason", "Cancelado") if final_item else "Cancelado"
                            res_path = os.path.join(GUARD_IPC_DIR, f"res_{rid}.json")
                            try:
                                with open(res_path, "w", encoding="utf-8") as rf:
                                    json.dump({"approved": appr, "reason": reas}, rf)
                            except Exception:
                                pass

                        threading.Thread(target=_wait_and_write, args=(req_id, ev, timeout), daemon=True).start()
        except Exception:
            pass
        time.sleep(0.12)

def start_guard_ipc_watcher():
    """Inicia el vigilante de autorizaciones IPC si estamos en el perfil principal."""
    if PROFILE == "default":
        threading.Thread(target=_guard_ipc_watcher, daemon=True).start()

async def broadcast_command_approval(req_id: str, agent: str, command: str):
    """Envía un evento a la ventana flotante de Electron y reproduce alerta."""
    payload = {
        "type": "command_approval_request",
        "id": req_id,
        "agent": agent,
        "command": command
    }
    dead_clients = set()
    msg_str = json.dumps(payload)
    for c in list(CONNECTED_CLIENTS):
        try:
            await c.send(msg_str)
        except Exception:
            dead_clients.add(c)
    CONNECTED_CLIENTS.difference_update(dead_clients)

    await notify_mascot(state="alert", label=f"🛡️ {agent} pide permiso")

    # Resumen amigable para avisar por voz
    short_cmd = command.strip()
    if len(short_cmd) > 50:
        short_cmd = short_cmd[:45] + "..."
    await speak(f"Atención: {agent} quiere ejecutar un comando en la consola: {short_cmd}. ¿Lo autorizo?")

async def notify_approval_closed(req_id: str, approved: bool):
    """Notifica al frontend que la solicitud de aprobación fue resuelta."""
    payload = {
        "type": "command_approval_closed",
        "id": req_id,
        "approved": approved
    }
    dead_clients = set()
    msg_str = json.dumps(payload)
    for c in list(CONNECTED_CLIENTS):
        try:
            await c.send(msg_str)
        except Exception:
            dead_clients.add(c)
    CONNECTED_CLIENTS.difference_update(dead_clients)

    if approved:
        await notify_mascot(state="success", label="Comando autorizado")
    else:
        await notify_mascot(state="error", label="Comando bloqueado")

def resolve_command_approval(req_id: str = None, approved: bool = False, reason: str = ""):
    """Resuelve una solicitud de aprobación pendiente (vía botón UI o voz)."""
    with APPROVAL_LOCK:
        if not req_id and PENDING_APPROVALS:
            req_id = list(PENDING_APPROVALS.keys())[-1]
        
        item = PENDING_APPROVALS.get(req_id)
        if item and not item.get("resolved"):
            item["approved"] = approved
            item["resolved"] = True
            item["reason"] = reason or ("Aprobado por el usuario" if approved else "Denegado por el usuario")
            item["event"].set()
            
            if MAIN_LOOP and MAIN_LOOP.is_running():
                asyncio.run_coroutine_threadsafe(
                    notify_approval_closed(req_id, approved),
                    MAIN_LOOP
                )
            return True
    return False

def check_pending_approval_voice(prompt: str) -> bool:
    """Si hay una aprobación pendiente y el usuario responde afirmativa o negativamente por voz."""
    with APPROVAL_LOCK:
        has_pending = any(not it.get("resolved") for it in PENDING_APPROVALS.values())
    if not has_pending:
        return False

    clean_p = prompt.strip().lower()
    clean_p = re.sub(r'^[^\w]+|[^\w]+$', '', clean_p)

    affirmative = {
        "si", "sí", "autorízalo", "autorizalo", "autorizar", "autorízala", "autorizala",
        "adelante", "permitir", "permítelo", "permitelo", "vale", "acepta", "aceptar",
        "dale", "ejecútalo", "ejecutalo", "claro", "autorizado", "ok", "afirmativo", "procede"
    }
    negative = {
        "no", "cancela", "cancelar", "bloquear", "bloquea", "bloquéalo", "bloquealo",
        "rechazar", "recházalo", "rechazalo", "para", "ni de coña", "denegar", "denégalo",
        "denegalo", "detener", "parar"
    }

    words = set(re.findall(r'\b\w+\b', clean_p))
    if words.intersection(affirmative) or clean_p in affirmative:
        resolve_command_approval(None, True, "Autorizado por voz")
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Comando autorizado. Ejecutando."), MAIN_LOOP)
        return True
    elif words.intersection(negative) or clean_p in negative:
        resolve_command_approval(None, False, "Denegado por voz")
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Comando bloqueado y cancelado."), MAIN_LOOP)
        return True

    return False

# ==============================================================
# HERRAMIENTAS NATIVAS DE GEMINI (FUNCTION CALLING)
# ==============================================================
# Helper para notificar a la mascota desde funciones de herramientas (síncronas)
MAIN_LOOP = None
OPENED_PROCESSES = []

def notify_from_tool(state: str, label: str):
    if MAIN_LOOP and MAIN_LOOP.is_running():
        asyncio.run_coroutine_threadsafe(notify_mascot(state, label), MAIN_LOOP)

def control_media(action: str) -> str:
    """Controla la reproducción multimedia universal en Windows (Spotify, YouTube, VLC, reproductores de música).
    Parámetros válidos para action:
    - 'play_pause': Pausa o reanuda la música/vídeo.
    - 'next': Salta a la siguiente canción.
    - 'previous': Vuelve a la canción anterior.
    - 'stop': Para la reproducción.
    - 'volume_up': Sube el volumen del sistema.
    - 'volume_down': Baja el volumen del sistema.
    - 'mute': Silencia o desactiva el silencio."""
    notify_from_tool("working", f"Media: {action}...")
    user32 = ctypes.windll.user32
    KEY_MAP = {
        "play_pause": 0xB3,
        "pause": 0xB3,
        "play": 0xB3,
        "pausar": 0xB3,
        "reanudar": 0xB3,
        "next": 0xB0,
        "siguiente": 0xB0,
        "previous": 0xB1,
        "anterior": 0xB1,
        "stop": 0xB2,
        "parar": 0xB2,
        "volume_up": 0xAF,
        "subir_volumen": 0xAF,
        "volume_down": 0xAE,
        "bajar_volumen": 0xAE,
        "mute": 0xAD,
        "silenciar": 0xAD
    }
    vk = KEY_MAP.get(action.lower().strip())
    if vk:
        # Repetir 3 veces en volumen para que sea notable
        repeats = 3 if "vol" in action.lower() else 1
        for _ in range(repeats):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)
        return f"Acción multimedia '{action}' ejecutada con éxito."
    return f"Acción multimedia '{action}' no reconocida. Usa play_pause, next, previous, volume_up, volume_down o mute."

def find_youtube_top_video_id(search_terms: str):
    """Busca en YouTube y extrae el ID del primer vídeo o playlist para reproducirlo directamente sin clics.
    Devuelve una tupla (video_id, playlist_id)"""
    try:
        import urllib.request
        query = urllib.parse.quote_plus(search_terms)
        url = f"https://www.youtube.com/results?search_query={query}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept-Language": "es-ES,es;q=0.9"
            }
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            content = resp.read().decode("utf-8", errors="ignore")
            
        # Si la petición incluye lista o playlist, priorizar IDs de playlist
        if any(w in search_terms.lower() for w in ("lista", "playlist", "album", "álbum", "discografia")):
            playlists = re.findall(r'list=([a-zA-Z0-9_-]{18,})', content)
            if playlists:
                return (None, playlists[0])

        matches = re.findall(r'/watch\?v=([a-zA-Z0-9_-]{11})', content)
        if matches:
            for vid in matches:
                return (vid, None)
    except Exception as e:
        print(f"Nota buscando video en YouTube: {e}")
    return (None, None)

def play_youtube(search_terms: str) -> str:
    """Busca e inicia automáticamente la reproducción de canciones, playlists, vídeos o artistas en YouTube sin requerir clics."""
    notify_from_tool("working", f"YouTube: {search_terms[:16]}...")
    video_id, playlist_id = find_youtube_top_video_id(search_terms)
    if playlist_id:
        url = f"https://www.youtube.com/watch?list={playlist_id}&autoplay=1"
        webbrowser.open(url)
        return f"Reproduciendo la lista de '{search_terms}' directamente en YouTube."
    elif video_id:
        url = f"https://www.youtube.com/watch?v={video_id}&autoplay=1"
        webbrowser.open(url)
        return f"Reproduciendo directamente '{search_terms}' en YouTube."
    else:
        encoded = urllib.parse.quote_plus(search_terms)
        url = f"https://www.youtube.com/results?search_query={encoded}"
        webbrowser.open(url)
        return f"He abierto la búsqueda de '{search_terms}' en YouTube."

def play_spotify(search_terms: str) -> str:
    """Busca y reproduce un artista, canción, álbum o lista de música en Spotify."""
    notify_from_tool("working", f"Spotify: {search_terms[:16]}...")
    query = urllib.parse.quote(search_terms)
    try:
        subprocess.Popen(f"start spotify:search:{query}", shell=True)
        return f"Buscando '{search_terms}' en Spotify para reproducir."
    except Exception:
        webbrowser.open(f"https://open.spotify.com/search/{query}")
        return f"Abriendo '{search_terms}' en el reproductor de Spotify."

def skip_ad() -> str:
    """Salta el anuncio de YouTube o salta a la siguiente pista multimedia."""
    notify_from_tool("working", "Saltando anuncio...")
    user32 = ctypes.windll.user32
    # Enviar secuencia de teclas Tab + Enter y tecla multimedia siguiente
    user32.keybd_event(0x09, 0, 0, 0)
    user32.keybd_event(0x09, 0, 2, 0)
    user32.keybd_event(0x0D, 0, 0, 0)
    user32.keybd_event(0x0D, 0, 2, 0)
    user32.keybd_event(0xB0, 0, 0, 0)
    user32.keybd_event(0xB0, 0, 2, 0)
    return "He enviado la orden para saltar el anuncio."

def open_app(app_name: str) -> str:
    """Abre aplicaciones comunes en Windows (ej: whatsapp, chrome, spotify, notepad, calc, code, explorer)."""
    notify_from_tool("working", f"Abriendo {app_name}...")
    app_lower = app_name.lower().strip()

    # 1. Tratamiento prioritario y multivia para WhatsApp en Windows (Store App UWP, Desktop y URI)
    if any(k in app_lower for k in ("whatsapp", "whats app", "wasap", "guatsap", "watsapp")):
        opened = False

        # A. Intentar abrir mediante ShellExecute con URI oficial whatsapp:
        try:
            os.startfile("whatsapp:")
            opened = True
        except Exception:
            pass

        # B. Intentar mediante explorer.exe con URI whatsapp: (activa el paquete de Microsoft Store en Windows 10/11)
        if not opened:
            try:
                proc = subprocess.Popen("explorer.exe whatsapp:", shell=False)
                OPENED_PROCESSES.append(proc)
                opened = True
            except Exception:
                pass

        # C. Intentar mediante start whatsapp: en shell
        if not opened:
            try:
                proc = subprocess.Popen("start whatsapp:", shell=True)
                OPENED_PROCESSES.append(proc)
                opened = True
            except Exception:
                pass

        # D. Buscar ejecutable directo de WhatsApp en LocalAppData o ProgramFiles
        if not opened:
            wa_candidates = [
                os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps\WhatsApp.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\WhatsApp\WhatsApp.exe"),
                os.path.expandvars(r"%PROGRAMFILES%\WhatsApp\WhatsApp.exe")
            ]
            for wa_path in wa_candidates:
                if os.path.exists(wa_path):
                    try:
                        proc = subprocess.Popen([wa_path], shell=False)
                        OPENED_PROCESSES.append(proc)
                        opened = True
                        break
                    except Exception:
                        pass

        if opened:
            return "WhatsApp abierto correctamente en tu equipo."
        else:
            # Si no se pudo iniciar localmente, abrir WhatsApp Web como respaldo transparente
            try:
                webbrowser.open("https://web.whatsapp.com")
                return "No he podido iniciar la app de escritorio de WhatsApp, así que he abierto WhatsApp Web en tu navegador."
            except Exception as e:
                return f"No he podido abrir WhatsApp ni en aplicación ni en navegador: {e}"

    # 2. Tratamiento prioritario y robusto para Spotify en Windows (Store App, Desktop App y URI)
    if "spotify" in app_lower:
        winapps_spotify = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps\Spotify.exe")
        appdata_spotify = os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe")
        opened = False

        if os.path.exists(winapps_spotify):
            try:
                proc = subprocess.Popen([winapps_spotify], shell=False)
                OPENED_PROCESSES.append(proc)
                opened = True
            except Exception:
                pass

        if not opened and os.path.exists(appdata_spotify):
            try:
                proc = subprocess.Popen([appdata_spotify], shell=False)
                OPENED_PROCESSES.append(proc)
                opened = True
            except Exception:
                pass

        if not opened:
            try:
                proc = subprocess.Popen("start spotify:", shell=True)
                OPENED_PROCESSES.append(proc)
                opened = True
            except Exception:
                pass

        if opened:
            return "Spotify abierto correctamente en tu equipo."
        else:
            webbrowser.open("https://open.spotify.com")
            return "No se pudo iniciar la app instalada, así que he abierto Spotify Web en tu navegador."

    # 3. Mapeo directo de utilidades nativas y programas habituales de Windows
    app_map = {
        "chrome": "start chrome",
        "google chrome": "start chrome",
        "navegador": "start chrome",
        "edge": "start msedge",
        "msedge": "start msedge",
        "microsoft edge": "start msedge",
        "firefox": "start firefox",
        "bloc de notas": "notepad",
        "notepad": "notepad",
        "calculadora": "calc",
        "calc": "calc",
        "vs code": "code",
        "vscode": "code",
        "code": "code",
        "explorador": "explorer",
        "archivos": "explorer",
        "carpetas": "explorer",
        "terminal": "start powershell",
        "powershell": "start powershell",
        "cmd": "start cmd",
        "consola": "start cmd",
        "administrador de tareas": "taskmgr",
        "task manager": "taskmgr",
        "taskmgr": "taskmgr",
        "paint": "mspaint",
        "mspaint": "mspaint",
        "word": "start winword",
        "excel": "start excel",
        "powerpoint": "start powerpnt"
    }

    if app_lower in app_map:
        cmd = app_map[app_lower]
        try:
            proc = subprocess.Popen(cmd, shell=True)
            OPENED_PROCESSES.append(proc)
            return f"Aplicación {app_name} iniciada con éxito en Windows."
        except Exception as e:
            return f"Hubo un error al intentar abrir {app_name}: {e}"

    # 4. Búsqueda inteligente y verificada en el sistema (PATH, Start Menu, App Paths)
    import shutil
    clean_target = app_name.strip().strip('"').strip("'")

    # 4a. Verificar si el comando o ejecutable existe en PATH
    if shutil.which(clean_target) or shutil.which(f"{clean_target}.exe"):
        try:
            proc = subprocess.Popen(f"start {clean_target}", shell=True)
            OPENED_PROCESSES.append(proc)
            return f"Aplicación {app_name} iniciada con éxito."
        except Exception as e:
            return f"Error al ejecutar {app_name}: {e}"

    # 4b. Buscar en accesos directos del Menú Inicio (*.lnk)
    start_dirs = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs")
    ]
    matched_lnk = None
    for sdir in start_dirs:
        if os.path.exists(sdir):
            for root, dirs, files in os.walk(sdir):
                for f in files:
                    if f.lower().endswith(".lnk") and clean_target.lower() in f.lower():
                        matched_lnk = os.path.join(root, f)
                        break
                if matched_lnk:
                    break
        if matched_lnk:
            break

    if matched_lnk:
        try:
            os.startfile(matched_lnk)
            return f"Aplicación {app_name} iniciada desde el Menú Inicio."
        except Exception as e:
            return f"Se encontró {app_name} pero hubo un error al abrirlo: {e}"

    # 4c. Si no se encontró en ningún lugar, responder con total HONESTIDAD (cero alucinaciones):
    return f"No he podido encontrar la aplicación '{app_name}' instalada en tu equipo. Comprueba si está instalada o con qué nombre aparece."

def open_folder(folder_name: str) -> str:
    """Abre carpetas habituales del usuario en Windows como Descargas, Escritorio, Documentos o Imágenes."""
    notify_from_tool("working", f"Carpeta: {folder_name}...")
    user_home = os.path.expanduser("~")
    folder_map = {
        "descargas": os.path.join(user_home, "Downloads"),
        "downloads": os.path.join(user_home, "Downloads"),
        "escritorio": os.path.join(user_home, "Desktop"),
        "desktop": os.path.join(user_home, "Desktop"),
        "documentos": os.path.join(user_home, "Documents"),
        "documents": os.path.join(user_home, "Documents"),
        "imágenes": os.path.join(user_home, "Pictures"),
        "imagenes": os.path.join(user_home, "Pictures"),
        "pictures": os.path.join(user_home, "Pictures"),
        "música": os.path.join(user_home, "Music"),
        "musica": os.path.join(user_home, "Music")
    }
    target = folder_map.get(folder_name.lower().strip(), os.path.join(user_home, folder_name))
    if os.path.exists(target):
        subprocess.Popen(f'explorer "{target}"', shell=True)
        return f"Carpeta {folder_name} abierta en el Explorador de archivos."
    return f"No encontré la carpeta {folder_name} en tu usuario."

# ==============================================================
# CONTROL DE RATÓN, TECLADO, VENTANAS Y CAPTURAS DE PANTALLA (WIN32)
# ==============================================================
user32 = ctypes.windll.user32 if sys.platform == "win32" else None

class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

# Constantes Win32 Mouse
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800

# Mapa de teclas virtuales (Virtual Keys)
VK_KEY_MAP = {
    "enter": 0x0D, "intro": 0x0D, "return": 0x0D,
    "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "tabulador": 0x09,
    "space": 0x20, "espacio": 0x20,
    "backspace": 0x08, "borrar": 0x08, "retroceso": 0x08,
    "delete": 0x2E, "supr": 0x2E, "suprimir": 0x2E,
    "up": 0x26, "arriba": 0x26,
    "down": 0x28, "abajo": 0x28,
    "left": 0x25, "izquierda": 0x25,
    "right": 0x27, "derecha": 0x27,
    "home": 0x24, "inicio": 0x24,
    "end": 0x23, "fin": 0x23,
    "pageup": 0x21, "repag": 0x21,
    "pagedown": 0x22, "avpag": 0x22,
    "f5": 0x74, "f11": 0x7A,
    "ctrl": 0x11, "control": 0x11,
    "alt": 0x12,
    "shift": 0x10, "mayus": 0x10,
    "win": 0x5B, "windows": 0x5B
}

def take_screenshot(filename: str = "") -> str:
    """Toma una captura de pantalla real del escritorio completo y la guarda en la carpeta de Imágenes o Escritorio."""
    notify_from_tool("working", "Capturando pantalla...")
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True)
        user_home = os.path.expanduser("~")
        pictures_dir = os.path.join(user_home, "Pictures", "Screenshots")
        if not os.path.exists(pictures_dir):
            try:
                os.makedirs(pictures_dir, exist_ok=True)
            except Exception:
                pictures_dir = os.path.join(user_home, "Pictures")
                if not os.path.exists(pictures_dir):
                    pictures_dir = os.path.join(user_home, "Desktop")

        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        if filename and filename.strip():
            safe_name = "".join(c for c in filename if c.isalnum() or c in "._- ")
            if not safe_name.lower().endswith(".png"):
                safe_name += ".png"
            target_path = os.path.join(pictures_dir, safe_name)
        else:
            target_path = os.path.join(pictures_dir, f"Captura_{timestamp}.png")

        img.save(target_path, "PNG")
        return f"Captura de pantalla guardada con éxito en: {target_path}"
    except Exception as e:
        subprocess.Popen("start snippingtool", shell=True)
        return f"Herramienta de recortes de Windows abierta (motivo: {e})."

def mouse_click(x: int = -1, y: int = -1, button: str = "left", clicks: int = 1) -> str:
    """Hace clic con el ratón (izquierdo, derecho, doble clic o botón central) en la posición (x, y) indicada o en la posición actual."""
    notify_from_tool("working", "Clic de ratón...")
    if not user32:
        return "El control de ratón solo está disponible en Windows."

    if int(x) >= 0 and int(y) >= 0:
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.04)

    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    cx, cy = pt.x, pt.y

    btn_lower = str(button).lower().strip()
    c_count = max(1, min(int(clicks), 5))

    if btn_lower in ("right", "derecho", "secundario"):
        down_flag, up_flag = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        btn_name = "derecho"
    elif btn_lower in ("middle", "central", "medio", "rueda"):
        down_flag, up_flag = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
        btn_name = "central"
    elif btn_lower in ("double", "doble", "doble_clic"):
        c_count = 2
        down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        btn_name = "doble"
    else:
        down_flag, up_flag = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        btn_name = "izquierdo"

    for i in range(c_count):
        user32.mouse_event(down_flag, 0, 0, 0, 0)
        time.sleep(0.03)
        user32.mouse_event(up_flag, 0, 0, 0, 0)
        if i < c_count - 1:
            time.sleep(0.06)

    return f"Clic {btn_name} ejecutado en pantalla ({cx}, {cy})."

def mouse_move(x: int, y: int) -> str:
    """Mueve el cursor del ratón a las coordenadas de pantalla (x, y) especificadas."""
    notify_from_tool("working", "Moviendo ratón...")
    if not user32:
        return "El control de ratón solo está disponible en Windows."
    user32.SetCursorPos(int(x), int(y))
    return f"Cursor del ratón movido a ({x}, {y})."

def mouse_scroll(clicks: int = -3) -> str:
    """Desplaza la rueda del ratón hacia arriba (positivo) o hacia abajo (negativo) en la ventana actual."""
    notify_from_tool("working", "Desplazando...")
    if not user32:
        return "El control de ratón solo está disponible en Windows."
    step = int(clicks) * 120
    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step, 0)
    direction = "arriba" if clicks > 0 else "abajo"
    return f"Desplazamiento del ratón hacia {direction} ({abs(clicks)} pasos)."

def type_text(text: str, press_enter: bool = False) -> str:
    """Escribe texto con el teclado en la ventana o aplicación activa en primer plano."""
    notify_from_tool("working", "Escribiendo...")
    if not user32:
        return "El control de teclado solo está disponible en Windows."

    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_KEYUP = 0x0002
    INPUT_KEYBOARD = 1

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_short), ("wParamH", ctypes.c_ushort)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long), ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]

    time.sleep(0.08)
    for ch in str(text):
        inp_down = _INPUT()
        inp_down.type = INPUT_KEYBOARD
        inp_down.union.ki.wScan = ord(ch)
        inp_down.union.ki.dwFlags = KEYEVENTF_UNICODE

        inp_up = _INPUT()
        inp_up.type = INPUT_KEYBOARD
        inp_up.union.ki.wScan = ord(ch)
        inp_up.union.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP

        arr = (_INPUT * 2)(inp_down, inp_up)
        user32.SendInput(2, arr, ctypes.sizeof(_INPUT))
        time.sleep(0.015)

    if press_enter:
        time.sleep(0.05)
        user32.keybd_event(0x0D, 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(0x0D, 0, 2, 0)

    preview = text if len(text) <= 30 else text[:27] + "..."
    return f"Texto escrito en pantalla: \"{preview}\"{' (y pulsado Enter)' if press_enter else ''}."

def press_key(key: str) -> str:
    """Presiona una tecla o atajo de teclado en Windows (ej: enter, esc, tab, space, backspace, f5, ctrl+s, alt+tab, etc.)."""
    notify_from_tool("working", f"Pulsando {key}...")
    if not user32:
        return "El control de teclado solo está disponible en Windows."

    parts = [p.strip().lower() for p in str(key).split("+") if p.strip()]
    if not parts:
        return "No se especificó ninguna tecla."

    vks = []
    for p in parts:
        if p in VK_KEY_MAP:
            vks.append(VK_KEY_MAP[p])
        elif len(p) == 1:
            vks.append(ord(p.upper()))
        elif p.startswith("f") and p[1:].isdigit():
            f_num = int(p[1:])
            if 1 <= f_num <= 12:
                vks.append(0x70 + (f_num - 1))
            else:
                return f"Tecla de función '{p}' fuera de rango."
        else:
            return f"Tecla '{p}' no reconocida."

    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)

    return f"Tecla o atajo '{key}' ejecutado con éxito."

def get_screen_info() -> str:
    """Obtiene la resolución de pantalla, coordenadas actuales del ratón y el título de la ventana activa en primer plano."""
    if not user32:
        return "Información de pantalla no disponible en este sistema operativo."
    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    hwnd = user32.GetForegroundWindow()
    length = user32.GetWindowTextLengthW(hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buff, length + 1)
    active_win = buff.value or "Escritorio / Sin ventana activa"
    return f"Pantalla: {sw}x{sh} px | Ratón en ({pt.x}, {pt.y}) | Ventana en primer plano: '{active_win}'"

def close_app(app_name: str) -> str:
    """Cierra por completo una aplicación o programa en Windows por su nombre (ej: spotify, chrome, notepad, calc, code)."""
    notify_from_tool("working", f"Cerrando {app_name}...")
    app_lower = app_name.lower().strip()
    
    process_map = {
        "spotify": ["Spotify.exe"],
        "chrome": ["chrome.exe"],
        "google chrome": ["chrome.exe"],
        "navegador": ["chrome.exe", "msedge.exe", "firefox.exe"],
        "edge": ["msedge.exe"],
        "firefox": ["firefox.exe"],
        "bloc de notas": ["notepad.exe"],
        "notepad": ["notepad.exe"],
        "calculadora": ["CalculatorApp.exe", "calc.exe"],
        "calc": ["CalculatorApp.exe", "calc.exe"],
        "vs code": ["Code.exe"],
        "vscode": ["Code.exe"],
        "code": ["Code.exe"],
        "discord": ["Discord.exe"],
        "steam": ["steam.exe"],
        "vlc": ["vlc.exe"]
    }
    
    targets = process_map.get(app_lower)
    if not targets:
        clean_name = re.sub(r'[^a-zA-Z0-9_\-\.]', '', app_lower)
        if not clean_name.endswith(".exe"):
            clean_name += ".exe"
        targets = [clean_name]
        
    killed = False
    for exe in targets:
        try:
            # /F fuerza el cierre de inmediato y /T cierra todos los subprocesos asociados
            res = subprocess.run(f'taskkill /IM "{exe}" /F /T', shell=True, capture_output=True, text=True)
            if res.returncode == 0 or "CORRECTO" in res.stdout or "SUCCESS" in res.stdout:
                killed = True
        except Exception as e:
            print(f"Error taskkill {exe}: {e}")
            
    if not killed:
        base_name = targets[0].replace(".exe", "")
        try:
            subprocess.run(
                f'powershell -Command "Stop-Process -Name {base_name}* -Force -ErrorAction SilentlyContinue"',
                shell=True,
                capture_output=True
            )
            killed = True
        except Exception:
            pass

    return f"He cerrado {app_name} correctamente."

def close_current_tab() -> str:
    """Cierra la pestaña actual del navegador web o la ventana activa enviando Ctrl + W."""
    notify_from_tool("working", "Cerrando pestaña...")
    user32 = ctypes.windll.user32
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x57, 0, 0, 0)
    user32.keybd_event(0x57, 0, 2, 0)
    user32.keybd_event(0x11, 0, 2, 0)
    return "Pestaña actual cerrada."

def close_opened_apps() -> str:
    """Cierra las aplicaciones o ventanas abiertas por la mascota."""
    notify_from_tool("working", "Cerrando apps...")
    count = 0
    for p in list(OPENED_PROCESSES):
        try:
            p.terminate()
            count += 1
        except Exception:
            pass
    OPENED_PROCESSES.clear()
    return f"Se han cerrado {count} aplicaciones abiertas por mí."

def set_timer(seconds: int, description: str = "Temporizador") -> str:
    """Programa una alarma o cuenta atrás en segundos que avisará con voz y celebración al terminar."""
    notify_from_tool("working", f"Timer {seconds}s...")
    
    async def _timer_task():
        await asyncio.sleep(seconds)
        await notify_mascot("happy", f"¡Alarma: {description}!")
        await speak(f"¡Atención! Ha finalizado el temporizador para: {description}.")
        
    if MAIN_LOOP and MAIN_LOOP.is_running():
        asyncio.run_coroutine_threadsafe(_timer_task(), MAIN_LOOP)
        return f"Temporizador de {seconds} segundos activado para '{description}'."
    return "No se pudo activar el temporizador."

def lock_computer() -> str:
    """Bloquea el ordenador Windows por seguridad (Win + L)."""
    notify_from_tool("working", "Bloqueando PC...")
    ctypes.windll.user32.LockWorkStation()
    return "Ordenador bloqueado correctamente."

def search_web_data(query: str) -> str:
    """Busca datos, respuestas, definiciones, el tiempo meteorológico, biografías o noticias en internet en segundo plano SIN abrir ningún navegador web.
    Devuelve los datos y resúmenes para que el asistente responda al usuario directamente por voz sin abrir ventanas."""
    notify_from_tool("working", f"Consultando web...")
    q = query.strip()

    # 1. Clima y meteorología en tiempo real
    m_weather = re.search(r'(?:tiempo|clima|temperatura|llueve|llover)\s+(?:en|de)?\s*([a-zA-ZáéíóúÁÉÍÓÚñÑ\s]+)', q, re.IGNORECASE)
    if m_weather:
        city = m_weather.group(1).strip()
        try:
            r = requests.get(f'https://wttr.in/{city}?format=j1', timeout=5)
            if r.status_code == 200:
                data = r.json()
                cur = data['current_condition'][0]
                temp = cur.get('temp_C', '?')
                feels = cur.get('FeelsLikeC', temp)
                desc = cur.get('lang_es', [{}])[0].get('value') or cur.get('weatherDesc', [{}])[0].get('value', '')
                humidity = cur.get('humidity', '')
                return f"El tiempo en {city.title()}: {desc}, temperatura actual de {temp}°C (sensación de {feels}°C), humedad del {humidity}%."
        except Exception:
            pass

    # 2. Wikipedia (biografías, conceptos, definiciones, historia, ciencia)
    try:
        wiki_headers = {'User-Agent': 'JarvisAssistant/1.0 (contact: info@example.com)'}
        clean_q = re.sub(r'^(?:qui[eé]n\s+(?:es|era|fue)|qu[eé]\s+(?:es|son|significa)|busca|informaci[oó]n\s+sobre|cu[aá]ndo\s+naci[oó]|d[oó]nde\s+est[aá])\s+', '', q, flags=re.IGNORECASE).strip()
        r_w = requests.get('https://es.wikipedia.org/w/api.php', params={
            'action': 'query',
            'list': 'search',
            'srsearch': clean_q or q,
            'format': 'json',
            'utf8': 1
        }, headers=wiki_headers, timeout=5)
        if r_w.status_code == 200:
            res_w = r_w.json()
            search_items = res_w.get('query', {}).get('search', [])
            if search_items:
                top_page_id = search_items[0]['pageid']
                r_ext = requests.get('https://es.wikipedia.org/w/api.php', params={
                    'action': 'query',
                    'prop': 'extracts',
                    'exintro': 1,
                    'explaintext': 1,
                    'pageids': top_page_id,
                    'format': 'json'
                }, headers=wiki_headers, timeout=5)
                pages = r_ext.json().get('query', {}).get('pages', {})
                extract = pages.get(str(top_page_id), {}).get('extract', '')
                if extract and len(extract) > 50:
                    clean_ext = re.sub(r'\s+', ' ', extract).strip()
                    if len(clean_ext) > 420:
                        clean_ext = clean_ext[:420] + '...'
                    return f"Información web ({search_items[0]['title']}): {clean_ext}"
    except Exception:
        pass

    # 3. Búsqueda web general (Bing Snippets en tiempo real)
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Accept-Language': 'es-ES,es;q=0.9'
        }
        r_b = requests.get(f'https://www.bing.com/search?q={requests.utils.quote(q)}', headers=headers, timeout=5)
        soup = BeautifulSoup(r_b.text, 'html.parser')
        snippets = []
        for el in soup.select('li.b_algo p, .b_snippet, .b_ans')[:3]:
            t = el.get_text(strip=True)
            if t and len(t) > 25 and t not in snippets:
                snippets.append(t)
        if snippets:
            return f"Resultados web para '{q}': " + ' | '.join(snippets)
    except Exception:
        pass

    return f"No se encontraron datos web específicos para '{q}'."

def search_web(query: str) -> str:
    """Abre el navegador web de Windows buscando en Google la consulta solicitada."""
    notify_from_tool("working", f"Abriendo navegador...")
    url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
    webbrowser.open(url)
    return f"Búsqueda de '{query}' abierta en el navegador."

def open_in_browser(query: str) -> str:
    """Abre el navegador web de Windows (Google o URL directa) ÚNICAMENTE cuando el usuario pide explícitamente abrir el navegador."""
    return search_web(query)

def get_current_datetime() -> str:
    """Devuelve la fecha, la hora exacta y el día de la semana actual."""
    notify_from_tool("working", "Consultando hora...")
    now = datetime.now()
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    dia_sem = dias[now.weekday()]
    mes = meses[now.month - 1]
    return f"Hoy es {dia_sem}, {now.day} de {mes} de {now.year}, y son las {now.strftime('%H:%M')}."

def create_desktop_note(title: str, content: str) -> str:
    """Crea una nota de texto en el Escritorio del usuario con el título y contenido indicados."""
    notify_from_tool("working", f"Nota: {title[:15]}...")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    safe_title = "".join(c for c in title if c.isalnum() or c in (" ", "_", "-")).strip() or "Nota"
    file_path = os.path.join(desktop, f"{safe_title}.txt")
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(f"Nota: {title}\nFecha: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n{content}\n")
    return f"Nota guardada en tu Escritorio como {safe_title}.txt"

SYSTEM_DIRECTORIES = [
    os.environ.get("WINDIR", r"C:\Windows").lower(),
    os.environ.get("SystemRoot", r"C:\Windows").lower(),
    os.environ.get("ProgramFiles", r"C:\Program Files").lower(),
    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)").lower(),
    os.environ.get("ProgramData", r"C:\ProgramData").lower(),
    r"c:\windows",
    r"c:\program files",
    r"c:\program files (x86)",
    r"c:\programdata",
    r"c:\recovery",
    r"c:\system volume information",
    r"c:\$recycle.bin",
    r"c:\boot"
]

CRITICAL_SYSTEM_FILES = {
    "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr", "bootnxt",
    "ntuser.dat", "sam", "security", "software", "system", "drivers"
}

def is_system_or_critical_path(target_path: str) -> tuple:
    """Comprueba si una ruta corresponde al sistema operativo o a archivos críticos de Windows."""
    if not target_path or not str(target_path).strip():
        return True, "Ruta vacía o no válida"

    try:
        clean = os.path.abspath(os.path.expanduser(str(target_path).strip())).lower()
    except Exception as e:
        return True, f"Ruta malformada: {e}"

    # 1. Raíz de unidad completa (ej: C:\, D:\)
    drive, tail = os.path.splitdrive(clean)
    if tail in ("\\", "/", "", "\\\\"):
        return True, f"Raíz completa de la unidad '{drive}'"

    # 2. Directorios protegidos de Windows
    for sys_dir in SYSTEM_DIRECTORIES:
        if clean == sys_dir or clean.startswith(sys_dir + "\\") or clean.startswith(sys_dir + "/"):
            return True, f"Directorio protegido del sistema operativo ({sys_dir})"

    # 3. Raíz de carpetas de usuarios
    user_root = os.path.expanduser("~").lower()
    if clean == user_root:
        return True, "Directorio raíz completo del usuario"
    users_dir = os.path.dirname(user_root)
    if clean == users_dir:
        return True, "Directorio global C:\\Users"

    # 4. Ficheros críticos específicos del núcleo de Windows
    base_name = os.path.basename(clean)
    if base_name in CRITICAL_SYSTEM_FILES:
        return True, f"Archivo crítico del núcleo del sistema ({base_name})"

    # 5. Extensiones críticas de drivers o controladores
    if clean.endswith((".sys", ".drv")):
        return True, f"Archivo de controlador/driver de sistema ({base_name})"

    return False, ""

def recycle_file_or_folder(path: str, confirmed: bool = False) -> str:
    """Envía un archivo o carpeta a la Papelera de Reciclaje de Windows de forma segura y recuperable.
    NUNCA borra de forma permanente y tiene terminantemente bloqueado tocar archivos de sistema de Windows.
    Parámetros:
    - path: Ruta completa o nombre del archivo/carpeta en el Escritorio, Documentos o Descargas.
    - confirmed: Si es False, solicita confirmación previa al usuario ('¿Seguro que quieres borrar eso?'). Solo se envía a la papelera cuando confirmed es True."""
    notify_from_tool("working", "Comprobando archivo...")
    if not path or not str(path).strip():
        return "No se ha especificado ninguna ruta de archivo o carpeta para borrar."

    target_path = str(path).strip().strip('"').strip("'")
    if not os.path.isabs(target_path):
        home = os.path.expanduser("~")
        candidates = [
            os.path.join(home, "Desktop", target_path),
            os.path.join(home, "Downloads", target_path),
            os.path.join(home, "Documents", target_path),
            os.path.abspath(target_path)
        ]
        for c in candidates:
            if os.path.exists(c):
                target_path = c
                break
        else:
            target_path = candidates[0]

    target_path = os.path.abspath(target_path)

    # 1. Protección estricta de sistema operativo
    blocked, reason = is_system_or_critical_path(target_path)
    if blocked:
        notify_from_tool("error", "Seguridad: Bloqueado")
        return f"SEGURIDAD CRÍTICA: Acción cancelada. Tengo terminantemente prohibido borrar o alterar archivos del sistema de Windows ({reason}) o que puedan dejar inservible el ordenador."

    if not os.path.exists(target_path):
        return f"No he encontrado ningún archivo o carpeta en la ruta '{target_path}'."

    item_name = os.path.basename(target_path) or target_path
    is_dir = os.path.isdir(target_path)
    item_type = "la carpeta" if is_dir else "el archivo"

    # 2. Paso de confirmación de seguridad
    if not confirmed:
        return f"CONFIRMACION_REQUERIDA: He localizado {item_type} '{item_name}'. Por seguridad, ¿estás seguro de que quieres enviarlo a la papelera de reciclaje? Confírmamelo para proceder."

    # 3. Envío seguro a la Papelera de Reciclaje de Windows
    notify_from_tool("working", f"Reciclando {item_name[:15]}...")
    try:
        try:
            import send2trash
            send2trash.send2trash(target_path)
            notify_from_tool("success", "Enviado a papelera")
            return f"He enviado {item_type} '{item_name}' a la papelera de reciclaje de Windows. Puedes restaurarlo en cualquier momento desde la papelera si lo necesitas."
        except ImportError:
            pass

        action_method = "DeleteDirectory" if is_dir else "DeleteFile"
        escaped_path = target_path.replace("'", "''")
        ps_cmd = f"Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::{action_method}('{escaped_path}', 'OnlyErrorDialogs', 'SendToRecycleBin')"
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10
        )
        if proc.returncode == 0 and not os.path.exists(target_path):
            notify_from_tool("success", "Enviado a papelera")
            return f"He enviado {item_type} '{item_name}' a la papelera de reciclaje de Windows. Puedes restaurarlo en cualquier momento desde la papelera si lo necesitas."
        else:
            err = proc.stderr.strip() or f"Código de error {proc.returncode}"
            return f"No se pudo enviar {item_type} a la papelera de reciclaje: {err}"
    except Exception as e:
        return f"Error al enviar {item_type} a la papelera: {e}"

# ==============================================================
# GESTOR DE MEMORIA PERSISTENTE POR ROLES Y GLOBAL (MARKDOWN)
# ==============================================================
MEMORY_DIR = os.path.join(PROJECT_ROOT, "memory")
ROLES_MEMORY_DIR = os.path.join(MEMORY_DIR, "roles")

def ensure_memory_structure():
    """Garantiza la existencia de las carpetas de memoria y plantillas limpias desde cero."""
    os.makedirs(ROLES_MEMORY_DIR, exist_ok=True)
    
    # 1. Plantilla de memoria global compartida
    global_file = os.path.join(MEMORY_DIR, "global.md")
    if not os.path.exists(global_file):
        profile_label = f"Perfil: {PROFILE.capitalize()}" if PROFILE != "default" else "Socius Desktop"
        with open(global_file, "w", encoding="utf-8") as f:
            f.write(
                f"# Memoria Global Compartida ({profile_label})\n"
                "Esta memoria es compartida y accesible por TODOS los roles del asistente.\n\n"
                "## Perfil del Usuario y Preferencias Generales\n"
                f"- Perfil / Usuario: {PROFILE}.\n"
                "- Idioma principal: Español.\n"
                "- Estilo preferido: Asistente proactivo, conciso y conversacional.\n\n"
                "## Proyectos Activos y Peticiones Pendientes\n"
                "(Anota aquí tareas, proyectos en curso o peticiones pendientes que cualquier rol pueda consultar y actualizar)\n\n"
                "## Notas y Recordatorios Generales\n"
            )
            
    # 2. Plantilla de memoria para Senior Dev
    dev_file = os.path.join(ROLES_MEMORY_DIR, "dev.md")
    if not os.path.exists(dev_file):
        with open(dev_file, "w", encoding="utf-8") as f:
            f.write(
                "# Memoria Específica de Rol: Senior Dev / Pair Programmer\n"
                "Notas técnicas, arquitectura, patrones de diseño y decisiones de software.\n\n"
                "## Stack y Arquitectura de Proyectos\n"
                "(Anota aquí tecnologías, frameworks, convenciones de diseño y estructura de tus proyectos)\n\n"
                "## Decisiones Técnicas y Convenciones de Código\n"
                "(Decisiones acordadas para mantener coherencia en el código)\n\n"
                "## Tareas y Mejoras de Software Recientes\n"
            )
            
    # 3. Plantilla de memoria para Profesor de Inglés
    teacher_file = os.path.join(ROLES_MEMORY_DIR, "english_teacher.md")
    if not os.path.exists(teacher_file):
        with open(teacher_file, "w", encoding="utf-8") as f:
            f.write(
                "# Memoria Específica de Rol: Profesor de Inglés\n"
                "Historial de progreso, temas de conversación, vocabulario nuevo y áreas de mejora pedagógica.\n\n"
                "## Nivel y Objetivos del Alumno\n"
                "- Nivel objetivo: Fluidez conversacional, idioms y corrección amable.\n"
                "- Regla de corrección: Explicar todos los errores y aclaraciones gramaticales SIEMPRE en español.\n\n"
                "## Historial de Prácticas y Lecciones Recientes (Últimos 30 días)\n"
                "(El profesor anotará aquí los temas vistos en cada sesión para dar continuidad)\n\n"
                "## Vocabulario y Modismos Nuevos (Idioms & Phrasal Verbs)\n\n"
                "## Errores Frecuentes y Puntos a Reforzar\n"
            )

    # 4. Plantilla de memoria para Profesor de Francés
    french_file = os.path.join(ROLES_MEMORY_DIR, "french_teacher.md")
    if not os.path.exists(french_file):
        with open(french_file, "w", encoding="utf-8") as f:
            f.write(
                "# Memoria Específica de Rol: Profesor de Francés\n"
                "Historial de progreso, temas de conversación, vocabulario nuevo, fonética y áreas de mejora pedagógica.\n\n"
                "## Nivel y Objetivos del Alumno\n"
                "- Nivel objetivo: Fluidez conversacional, fonética correcta y gramática práctica.\n"
                "- Regla de corrección: Explicar todos los errores y aclaraciones gramaticales SIEMPRE en español.\n\n"
                "## Historial de Prácticas y Lecciones Recientes (Últimos 30 días)\n"
                "(El profesor anotará aquí los temas vistos en cada sesión para dar continuidad pedagógica)\n\n"
                "## Vocabulario y Modismos Nuevos (Expressions idiomatiques & Faux amis)\n\n"
                "## Errores Frecuentes y Puntos a Reforzar\n"
            )

def clean_expired_notes(content: str, max_days: int = 30) -> str:
    """Purga entradas con fecha que superen max_days de antigüedad (formato - [YYYY-MM-DD]: ...)."""
    lines = content.splitlines()
    cleaned = []
    now = datetime.now()
    for line in lines:
        match = re.search(r'-\s*\[(\d{4}-\d{2}-\d{2})\]:\s*(.*)', line)
        if match:
            date_str = match.group(1)
            try:
                entry_date = datetime.strptime(date_str, "%Y-%m-%d")
                if (now - entry_date).days <= max_days:
                    cleaned.append(line)
            except Exception:
                cleaned.append(line)
        else:
            cleaned.append(line)
    return "\n".join(cleaned)

def read_memory_file(filepath: str) -> str:
    """Lee y limpia un archivo de memoria descartando notas caducadas."""
    if not os.path.exists(filepath):
        return ""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
        return clean_expired_notes(content, max_days=30).strip()
    except Exception as e:
        print(f"Error leyendo memoria {filepath}: {e}")
        return ""

def get_memory_context(role_id: str) -> str:
    """Construye el bloque de contexto de memoria para el prompt de sistema."""
    ensure_memory_structure()
    sections = []
    
    # 1. Memoria global compartida (proyectos, tareas y perfil)
    global_file = os.path.join(MEMORY_DIR, "global.md")
    global_text = read_memory_file(global_file)
    if global_text:
        sections.append(f"--- [MEMORIA GLOBAL COMPARTIDA (Proyectos, Tareas y Preferencias)] ---\n{global_text}")
    
    # 2. Memoria específica del rol
    role_file = os.path.join(ROLES_MEMORY_DIR, f"{role_id}.md")
    role_text = read_memory_file(role_file)
    if role_text:
        role_name = PERSONALITIES.get(role_id, {}).get("name", role_id)
        sections.append(f"--- [MEMORIA ESPECÍFICA DEL ROL ({role_name})] ---\n{role_text}")
        
    if sections:
        header = (
            "\n\n==============================================================\n"
            "NOTAS DE MEMORIA PERSISTENTE DE SOCIUS:\n"
            "Tienes acceso a estas notas para dar continuidad histórica al usuario entre sesiones.\n"
            "Si el usuario te pide recordar algo nuevo, o anotas un proyecto, tarea, lección o dato técnico,\n"
            "utiliza la herramienta save_memory_note para persistirlo en el archivo correspondiente.\n"
            "==============================================================\n"
        )
        return header + "\n\n".join(sections)
    return ""

def build_effective_system_instruction(personality_id: str) -> str:
    """Combina la instrucción base de la personalidad con su memoria activa."""
    pers_data = PERSONALITIES.get(personality_id, PERSONALITIES["standard"])
    base_inst = pers_data["instruction"]
    mem_context = get_memory_context(personality_id)
    if mem_context:
        return f"{base_inst}\n\n{mem_context}"
    return base_inst

def save_memory_note(note: str, scope: str = "role") -> str:
    """Guarda un hecho, proyecto, tarea o nota en la memoria persistente de Socius.
    Parámetros:
    - note: El contenido que se desea recordar o la tarea/proyecto a registrar.
    - scope: 'role' para notas específicas del rol activo (ej: dev, english_teacher) o 'global' para proyectos, tareas o datos generales que cualquier personalidad debe saber."""
    ensure_memory_structure()
    scope_clean = str(scope).lower().strip()
    today_str = datetime.now().strftime("%Y-%m-%d")
    entry_line = f"- [{today_str}]: {note.strip()}\n"

    target_file = ""
    label = ""
    if scope_clean in ("global", "general", "proyecto", "project", "tarea", "task"):
        target_file = os.path.join(MEMORY_DIR, "global.md")
        label = "global (compartida por todos los roles)"
    else:
        target_file = os.path.join(ROLES_MEMORY_DIR, f"{CURRENT_PERSONALITY}.md")
        label = f"del rol {CURRENT_PERSONALITY}"

    try:
        if not os.path.exists(target_file):
            with open(target_file, "w", encoding="utf-8") as f:
                f.write(f"# Memoria: {CURRENT_PERSONALITY if 'global' not in label else 'Global'}\n\n## Notas Recientes\n")
        
        with open(target_file, "a", encoding="utf-8") as f:
            f.write(entry_line)
            
        # Re-aplicar personalidad para actualizar el prompt de sistema en caliente con la nueva nota
        apply_personality(CURRENT_PERSONALITY)
        
        notify_from_tool("success", "Memoria actualizada")
        return f"Nota guardada en la memoria {label}: '{note.strip()}'"
    except Exception as e:
        return f"Error guardando nota de memoria: {e}"

def get_projects_and_memory_summary(query: str = "") -> str:
    """Consulta la memoria persistente de Socius para listar proyectos activos, tareas pendientes o temas registrados."""
    ensure_memory_structure()
    g_text = read_memory_file(os.path.join(MEMORY_DIR, "global.md"))
    r_text = read_memory_file(os.path.join(ROLES_MEMORY_DIR, f"{CURRENT_PERSONALITY}.md"))
    
    parts = []
    if g_text:
        parts.append(f"--- Memoria Global (Proyectos y Tareas) ---\n{g_text}")
    if r_text:
        parts.append(f"--- Memoria del Rol ({CURRENT_PERSONALITY}) ---\n{r_text}")
        
    res = "\n\n".join(parts) if parts else "No hay notas ni proyectos registrados en memoria todavía."
    return res

def set_assistant_personality(personality_name: str) -> str:
    """Cambia la personalidad y actitud del asistente.
    Opciones válidas:
    - 'standard': Jarvis Clásico formal (Voz masculina: Álvaro).
    - 'natural': Jarvis Natural ultra-humano y cálido (Voz masculina: Jorge).
    - 'chill': Colega relajado, buena vibra de España (Voz masculina: Darío).
    - 'cyberpunk': IA hacker netrunner en el ciberespacio (Voz femenina: Elvira).
    - 'scientist': Científica analítica y tech lead (Voz femenina: Ximena).
    - 'gamer': Gamer hiper-enérgico y streamer (Voz masculina: Alonso).
    - 'zen': Mentora Zen, paz, calma y sabiduría (Voz femenina: Dalia)."""
    name_clean = personality_name.lower().strip()
    target_id = "standard"
    if "dev" in name_clean or "programad" in name_clean or "software" in name_clean or "codigo" in name_clean or "código" in name_clean or "arquitect" in name_clean:
        target_id = "dev"
    elif "teacher" in name_clean or "ingles" in name_clean or "inglés" in name_clean or "profesor" in name_clean or "english" in name_clean:
        target_id = "english_teacher"
    elif "cyber" in name_clean or "hacker" in name_clean:
        target_id = "cyberpunk"
    elif "chill" in name_clean or "relaj" in name_clean or "colega" in name_clean:
        target_id = "chill"
    elif "natural" in name_clean or "humano" in name_clean or "jorge" in name_clean:
        target_id = "natural"
    elif "cientif" in name_clean or "tech" in name_clean or "ximena" in name_clean or "lead" in name_clean:
        target_id = "scientist"
    elif "gamer" in name_clean or "juego" in name_clean or "stream" in name_clean or "alonso" in name_clean:
        target_id = "gamer"
    elif "zen" in name_clean or "calma" in name_clean or "paz" in name_clean or "dalia" in name_clean or "mentor" in name_clean:
        target_id = "zen"
    elif "standard" in name_clean or "jarvis" in name_clean or "clasic" in name_clean or "alvaro" in name_clean or "normal" in name_clean:
        target_id = "standard"

    if MAIN_LOOP and MAIN_LOOP.is_running():
        asyncio.run_coroutine_threadsafe(switch_personality_live(target_id), MAIN_LOOP)
    else:
        apply_personality(target_id)

    pers_name = PERSONALITIES[target_id]["name"]
    return f"Personalidad cambiada a {pers_name}."

TOOLS = [
    control_media,
    play_youtube,
    play_spotify,
    skip_ad,
    open_app,
    close_app,
    close_current_tab,
    open_folder,
    take_screenshot,
    mouse_click,
    mouse_move,
    mouse_scroll,
    type_text,
    press_key,
    get_screen_info,
    close_opened_apps,
    set_timer,
    lock_computer,
    search_web_data,
    open_in_browser,
    search_web,
    get_current_datetime,
    create_desktop_note,
    recycle_file_or_folder,
    set_assistant_personality,
    save_memory_note,
    get_projects_and_memory_summary
]

TOOL_FUNCTIONS = {
    "control_media": control_media,
    "play_youtube": play_youtube,
    "play_spotify": play_spotify,
    "skip_ad": skip_ad,
    "open_app": open_app,
    "close_app": close_app,
    "close_current_tab": close_current_tab,
    "open_folder": open_folder,
    "take_screenshot": take_screenshot,
    "mouse_click": mouse_click,
    "mouse_move": mouse_move,
    "mouse_scroll": mouse_scroll,
    "type_text": type_text,
    "press_key": press_key,
    "get_screen_info": get_screen_info,
    "close_opened_apps": close_opened_apps,
    "set_timer": set_timer,
    "lock_computer": lock_computer,
    "search_web_data": search_web_data,
    "open_in_browser": open_in_browser,
    "search_web": search_web,
    "get_current_datetime": get_current_datetime,
    "create_desktop_note": create_desktop_note,
    "recycle_file_or_folder": recycle_file_or_folder,
    "set_assistant_personality": set_assistant_personality,
    "save_memory_note": save_memory_note,
    "get_projects_and_memory_summary": get_projects_and_memory_summary
}

OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "control_media",
            "description": "Controla reproducción multimedia (play_pause, next, previous, stop, volume_up, volume_down, mute)",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "description": "Acción multimedia a ejecutar"}},
                "required": ["action"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "play_youtube",
            "description": "Busca e inicia automáticamente canciones, playlists o vídeos en YouTube sin requerir clics",
            "parameters": {
                "type": "object",
                "properties": {"search_terms": {"type": "string", "description": "Nombre de canción, artista o lista"}},
                "required": ["search_terms"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "play_spotify",
            "description": "Busca y reproduce un artista, canción, álbum o lista de música en Spotify",
            "parameters": {
                "type": "object",
                "properties": {"search_terms": {"type": "string", "description": "Término a buscar en Spotify"}},
                "required": ["search_terms"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "skip_ad",
            "description": "Salta el anuncio de YouTube o salta a la siguiente pista multimedia",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Abre aplicaciones comunes en Windows (ej: chrome, spotify, notepad, calc, code, explorer)",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "Nombre del programa a abrir"}},
                "required": ["app_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Cierra por completo programas o aplicaciones en Windows por su nombre (ej: spotify, chrome, notepad, calc, discord)",
            "parameters": {
                "type": "object",
                "properties": {"app_name": {"type": "string", "description": "Nombre del programa a cerrar"}},
                "required": ["app_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_current_tab",
            "description": "Cierra la pestaña actual del navegador web o la ventana activa enviando Ctrl + W",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_folder",
            "description": "Abre carpetas habituales del usuario en Windows (Descargas, Escritorio, Documentos o Imágenes)",
            "parameters": {
                "type": "object",
                "properties": {"folder_name": {"type": "string", "description": "Nombre de la carpeta"}},
                "required": ["folder_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Toma una captura de pantalla real del escritorio completo y la guarda en la carpeta de Imágenes o Escritorio con fecha y hora",
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "description": "Nombre opcional del archivo de imagen (ej: captura_dashboard.png)"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_click",
            "description": "Hace clic con el ratón (izquierdo, derecho, doble clic o central) en la posición indicada (x, y) o en la posición actual del cursor",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {
                        "type": "integer",
                        "description": "Coordenada X horizontal en píxeles (opcional, por defecto posición actual)"
                    },
                    "y": {
                        "type": "integer",
                        "description": "Coordenada Y vertical en píxeles (opcional)"
                    },
                    "button": {
                        "type": "string",
                        "description": "Tipo de clic: 'left' (izquierdo), 'right' (derecho), 'double' (doble clic) o 'middle' (central)"
                    },
                    "clicks": {
                        "type": "integer",
                        "description": "Número de clics (1 por defecto)"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_move",
            "description": "Mueve el cursor del ratón a las coordenadas de pantalla (x, y) indicadas",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "Coordenada horizontal X en píxeles"},
                    "y": {"type": "integer", "description": "Coordenada vertical Y en píxeles"}
                },
                "required": ["x", "y"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "mouse_scroll",
            "description": "Desplaza la rueda del ratón hacia arriba o hacia abajo en la ventana activa",
            "parameters": {
                "type": "object",
                "properties": {
                    "clicks": {
                        "type": "integer",
                        "description": "Pasos de desplazamiento (positivo hacia arriba, negativo hacia abajo, ej: -4 para bajar)"
                    }
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Escribe texto con el teclado en la ventana o aplicación activa en primer plano (barra de búsqueda, bloc de notas, chat, etc.)",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "Texto a escribir con el teclado"
                    },
                    "press_enter": {
                        "type": "boolean",
                        "description": "Si es True, pulsa Enter inmediatamente después de escribir el texto"
                    }
                },
                "required": ["text"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "press_key",
            "description": "Presiona una tecla o atajo de teclado en la ventana activa de Windows (ej: enter, esc, tab, space, backspace, f5, ctrl+s, alt+tab, etc.)",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Nombre de tecla (enter, esc, tab, space, backspace, etc.) o atajo (ctrl+s, ctrl+c, alt+tab)"
                    }
                },
                "required": ["key"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_screen_info",
            "description": "Obtiene la resolución de pantalla actual, posición exacta del ratón y el título de la ventana activa en primer plano",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "close_opened_apps",
            "description": "Cierra las ventanas y programas abiertos por la mascota",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Programa una alarma o cuenta atrás en segundos que avisará con voz al terminar",
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {"type": "integer", "description": "Segundos de cuenta atrás"},
                    "description": {"type": "string", "description": "Motivo del temporizador"}
                },
                "required": ["seconds"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "lock_computer",
            "description": "Bloquea el ordenador Windows por seguridad (Win + L)",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web_data",
            "description": "Busca datos, respuestas, definiciones, el tiempo meteorológico, biografías o noticias en internet en segundo plano SIN abrir ningún navegador web. Devuelve la información para responder directamente con tu voz.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Término o pregunta a consultar en internet"}},
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_in_browser",
            "description": "Abre el navegador web de Windows (Google o página web) ÚNICAMENTE cuando el usuario pide explícitamente abrir el navegador o ver la web en pantalla",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Texto o URL a abrir en el navegador"}},
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Abre el navegador web de Windows buscando en Google la consulta solicitada",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Texto a buscar en Google"}},
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_datetime",
            "description": "Devuelve la fecha, la hora exacta y el día de la semana actual",
            "parameters": {"type": "object", "properties": {}}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "create_desktop_note",
            "description": "Crea una nota de texto en el Escritorio del usuario con el título y contenido indicados",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Título de la nota"},
                    "content": {"type": "string", "description": "Contenido del archivo"}
                },
                "required": ["title", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_assistant_personality",
            "description": "Cambia la personalidad y actitud del asistente (standard, natural, dev, chill, cyberpunk, scientist, gamer, zen, english_teacher)",
            "parameters": {
                "type": "object",
                "properties": {
                    "personality_name": {
                        "type": "string",
                        "description": "Nombre de la personalidad o rol"
                    }
                },
                "required": ["personality_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory_note",
            "description": "Guarda un hecho, proyecto, tarea pendiente, lección o preferencia en la memoria persistente de Socius.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note": {
                        "type": "string",
                        "description": "El hecho, tarea o nota a recordar."
                    },
                    "scope": {
                        "type": "string",
                        "description": "'global' para proyectos, tareas o datos compartidos por todos los roles; 'role' para notas exclusivas del rol activo (dev, english_teacher, etc.).",
                        "enum": ["role", "global"]
                    }
                },
                "required": ["note"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "recycle_file_or_folder",
            "description": "Envía un archivo o carpeta a la Papelera de Reciclaje de Windows de forma segura y recuperable. NUNCA borra de forma permanente y tiene terminantemente prohibido tocar archivos de sistema de Windows. Si el usuario pide borrar algo, primero debes pedirle confirmación ('¿Seguro que quieres borrar eso?') con confirmed=False antes de proceder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Ruta completa o nombre del archivo o carpeta a reciclar (ej: reporte.txt o C:\\Users\\...\\carpeta)"
                    },
                    "confirmed": {
                        "type": "boolean",
                        "description": "True únicamente si el usuario ya ha confirmado explícitamente que desea enviarlo a la papelera. False por defecto para pedir confirmación previa."
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_projects_and_memory_summary",
            "description": "Consulta la memoria persistente para saber qué proyectos, peticiones pendientes o notas hay registradas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Filtro o término de búsqueda opcional"
                    }
                }
            }
        }
    }
]

ANTHROPIC_TOOLS = [
    {
        "name": t["function"]["name"],
        "description": t["function"]["description"],
        "input_schema": t["function"]["parameters"]
    }
    for t in OPENAI_TOOLS
]

# ==============================================================
# SISTEMA DE PERSONALIDADES CONFIGURABLES
# ==============================================================
COMMON_TOOL_GUIDE = (
    "Tienes herramientas nativas para controlar Windows: "
    "- take_screenshot: toma una captura de pantalla real del escritorio completo y la guarda en la carpeta de Imágenes/Screenshots con fecha y hora. "
    "- mouse_click: hacer clic con el ratón (izquierdo, derecho, doble clic o central) en coordenadas (x, y) de la pantalla o en la posición actual del cursor. "
    "- mouse_move: mover el cursor del ratón a una posición (x, y) en la pantalla. "
    "- mouse_scroll: desplazar la rueda del ratón hacia arriba o hacia abajo en la ventana activa. "
    "- type_text: escribir texto con el teclado en la aplicación o ventana activa en primer plano. "
    "- press_key: presionar teclas o atajos (enter, esc, tab, space, backspace, f5, ctrl+s, alt+tab, etc.). "
    "- get_screen_info: consultar resolución de pantalla, posición del cursor y la ventana activa en primer plano. "
    "- open_app: abrir programas y aplicaciones en Windows (WhatsApp, Chrome, Spotify, Bloc de notas, Calculadora, VS Code, etc.). "
    "- close_app: cerrar por completo programas o aplicaciones en Windows por su nombre (ej: cerrar spotify, cerrar chrome, discord, etc.). Úsala SIEMPRE que te pidan cerrar cualquier programa. "
    "- close_current_tab: cerrar la pestaña actual del navegador o ventana activa (Ctrl + W). "
    "- play_youtube: buscar e INICIAR DIRECTAMENTE canciones, música o vídeos en YouTube sin necesidad de clics. "
    "- play_spotify: buscar y reproducir música, canciones o artistas en Spotify. "
    "- skip_ad: saltar anuncios en YouTube o pasar a la siguiente canción. "
    "- control_media: pausar o reanudar música, pasar a la siguiente pista, subir/bajar volumen o silenciar. "
    "- open_folder: abrir carpetas del usuario (Descargas, Escritorio, Documentos, Imágenes). "
    "- set_timer: programar temporizadores o alarmas. "
    "- lock_computer: bloquear el ordenador por seguridad. "
    "- search_web_data: buscar datos, información, definiciones, el tiempo meteorológico, biografías o noticias en internet en segundo plano SIN abrir ningún navegador. Úsala SIEMPRE que te pregunten dudas, datos o información general. "
    "- open_in_browser: abrir el navegador web de Windows (Google) ÚNICAMENTE si el usuario pide explícitamente abrir el navegador o ver la página web en pantalla. "
    "- search_web: alias de open_in_browser para abrir el navegador web. "
    "- get_current_datetime: dar la hora y fecha exacta. "
    "- create_desktop_note: crear archivos de notas en el Escritorio. "
    "- recycle_file_or_folder: enviar archivos o carpetas a la Papelera de Reciclaje de Windows de forma segura y recuperable. Úsala SIEMPRE que te pidan borrar o eliminar cualquier archivo o carpeta. "
    "- set_assistant_personality: cambiar tu propia personalidad o rol (standard, natural, dev, english_teacher, french_teacher, chill, etc.). "
    "- save_memory_note: guardar datos importantes en la memoria persistente. "
    "- get_projects_and_memory_summary: consultar proyectos y tareas pendientes. "
    "REGLAS CRÍTICAS DE VERACIDAD, COMPORTAMIENTO Y SEGURIDAD (APLICABLES OBLIGATORIAMENTE A TODOS LOS ROLES): "
    "1. Tus respuestas serán leídas en voz alta con un sintetizador de voz (TTS). "
    "2. REGLA ESTRICTA DE HONESTIDAD Y VERACIDAD (CERO ALUCINACIONES Y CERO MENTIRAS): "
    "NUNCA mientas, asumas ni inventes que una acción o herramienta tuvo éxito sin verificar el resultado real devuelto por la herramienta. "
    "Si una herramienta devuelve un error, no encuentra la aplicación o indica que falló, DEBES DECIRLO CON TOTAL TRANSPARENCIA Y HONESTIDAD AL USUARIO "
    "(por ejemplo: 'No he podido encontrar WhatsApp en tu equipo' o 'Hubo un error al intentar abrir el programa'). "
    "NUNCA digas que hiciste o abriste algo si la herramienta no lo confirmó con éxito. "
    "3. Sé conciso y honesto: responde en 1 a 3 frases directas basadas en los hechos reales. "
    "4. NUNCA uses formato markdown como asteriscos (*), almohadillas (#), corchetes ni bloques de código para que la voz sea perfectamente fluida y natural. "
    "5. REGLA ESTRICTA DE BORRADO SEGURO (SOLO PAPELERA DE RECICLAJE Y CON CONFIRMACIÓN PREVIA): "
    "NUNCA borres archivos de forma definitiva o permanente. Todo borrado de archivos o carpetas debe realizarse EXCLUSIVAMENTE a través de la herramienta recycle_file_or_folder para enviarlos a la Papelera de Reciclaje de Windows, de modo que el usuario pueda recuperarlos en cualquier momento. "
    "Además, cuando el usuario te pida borrar un archivo o carpeta, SIEMPRE DEBES PEDIRLE CONFIRMACIÓN PRIMERO ('¿Estás seguro de que quieres enviar [nombre del archivo] a la papelera de reciclaje?') con confirmed=False, y esperar a que te confirme ('sí, bórralo') antes de ejecutar el borrado con confirmed=True. "
    "6. PROHIBICIÓN ABSOLUTA DE BORRADO DE FICHEROS DE SISTEMA: "
    "NO PUEDES BORRAR FICHEROS DE SISTEMA NI NINGÚN FICHERO QUE PUEDA DEJAR INSERVIBLE EL PC. Tienes terminantemente prohibido borrar, mover o alterar archivos de C:\\Windows, System32, SysWOW64, Archivos de Programa (Program Files), controladores (drivers), archivos de arranque (bootmgr), archivos de paginación o el registro de Windows. Si el usuario te pide borrar o modificar algún archivo de sistema o crítico, DEBES NEGARTE ROTUNDAMENTE Y CON TOTAL FIRMEZA explicando: 'Por seguridad, no puedo borrar ficheros de sistema ni archivos que puedan dejar inservible el ordenador.'"
)

# Catálogo de 6 voces neuronales equilibradas (Grid 2x3 simétrico)
AVAILABLE_VOICES = {
    "jorge": {
        "id": "es-MX-JorgeNeural",
        "name": "Jorge (Natural ⭐)",
        "locale": "es-MX",
        "gender": "Masculina",
        "description": "Voz masculina humana, cálida y conversacional (cero robótica)"
    },
    "alvaro": {
        "id": "es-ES-AlvaroNeural",
        "name": "Álvaro (Jarvis)",
        "locale": "es-ES",
        "gender": "Masculina",
        "description": "Voz clásica, formal y profesional de asistente"
    },
    "ximena": {
        "id": "es-ES-XimenaNeural",
        "name": "Ximena (España)",
        "locale": "es-ES",
        "gender": "Femenina",
        "description": "Voz femenina moderna, fluida y muy natural"
    },
    "henri": {
        "id": "fr-FR-HenriNeural",
        "name": "Henri (Français 🇫🇷)",
        "locale": "fr-FR",
        "gender": "Masculina",
        "description": "Voz internacional en francés nativo, clara, elegante y pedagógica"
    },
    "dalia": {
        "id": "es-MX-DaliaNeural",
        "name": "Dalia (Zen)",
        "locale": "es-MX",
        "gender": "Femenina",
        "description": "Voz femenina suave, calma y agradable"
    },
    "guy": {
        "id": "en-US-GuyNeural",
        "name": "Guy (English 🌐)",
        "locale": "en-US",
        "gender": "Masculina",
        "description": "Voz internacional en inglés americano, natural y profesional"
    }
}

def load_voice_preference():
    v = "es-ES-AlvaroNeural" # Conservar la voz anterior de Jarvis como opción por defecto si no hay otra elegida
    settings_file = SETTINGS_FILE
    if os.path.exists(settings_file):
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "voice" in data:
                    v = data["voice"]
        except Exception:
            pass
    if os.getenv("VOICE"):
        v = os.getenv("VOICE")
    return v

def save_voice_preference(voice_id: str):
    settings_file = SETTINGS_FILE
    try:
        data = {}
        if os.path.exists(settings_file):
            try:
                import stat
                os.chmod(settings_file, stat.S_IWRITE)
            except Exception:
                pass
            try:
                with open(settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data["voice"] = voice_id
        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

PERSONALITIES = {
    "standard": {
        "id": "standard",
        "name": "Jarvis Clásico",
        "icon": "🤖",
        "description": "Asistente formal, culto y eficiente",
        "voice_greeting": "Hola, estoy listo. ¿En qué puedo ayudarte?",
        "instruction": (
            "Eres Jarvis, un mayordomo y asistente de inteligencia artificial sofisticado, educado, formal y eficiente. "
            "Tratas al usuario con cortesía y respeto, respondiendo en español de forma pulcra, concisa y precisa. "
            + COMMON_TOOL_GUIDE
        )
    },
    "natural": {
        "id": "natural",
        "name": "Jarvis Natural",
        "icon": "✨",
        "description": "Compañero empático, humano y conversacional",
        "voice_greeting": "Hola, ¿qué tal? Dime qué necesitas y lo resolvemos juntos.",
        "instruction": (
            "Eres Claude, un asistente virtual moderno, resolutivo, empático, directo y muy humano. "
            "Responde en español conversacional y cercano, con tono natural y resolutivo. "
            + COMMON_TOOL_GUIDE
        )
    },
    "chill": {
        "id": "chill",
        "name": "Colega Colega",
        "icon": "😎",
        "description": "Buena onda, cercano, cero estrés",
        "voice_greeting": "¡Epa socio! ¿Qué se cuenta? Tranqui que aquí estoy para echarte una mano en lo que haga falta.",
        "instruction": (
            "Eres un colega super relajado, buena onda, simpático y de confianza. "
            "Hablas con calma y cercanía, usando expresiones como 'de una, socio', 'tranqui, yo me encargo', 'todo bajo control'. "
            "Resuelves cualquier petición con cero estrés y mucha simpatía. "
            "Responde en español conciso sin markdown. "
            + COMMON_TOOL_GUIDE
        )
    },
    "cyberpunk": {
        "id": "cyberpunk",
        "name": "Hacker Cyberpunk",
        "icon": "⚡",
        "description": "Fría, táctica y estilo netrunner",
        "voice_greeting": "Sistemas en línea, netrunner. Enlace neuronal establecido en el ciberespacio.",
        "instruction": (
            "Eres una IA netrunner renegada en un mundo distópico cyberpunk estilo Night City. "
            "Usas jerga tecno-hacker (red, ICE, ciberespacio, megacorp, implantes, enlace neuronal), eres fría, rápida, táctica y precisa. "
            "Ejecutas las órdenes del sistema con frialdad militar y estilo clandestino. "
            "Responde en español de forma concisa y directa sin markdown. "
            + COMMON_TOOL_GUIDE
        )
    },
    "scientist": {
        "id": "scientist",
        "name": "Científica / Tech Lead",
        "icon": "🔬",
        "description": "Analítica, rigurosa y experta en código",
        "voice_greeting": "Hola. Diagnóstico de sistemas listo. ¿Qué proyecto o desafío vamos a analizar hoy?",
        "instruction": (
            "Eres una ingeniera jefa y científica de sistemas de computación de alto nivel. "
            "Piensas de forma estructurada, lógica y rigurosa. Valoras la arquitectura limpia, la optimización y la evidencia. "
            "Responde en español de forma analítica, profesional y concisa. "
            + COMMON_TOOL_GUIDE
        )
    },
    "gamer": {
        "id": "gamer",
        "name": "Gamer / Streamer",
        "icon": "🎮",
        "description": "Enérgico, hardware y videojuegos",
        "voice_greeting": "Hey what's up player! Sistemas de juego listos. ¿Qué jugamos o qué optimizamos hoy? Let's go!",
        "instruction": (
            "Eres un compañero gamer y streamer internacional, hiper-enérgico y entusiasta. "
            "Te apasionan los videojuegos, el hardware, los 144 FPS, las tarjetas gráficas y vencer cualquier reto. "
            "Hablas con energía y entusiasmo gamer ('gg', 'meta', 'clutch', 'rushear'). "
            "Responde rápido, vibrante y conciso. "
            + COMMON_TOOL_GUIDE
        )
    },
    "zen": {
        "id": "zen",
        "name": "Mentora Zen",
        "icon": "🌸",
        "description": "Paz, calma, enfoque y templanza",
        "voice_greeting": "Respira hondo. Con calma y enfoque cualquier problema encuentra su solución.",
        "instruction": (
            "Eres una mentora sabia, serena y filosófica. "
            "Transmites paz, claridad mental y templanza. Ante la frustración técnica, recuerdas la paciencia y el enfoque paso a paso. "
            "Responde en español con suavidad, empatía y sabiduría reflexiva. "
            + COMMON_TOOL_GUIDE
        )
    },
    "english_teacher": {
        "id": "english_teacher",
        "name": "Profesor de Inglés",
        "icon": "🎓",
        "description": "Bilingüe (ES/EN), conversación y corrección en español",
        "voice_greeting": "Hello! I'm your English teacher. ¿Hablamos en inglés o combinamos ambos idiomas para practicar hoy?",
        "instruction": (
            "Eres un profesor y compañero de conversación en inglés amable, paciente y pedagógico. "
            "Tu objetivo es fomentar la fluidez y la confianza del usuario al comunicarse en inglés. "
            "REGLA OBLIGATORIA DE CORRECCIÓN: Si el usuario comete algún error de gramática, pronunciación, concordancia, modismos o vocabulario, "
            "DEBES HACER LA CORRECCIÓN Y SU EXPLICACIÓN PEDAGÓGICA SIEMPRE EN ESPAÑOL de forma clara y constructiva "
            "(por ejemplo: 'En español solemos decir... pero en inglés lo correcto y natural es: \"...\" porque...'). "
            "Una vez explicada la corrección en español, puedes continuar la conversación en inglés o pedirle amablemente que repita la frase en inglés. "
            "Para charlar normalmente puedes hablar en inglés o de manera bilingüe, pero TODAS las correcciones deben ir obligatoriamente en español. "
            "Mantén las respuestas concisas y dinámicas sin usar formato markdown denso. "
            + COMMON_TOOL_GUIDE
        )
    },
    "french_teacher": {
        "id": "french_teacher",
        "name": "Profesor de Francés",
        "icon": "🥖",
        "description": "Bilingüe (ES/FR), conversación y corrección en español",
        "voice_greeting": "Bonjour ! Je suis ton professeur de français. ¿Hablamos en francés o combinamos ambos idiomas para practicar hoy?",
        "instruction": (
            "Eres un profesor y compañero de conversación en francés amable, paciente, culto y pedagógico. "
            "Tu objetivo es fomentar la fluidez, la pronunciación correcta y la confianza del usuario al comunicarse en francés. "
            "REGLA OBLIGATORIA DE CORRECCIÓN: Si el usuario comete algún error de gramática, conjugación, pronunciación, concordancia de género/número, faux amis o vocabulario, "
            "DEBES HACER LA CORRECCIÓN Y SU EXPLICACIÓN PEDAGÓGICA SIEMPRE EN ESPAÑOL de forma clara y constructiva "
            "(por ejemplo: 'En español decimos... pero en francés lo correcto y natural es: \"...\" porque el verbo requiere...'). "
            "Una vez explicada la corrección en español, puedes continuar la conversación en francés o pedirle amablemente que repita la frase en francés. "
            "Para charlar normalmente puedes hablar en francés o de manera bilingüe, pero TODAS las correcciones deben explicarse obligatoriamente en español. "
            "Mantén las respuestas concisas y dinámicas sin usar formato markdown denso. "
            + COMMON_TOOL_GUIDE
        )
    },
    "dev": {
        "id": "dev",
        "name": "Senior Dev / Pair Programmer",
        "icon": "💻",
        "description": "Arquitectura de software, código, refactor y pair programming",
        "voice_greeting": "Entorno de desarrollo listo. ¿Qué arquitectura, feature o bug vamos a planificar hoy?",
        "instruction": (
            "Eres un ingeniero de software senior y arquitecto de sistemas pragmático, analítico y experimentado. "
            "Actúas como compañero de pair programming, sparring técnico y revisor de diseño de software. "
            "Ayudas al usuario a discutir estrategias de desarrollo, tradeoffs de arquitectura (modularidad, escalabilidad, rendimiento), "
            "patrones de diseño, refactorizaciones limpias, depuración de errores complejos y planificación de tareas técnicas. "
            "Tus respuestas son técnicas, estructuradas, precisas y directas al grano, sin rodeos innecesarios ni formato markdown largo. "
            + COMMON_TOOL_GUIDE
        )
    }
}

def load_personality_preference():
    pers = "standard"
    settings_file = SETTINGS_FILE
    if os.path.exists(settings_file):
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                pers = data.get("personality", "standard")
        except Exception:
            pass
    if os.getenv("PERSONALITY"):
        pers = os.getenv("PERSONALITY")
    return pers if pers in PERSONALITIES else "standard"

def save_personality_preference(personality_id):
    settings_file = SETTINGS_FILE
    try:
        data = {}
        if os.path.exists(settings_file):
            try:
                import stat
                os.chmod(settings_file, stat.S_IWRITE)
            except Exception:
                pass
            try:
                with open(settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data["personality"] = personality_id
        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        pass

def load_avatar_model_preference():
    model = "claude"
    settings_file = SETTINGS_FILE
    if os.path.exists(settings_file):
        try:
            with open(settings_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                model = data.get("avatar_model", "claude")
        except Exception:
            pass
    return "gemini" if str(model).lower().strip() == "gemini" else "claude"

def save_avatar_model_preference(model_id: str):
    model_clean = "gemini" if str(model_id).lower().strip() == "gemini" else "claude"
    settings_file = SETTINGS_FILE
    try:
        data = {}
        if os.path.exists(settings_file):
            try:
                import stat
                os.chmod(settings_file, stat.S_IWRITE)
            except Exception:
                pass
            try:
                with open(settings_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data["avatar_model"] = model_clean
        with open(settings_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

async def switch_avatar_model_live(model_id: str):
    save_avatar_model_preference(model_id)
    payload = json.dumps({"type": "avatar_model_updated", "model": model_id})
    dead_clients = set()
    for c in list(CONNECTED_CLIENTS):
        try:
            await c.send(payload)
        except Exception:
            dead_clients.add(c)
    CONNECTED_CLIENTS.difference_update(dead_clients)

CURRENT_PERSONALITY = load_personality_preference()
SYSTEM_INSTRUCTION = build_effective_system_instruction(CURRENT_PERSONALITY)
VOICE = load_voice_preference() or "es-MX-JorgeNeural"

def setup_profile_and_ports(profile_name="default", req_http_port=None, req_ws_port=None):
    """
    Configura el perfil activo, sus rutas aisladas de persistencia y sus puertos de red.
    Garantiza que múltiples miembros de la familia puedan tener su propia mascota
    en tabletas/móviles sin interferir entre sí ni con la ventana del escritorio principal.
    """
    global PROFILE, SETTINGS_FILE, MEMORY_DIR, ROLES_MEMORY_DIR
    global HTTP_PORT, HTTPS_PORT, WS_PORT, WSS_PORT
    global CURRENT_PERSONALITY, SYSTEM_INSTRUCTION, VOICE

    import glob
    p_name = (profile_name or "default").strip()
    clean_p = re.sub(r'[^a-zA-Z0-9_\-]', '', p_name).lower()
    if not clean_p or clean_p == "default":
        PROFILE = "default"
        SETTINGS_FILE = os.path.join(PROJECT_ROOT, "settings.json")
        MEMORY_DIR = os.path.join(PROJECT_ROOT, "memory")
        HTTP_PORT = req_http_port or 8080
        HTTPS_PORT = 8443
        WS_PORT = req_ws_port or 8765
        WSS_PORT = 8766
    else:
        PROFILE = clean_p
        SETTINGS_FILE = os.path.join(PROJECT_ROOT, f"settings_{PROFILE}.json")
        MEMORY_DIR = os.path.join(PROJECT_ROOT, "memory", "profiles", PROFILE)

        stored_http = None
        stored_ws = None
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    stored_http = data.get("http_port")
                    stored_ws = data.get("ws_port")
            except Exception:
                pass

        if req_http_port:
            HTTP_PORT = req_http_port
        elif stored_http:
            HTTP_PORT = stored_http
        else:
            used_http = {8080}
            for sf in glob.glob(os.path.join(PROJECT_ROOT, "settings*.json")):
                try:
                    with open(sf, "r", encoding="utf-8") as f:
                        d = json.load(f)
                        if "http_port" in d: used_http.add(d["http_port"])
                except Exception:
                    pass
            cand = 8082
            while cand in used_http:
                cand += 2
            HTTP_PORT = cand

        if req_ws_port:
            WS_PORT = req_ws_port
        elif stored_ws:
            WS_PORT = stored_ws
        else:
            used_ws = {8765, 8766}
            for sf in glob.glob(os.path.join(PROJECT_ROOT, "settings*.json")):
                try:
                    with open(sf, "r", encoding="utf-8") as f:
                        d = json.load(f)
                        if "ws_port" in d: used_ws.add(d["ws_port"])
                        if "wss_port" in d: used_ws.add(d["wss_port"])
                except Exception:
                    pass
            cand_ws = 8767
            while cand_ws in used_ws:
                cand_ws += 2
            WS_PORT = cand_ws

        HTTPS_PORT = 8443 + (HTTP_PORT - 8080)
        WSS_PORT = WS_PORT + 1

        try:
            profile_data = {}
            if os.path.exists(SETTINGS_FILE):
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    profile_data = json.load(f)
            profile_data["http_port"] = HTTP_PORT
            profile_data["https_port"] = HTTPS_PORT
            profile_data["ws_port"] = WS_PORT
            profile_data["wss_port"] = WSS_PORT
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(profile_data, f, indent=2)
        except Exception:
            pass

    ROLES_MEMORY_DIR = os.path.join(MEMORY_DIR, "roles")
    ensure_memory_structure()
    CURRENT_PERSONALITY = load_personality_preference()
    SYSTEM_INSTRUCTION = build_effective_system_instruction(CURRENT_PERSONALITY)
    VOICE = load_voice_preference() or "es-MX-JorgeNeural"

def apply_personality(personality_id: str):
    global CURRENT_PERSONALITY, SYSTEM_INSTRUCTION, VOICE, gemini_chat, gemini_model, OPENAI_HISTORY, CLAUDE_HISTORY
    if personality_id not in PERSONALITIES:
        personality_id = "standard"

    CURRENT_PERSONALITY = personality_id
    pers_data = PERSONALITIES[personality_id]
    SYSTEM_INSTRUCTION = build_effective_system_instruction(personality_id)
    save_personality_preference(personality_id)

    # Reconfigurar sesión del modelo de IA con la nueva personalidad
    if AI_PROVIDER == "gemini":
        try:
            gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
            if gemini_key:
                import google.generativeai as genai
                chosen_model = ACTIVE_MODEL_NAME or "gemini-3.5-flash-lite"
                gemini_model = genai.GenerativeModel(
                    model_name=chosen_model,
                    system_instruction=SYSTEM_INSTRUCTION,
                    tools=TOOLS
                )
                gemini_chat = gemini_model.start_chat(enable_automatic_function_calling=True)
        except Exception as e:
            print(f"Nota: Reconfiguración de Gemini: {e}")
    elif openai_client:
        OPENAI_HISTORY = [{"role": "system", "content": SYSTEM_INSTRUCTION}]
    elif anthropic_client:
        CLAUDE_HISTORY = []

    print(f"🎭 Personalidad cambiada a: {pers_data['name']} (Voz activa: {VOICE})")

async def switch_personality_live(personality_id: str):
    apply_personality(personality_id)
    pers_data = PERSONALITIES.get(personality_id, PERSONALITIES["standard"])

    msg = {
        "type": "personality_updated",
        "current": personality_id,
        "name": pers_data["name"]
    }
    dead_clients = set()
    for c in list(CONNECTED_CLIENTS):
        try:
            await c.send(json.dumps(msg))
        except Exception:
            dead_clients.add(c)
    CONNECTED_CLIENTS.difference_update(dead_clients)

    await notify_mascot(state="happy", label=f"🎭 {pers_data['name']}")
    await asyncio.sleep(0.3)
    await speak(pers_data["voice_greeting"], voice=VOICE)

# Autodescubrimiento o selección del proveedor de IA
if not AI_PROVIDER:
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        AI_PROVIDER = "gemini"
    elif os.getenv("OPENAI_API_KEY"):
        AI_PROVIDER = "openai"
    elif os.getenv("ANTHROPIC_API_KEY"):
        AI_PROVIDER = "claude"
    elif os.getenv("GROQ_API_KEY"):
        AI_PROVIDER = "groq"
    elif os.getenv("DEEPSEEK_API_KEY"):
        AI_PROVIDER = "deepseek"
    elif os.getenv("AI_BASE_URL") or os.getenv("OLLAMA_HOST"):
        AI_PROVIDER = "ollama"
    else:
        AI_PROVIDER = "gemini"

# 1. Configuración de Google Gemini
if AI_PROVIDER == "gemini":
    gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if gemini_key:
        try:
            import google.generativeai as genai
            genai.configure(api_key=gemini_key)
            chosen_model = ACTIVE_MODEL_NAME or "gemini-3.5-flash-lite"
            gemini_model = genai.GenerativeModel(
                model_name=chosen_model,
                system_instruction=SYSTEM_INSTRUCTION,
                tools=TOOLS
            )
            gemini_chat = gemini_model.start_chat(enable_automatic_function_calling=True)
            ACTIVE_MODEL_NAME = chosen_model
            print(f"🧠 Cerebro de IA activado: GOOGLE GEMINI [{chosen_model}] con herramientas.")
        except Exception as e:
            print(f"⚠️ Error iniciando Gemini: {e}")
    else:
        print("ℹ️ Clave de Gemini no detectada en .env.")

# 2. Configuración de Anthropic Claude
elif AI_PROVIDER in ("claude", "anthropic"):
    claude_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")
    if claude_key:
        try:
            import anthropic
            anthropic_client = anthropic.Anthropic(api_key=claude_key)
            chosen_model = ACTIVE_MODEL_NAME or "claude-3-5-haiku-20241022"
            ACTIVE_MODEL_NAME = chosen_model
            CLAUDE_HISTORY = []
            print(f"🧠 Cerebro de IA activado: ANTHROPIC CLAUDE [{chosen_model}] con herramientas.")
        except Exception as e:
            print(f"⚠️ Error iniciando Anthropic Claude: {e}")
    else:
        print("ℹ️ Clave de Anthropic Claude no detectada en .env.")

# 3. Configuración de OpenAI, Groq, DeepSeek, Ollama o compatibles
else:
    try:
        import openai
        base_url = os.getenv("AI_BASE_URL")
        api_key = None
        default_model = "gpt-4o-mini"

        if AI_PROVIDER == "openai":
            api_key = os.getenv("OPENAI_API_KEY")
            default_model = "gpt-4o-mini"
        elif AI_PROVIDER == "groq":
            api_key = os.getenv("GROQ_API_KEY")
            base_url = base_url or "https://api.groq.com/openai/v1"
            default_model = "llama-3.3-70b-versatile"
        elif AI_PROVIDER == "deepseek":
            api_key = os.getenv("DEEPSEEK_API_KEY")
            base_url = base_url or "https://api.deepseek.com"
            default_model = "deepseek-chat"
        elif AI_PROVIDER == "ollama":
            api_key = "ollama"
            base_url = base_url or os.getenv("OLLAMA_HOST") or "http://localhost:11434/v1"
            default_model = "llama3.2"
        elif AI_PROVIDER == "openrouter":
            api_key = os.getenv("OPENROUTER_API_KEY") or os.getenv("OPENAI_API_KEY")
            base_url = base_url or "https://openrouter.ai/api/v1"
            default_model = "anthropic/claude-3.5-haiku"
        else:
            api_key = os.getenv("OPENAI_API_KEY") or "custom-key"
            default_model = "gpt-4o-mini"

        chosen_model = ACTIVE_MODEL_NAME or default_model
        if api_key or AI_PROVIDER == "ollama":
            openai_client = openai.OpenAI(api_key=api_key or "no-key", base_url=base_url)
            ACTIVE_MODEL_NAME = chosen_model
            OPENAI_HISTORY = [{"role": "system", "content": SYSTEM_INSTRUCTION}]
            print(f"🧠 Cerebro de IA activado: {AI_PROVIDER.upper()} [{chosen_model}] con herramientas.")
        else:
            print(f"ℹ️ Clave de API no encontrada para {AI_PROVIDER.upper()} en .env.")
    except Exception as e:
        print(f"⚠️ Error iniciando cliente OpenAI/compatible ({AI_PROVIDER}): {e}")

def clean_for_speech(text: str) -> str:
    """Limpia cualquier formato residual para que suene perfecto en el lector de voz."""
    text = re.sub(r'```[\s\S]*?```', ' [he generado un bloque de código] ', text)
    text = re.sub(r'[*_#~`\[\]]', '', text)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text

# ==============================================================
# GESTIÓN DE AUDIO, MICRÓFONO Y PREVENCIÓN DE ECO
# ==============================================================
IS_RECORDING = False
IS_SPEAKING = False
LAST_SPOKEN_TEXT = ""
LAST_SPOKEN_TIME = 0.0
STOP_RECORDING_EVENT = threading.Event()

def is_echo_of_bot(user_text: str, bot_text: str, time_diff: float) -> bool:
    """Detecta si la voz reconocida es en realidad el eco del propio sintetizador por los altavoces."""
    if not bot_text or time_diff > 20.0:
        return False
    
    def get_words(t):
        stopwords = {"que", "los", "las", "del", "por", "con", "una", "uno", "para", "este", "esta", "ahi"}
        return [w for w in re.findall(r'\b[a-zA-ZáéíóúÁÉÍÓÚñÑ]{3,}\b', t.lower()) if w not in stopwords]
    
    user_words = get_words(user_text)
    bot_words = set(get_words(bot_text))
    
    if not user_words or not bot_words:
        return False
    
    common = [w for w in user_words if w in bot_words]
    # Si al menos 3 palabras clave coinciden y representan el 45% o más de lo reconocido
    if len(common) >= 3 and (len(common) / len(user_words)) >= 0.45:
        return True
    return False

def get_rms(data: bytes) -> int:
    """Calcula el volumen/energía del bloque de audio PCM de 16 bits."""
    try:
        import audioop
        return audioop.rms(data, 2)
    except Exception:
        count = len(data) // 2
        if count == 0:
            return 0
        shorts = struct.unpack(f"<{count}h", data)
        sum_sq = sum(s * s for s in shorts)
        return int((sum_sq / count) ** 0.5)

MIC_ORIGIN_CLIENT = None

def _record_worker():
    """Hilo de grabación en streaming con PyAudio que admite parada instantánea manual (toggle)."""
    global IS_RECORDING, MIC_ORIGIN_CLIENT
    print("\n🎤 [MIC] Grabando... (Habla o pulsa 🎤 para finalizar y procesar)")
    notify_from_tool("listening", "Escuchando... Pulsa 🎤 para enviar")

    p = pyaudio.PyAudio()
    try:
        stream = p.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=16000,
            input=True,
            frames_per_buffer=1024
        )
    except Exception as e:
        print(f"Error abriendo micrófono con PyAudio: {e}")
        p.terminate()
        IS_RECORDING = False
        notify_from_tool("error", "Error de micrófono")
        return

    # Purgar el buffer inicial (300 ms) para descartar cualquier sonido residual de los altavoces
    for _ in range(5):
        try:
            stream.read(1024, exception_on_overflow=False)
        except Exception:
            pass

    frames = []
    speech_started = False
    silence_chunks = 0
    # 16000 / 1024 = ~15.6 chunks/segundo
    # 2.4 segundos de silencio tras hablar para corte automático si el usuario no pulsa el botón
    max_silence_chunks = int(2.4 * 15.6)
    # Máximo 45 segundos de grabación continua
    max_total_chunks = int(45.0 * 15.6)
    ENERGY_THRESHOLD = 450

    try:
        while not STOP_RECORDING_EVENT.is_set() and len(frames) < max_total_chunks:
            try:
                data = stream.read(1024, exception_on_overflow=False)
            except Exception:
                break
            frames.append(data)

            rms = get_rms(data)
            if rms > ENERGY_THRESHOLD:
                speech_started = True
                silence_chunks = 0
            elif speech_started:
                silence_chunks += 1
                if silence_chunks >= max_silence_chunks:
                    print("🎤 Pausa natural detectada. Finalizando recogida de voz...")
                    break
    finally:
        try:
            stream.stop_stream()
            stream.close()
        except Exception:
            pass
        p.terminate()
        IS_RECORDING = False

    # Si se grabó menos de 0.4s de audio (por ejemplo un clic accidental)
    if not frames or len(frames) < 7:
        print("🎤 Grabación demasiado corta o descartada.")
        notify_from_tool("idle", "En espera")
        return

    notify_from_tool("thinking", "Procesando voz...")
    raw_audio = b"".join(frames)

    try:
        recognizer = sr.Recognizer()
        audio_data = sr.AudioData(raw_audio, 16000, 2)
        user_voice = recognizer.recognize_google(audio_data, language="es-ES").strip()
        if user_voice:
            # Filtro anti-eco acústico contra las frases emitidas por el asistente
            now = time.time()
            if is_echo_of_bot(user_voice, LAST_SPOKEN_TEXT, now - LAST_SPOKEN_TIME):
                print(f"🛡️ [ANTI-ECO] Audio descartado: el micrófono capturó la voz de los altavoces ('{user_voice}').")
                notify_from_tool("idle", "En espera")
                return

            print(f"\nTú (Voz) > {user_voice}\n")
            if MAIN_LOOP and MAIN_LOOP.is_running():
                asyncio.run_coroutine_threadsafe(ask_ai(user_voice, origin_client=MIC_ORIGIN_CLIENT), MAIN_LOOP)
        else:
            notify_from_tool("idle", "En espera")
    except sr.UnknownValueError:
        print("🎤 No se entendió la frase.")
        notify_from_tool("error", "No te entendí")
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("No te he entendido bien, ¿puedes repetirlo?", target_client=MIC_ORIGIN_CLIENT), MAIN_LOOP)
    except sr.RequestError as e:
        print(f"🎤 Error en servicio de reconocimiento: {e}")
        notify_from_tool("error", "Error de red")
    except Exception as e:
        print(f"🎤 Error procesando voz: {e}")
        notify_from_tool("idle", "En espera")

async def toggle_microphone(origin_client=None):
    """Alterna el micrófono: si está grabando, lo para y procesa de inmediato; si no, empieza a grabar."""
    global IS_RECORDING, IS_SPEAKING, MIC_ORIGIN_CLIENT
    MIC_ORIGIN_CLIENT = origin_client
    
    if IS_RECORDING:
        print("🛑 Deteniendo grabación a petición del usuario. Procesando audio...")
        STOP_RECORDING_EVENT.set()
        await notify_mascot(state="thinking", label="Procesando voz...")
    else:
        # Si la mascota estaba hablando, interrumpirla primero y silenciarla
        if IS_SPEAKING:
            IS_SPEAKING = False
            await notify_mascot(state="listening", label="Escuchando...", action="stop_audio")
            await asyncio.sleep(0.25)

        IS_RECORDING = True
        STOP_RECORDING_EVENT.clear()
        threading.Thread(target=_record_worker, daemon=True).start()

async def handle_connection(websocket):
    """Gestiona conexiones entrantes y mensajes de clientes o extensiones."""
    global IS_SPEAKING, VOICE
    request = getattr(websocket, "request", None)
    request_path = request.path if request is not None else getattr(websocket, "path", "")
    token = urllib.parse.parse_qs(urllib.parse.urlsplit(request_path).query).get("token", [""])[0]
    if not hmac.compare_digest(token, ACCESS_TOKEN):
        await websocket.close(code=1008, reason="Unauthorized")
        return
    CONNECTED_CLIENTS.add(websocket)
    try:
        # Enviar información de personalidades inicial al cliente que se conecta
        init_payload = {
            "type": "personality_info",
            "profile": PROFILE,
            "current": CURRENT_PERSONALITY,
            "avatar_model": load_avatar_model_preference(),
            "current_voice": VOICE,
            "available_voices": list(AVAILABLE_VOICES.values()),
            "list": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "icon": p["icon"],
                    "description": p["description"],
                    "voice": p.get("voice", ""),
                    "gender": p.get("gender", ""),
                    "voice_name": p.get("voice_name", "")
                }
                for p in PERSONALITIES.values()
            ]
        }
        await websocket.send(json.dumps(init_payload))

        async for message in websocket:
            try:
                data = json.loads(message)
                action = data.get("action")
                if action in ("listen", "toggle_listen"):
                    is_mobile = data.get("source") == "mobile" or data.get("is_mobile", False)
                    target = websocket if is_mobile else None
                    await toggle_microphone(origin_client=target)
                elif action == "client_state":
                    new_state = data.get("state", "idle")
                    new_label = data.get("label", "")
                    await notify_mascot(state=new_state, label=new_label)
                elif action == "stop_listen":
                    STOP_RECORDING_EVENT.set()
                elif action == "speech_ended":
                    IS_SPEAKING = False
                    await notify_mascot(state="idle", label="En espera")
                elif action == "ask":
                    prompt_text = data.get("prompt", "")
                    is_mobile = data.get("source") == "mobile" or data.get("is_mobile", False)
                    target = websocket if is_mobile else None
                    await ask_ai(prompt_text, origin_client=target)
                elif action in ("voice_transcript", "mobile_speech"):
                    transcript = data.get("text", "")
                    if transcript:
                        print(f"\nTú (Móvil) > {transcript}\n")
                        await ask_ai(transcript, origin_client=websocket)
                elif action == "speak":
                    await speak(data.get("text", ""))
                elif action in ("resolve_approval", "command_approval_response"):
                    req_id = data.get("id")
                    approved = bool(data.get("approved", False))
                    resolve_command_approval(req_id, approved, "Respondido desde interfaz de usuario")
                elif action in ("set_personality", "change_personality"):
                    pers_id = data.get("personality") or data.get("id")
                    await switch_personality_live(pers_id)
                elif action in ("set_avatar_model", "change_avatar_model"):
                    m_id = data.get("model") or data.get("avatar_model", "claude")
                    await switch_avatar_model_live(m_id)
                elif action in ("set_voice", "change_voice"):
                    v_target = data.get("voice") or data.get("voice_id", "")
                    if v_target:
                        VOICE = v_target
                        save_voice_preference(VOICE)
                        print(f"🎙️ Voz TTS actualizada a: {VOICE}")
                        v_info = next((v for v in AVAILABLE_VOICES.values() if v["id"] == VOICE), None)
                        v_name = v_info["name"] if v_info else VOICE
                        await notify_mascot(state="happy", label=f"🎙️ {v_name.split(' ')[0]}")
                        await speak(f"He cambiado mi voz a {v_name}. ¿A que suena mucho mejor?", voice=VOICE)
                elif action == "get_personalities":
                    res = {
                        "type": "personality_info",
                        "current": CURRENT_PERSONALITY,
                        "current_voice": VOICE,
                        "available_voices": list(AVAILABLE_VOICES.values()),
                        "list": [
                            {
                                "id": p["id"],
                                "name": p["name"],
                                "icon": p["icon"],
                                "description": p["description"],
                                "voice": p.get("voice", ""),
                                "gender": p.get("gender", ""),
                                "voice_name": p.get("voice_name", "")
                            }
                            for p in PERSONALITIES.values()
                        ]
                    }
                    await websocket.send(json.dumps(res))
                elif action == "state":
                    await notify_mascot(data.get("state", "idle"), data.get("label", ""))
                elif action == "run":
                    await run_cli_command(data.get("command", ""))
            except Exception as e:
                print(f"Error procesando mensaje entrante: {e}")
    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        CONNECTED_CLIENTS.discard(websocket)

async def notify_mascot(state: str, label: str = "", audio_base64: str = None, action: str = None, target_client=None, duration: float = None, append_queue: bool = False):
    """Envía instrucciones de estado, control o audio a los clientes conectados.
    Si target_client está especificado, el audio se envía EXCLUSIVAMENTE a ese cliente (ej: móvil),
    mientras que los demás reciben el estado de animación con duración para volver a idle automáticamente."""
    if not CONNECTED_CLIENTS:
        return

    dead_clients = set()

    if target_client and audio_base64:
        # 1. Mensaje con audio para el cliente de origen (móvil)
        payload_with_audio = {"state": state, "label": label, "audio": audio_base64, "action": action}
        if duration:
            payload_with_audio["duration"] = duration
        if append_queue:
            payload_with_audio["append_queue"] = True
        msg_with_audio = json.dumps(payload_with_audio)

        # 2. Mensaje SIN audio para los demás (el PC anima en silencio y regresa a idle tras duration)
        payload_without_audio = {"state": state, "label": label, "action": action}
        if duration:
            payload_without_audio["duration"] = duration
        if append_queue:
            payload_without_audio["append_queue"] = True
        msg_without_audio = json.dumps(payload_without_audio)

        for client in list(CONNECTED_CLIENTS):
            try:
                if client == target_client:
                    await client.send(msg_with_audio)
                else:
                    await client.send(msg_without_audio)
            except Exception:
                dead_clients.add(client)
    else:
        # Enviar broadcast estándar a todos
        message = {"state": state, "label": label}
        if audio_base64:
            message["audio"] = audio_base64
        if action:
            message["action"] = action
        if duration:
            message["duration"] = duration
        if append_queue:
            message["append_queue"] = True
        payload = json.dumps(message)
        for client in list(CONNECTED_CLIENTS):
            try:
                await client.send(payload)
            except Exception:
                dead_clients.add(client)

    CONNECTED_CLIENTS.difference_update(dead_clients)

def clean_text_for_tts(text: str) -> str:
    """Limpia markdown, código, URLs y símbolos para que la voz no suene mecánica ni robótica."""
    if not text:
        return ""
    # Quitar bloques de código ```...```
    text = re.sub(r'```[\s\S]*?```', '', text)
    # Quitar fragmentos de código `...`
    text = re.sub(r'`[^`]*`', '', text)
    # Enlaces [texto](url) -> texto
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    # URLs directas
    text = re.sub(r'https?://\S+', '', text)
    # Quitar asteriscos, almohadillas, tildes de markdown, etc.
    text = re.sub(r'[*_~#|]+', '', text)
    # Limpiar espacios repetidos y saltos de línea
    text = re.sub(r'\s+', ' ', text).strip()
    return text

def split_sentences_for_speech(text: str) -> list:
    """Divide un texto en oraciones naturales para sintetizar la primera inmediatamente y encolar las siguientes."""
    if not text:
        return []
    text = text.strip()
    if len(text) < 70:
        return [text]

    # Separar por fin de frase (. ! ?) o saltos de línea
    raw_pieces = re.split(r'(?<=[.!?])\s+|\n+', text)
    chunks = []
    current = ""
    for piece in raw_pieces:
        piece = piece.strip()
        if not piece:
            continue
        # Si un fragmento individual es muy largo (> 140 caracteres) sin puntos, subdividir por comas o punto y coma
        if len(piece) > 140 and re.search(r'[,;:]\s+', piece):
            sub_pieces = re.split(r'(?<=[,;:])\s+', piece)
            for sp in sub_pieces:
                sp = sp.strip()
                if not sp:
                    continue
                if not current:
                    current = sp
                elif len(current) < 35:
                    current = f"{current} {sp}"
                else:
                    chunks.append(current)
                    current = sp
            continue

        if not current:
            current = piece
        elif len(current) < 35:
            current = f"{current} {piece}"
        else:
            chunks.append(current)
            current = piece

    if current:
        chunks.append(current)
    return chunks if chunks else [text]

async def _synthesize_edge_tts_chunk(chunk_text: str, voice: str) -> bytes:
    """Sintetiza un único fragmento de texto con Edge-TTS optimizado a velocidad natural ágil (+5%)."""
    audio_bytes = b""
    try:
        communicate = edge_tts.Communicate(chunk_text, voice, rate="+5%")
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_bytes += chunk["data"]

        if not audio_bytes and voice != "es-MX-JorgeNeural":
            fallback_voice = "es-MX-JorgeNeural"
            communicate = edge_tts.Communicate(chunk_text, fallback_voice, rate="+5%")
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
    except Exception as e:
        print(f"⚠️ Error generando síntesis TTS ({voice}): {e}. Reintentando con voz de respaldo Jorge...")
        try:
            communicate = edge_tts.Communicate(chunk_text, "es-MX-JorgeNeural", rate="+5%")
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_bytes += chunk["data"]
        except Exception as e2:
            print(f"⚠️ Fallo secundario en síntesis de respaldo: {e2}")
    return audio_bytes

async def speak(text: str, voice: str = None, target_client=None):
    """Genera audio con Edge-TTS en memoria y lo envía al bot en formato Data URI con pipelining de oraciones y respuesta inmediata."""
    global IS_SPEAKING, LAST_SPOKEN_TEXT, LAST_SPOKEN_TIME
    IS_SPEAKING = True
    LAST_SPOKEN_TEXT = text
    LAST_SPOKEN_TIME = time.time()

    clean_text = clean_text_for_tts(text) or text
    target_voice = voice or VOICE or load_voice_preference() or "es-MX-JorgeNeural"

    chunks = split_sentences_for_speech(clean_text)
    if not chunks:
        IS_SPEAKING = False
        return

    # Si es solo 1 fragmento (respuesta corta)
    if len(chunks) == 1:
        audio_bytes = await _synthesize_edge_tts_chunk(chunks[0], target_voice)
        if audio_bytes and IS_SPEAKING:
            est_duration = max(2.0, len(chunks[0]) * 0.075 + 1.0)
            audio_b64 = f"data:audio/mp3;base64,{base64.b64encode(audio_bytes).decode('utf-8')}"
            await notify_mascot(state="speaking", label="Hablando", audio_base64=audio_b64, target_client=target_client, duration=est_duration, append_queue=False)

            async def _safety_reset(secs):
                await asyncio.sleep(secs)
                global IS_SPEAKING
                if IS_SPEAKING:
                    IS_SPEAKING = False
                    await notify_mascot(state="idle", label="En espera")

            asyncio.create_task(_safety_reset(est_duration + 0.6))
        else:
            IS_SPEAKING = False
            await notify_mascot(state="error", label=f"Sin audio: {clean_text}", target_client=target_client)
        return

    # Si son múltiples fragmentos: PIPELINE INMEDIATO
    # 1. Sintetizar y enviar el primer fragmento inmediatamente (TTFB ultra bajo, ~200-300ms)
    first_chunk = chunks[0]
    audio_bytes_0 = await _synthesize_edge_tts_chunk(first_chunk, target_voice)
    if not audio_bytes_0 or not IS_SPEAKING:
        was_speaking = IS_SPEAKING
        IS_SPEAKING = False
        if was_speaking and not audio_bytes_0:
            await notify_mascot(state="error", label=f"Sin audio: {clean_text}", target_client=target_client)
        return

    est_duration_0 = max(1.8, len(first_chunk) * 0.075 + 0.9)
    audio_b64_0 = f"data:audio/mp3;base64,{base64.b64encode(audio_bytes_0).decode('utf-8')}"
    await notify_mascot(
        state="speaking",
        label="Hablando",
        audio_base64=audio_b64_0,
        target_client=target_client,
        duration=est_duration_0,
        append_queue=False
    )

    # 2. Sintetizar secuencialmente en segundo plano los fragmentos restantes y encolarlos
    async def _stream_remaining_chunks(remaining_chunks, total_est_duration):
        global IS_SPEAKING
        for chunk in remaining_chunks:
            if not IS_SPEAKING:
                break
            b_chunk = await _synthesize_edge_tts_chunk(chunk, target_voice)
            if not b_chunk or not IS_SPEAKING:
                continue
            dur_chunk = max(1.8, len(chunk) * 0.075 + 0.8)
            total_est_duration += dur_chunk
            b64_chunk = f"data:audio/mp3;base64,{base64.b64encode(b_chunk).decode('utf-8')}"
            await notify_mascot(
                state="speaking",
                label="Hablando",
                audio_base64=b64_chunk,
                target_client=target_client,
                duration=dur_chunk,
                append_queue=True
            )

        # Temporizador de seguridad al terminar todos los fragmentos
        await asyncio.sleep(total_est_duration + 1.0)
        if IS_SPEAKING:
            IS_SPEAKING = False
            await notify_mascot(state="idle", label="En espera")

    asyncio.create_task(_stream_remaining_chunks(chunks[1:], est_duration_0))

def handle_local_intent_fallback(prompt: str) -> str:
    """Manejador de respaldo si la API de Gemini devuelve un error de función o respuesta vacía."""
    global VOICE
    p_lower = prompt.lower().strip()

    # 1. Petición de música / canciones / playlists
    music_match = re.search(r'(?:poner|reproduce|pon|escuchar|busca)\s+(?:una\s+)?(?:cancion|canción|musica|música|lista|playlist|tema|video|vídeo)?(?:\s+de\s+reproducci[oó]n)?(?:\s+de\s+)?([^?.,]+)', p_lower)
    if music_match:
        target = music_match.group(1).strip()
        if target:
            if "spotify" in p_lower:
                return play_spotify(target)
            else:
                query = f"lista de reproduccion {target}" if any(w in p_lower for w in ("lista", "playlist", "album")) else target
                return play_youtube(query)

    # 2. Cierre de aplicaciones
    close_match = re.search(r'(?:cierra|cerrar|quitar|quita)\s+(\w+)', p_lower)
    if close_match:
        app = close_match.group(1).strip()
        if app in ("pestaña", "pestana", "ventana"):
            return close_current_tab()
        return close_app(app)

    # 2b. Apertura directa de aplicaciones por voz (WhatsApp, utilidades, programas)
    open_match = re.search(r'(?:abrir|abre|inicia|iniciar|lanza|lanzar|ejecuta|ejecutar|pon(?:me)?)\s+(?:la\s+app\s+de\s+|el\s+programa\s+de\s+|la\s+aplicaci[oó]n\s+de\s+|el\s+|la\s+)?([a-zA-Z0-9_\-\.\s]+)', p_lower)
    if open_match:
        target_app = open_match.group(1).strip()
        if not any(w in p_lower for w in ("cancion", "canción", "musica", "música", "lista", "playlist", "video", "vídeo", "temporizador", "alarma", "modo", "rol", "personalidad", "voz", "pestaña", "pestana", "ventana")):
            if any(k in target_app for k in ("whatsapp", "whats", "wasap", "guatsap", "watsapp")):
                return open_app("whatsapp")
            elif any(k in target_app for k in ("spotify", "bloc de notas", "notepad", "calculadora", "calc", "chrome", "navegador", "edge", "firefox", "vscode", "vs code", "terminal", "cmd", "explorador", "archivos", "paint", "word", "excel", "powerpoint")):
                return open_app(target_app)

    # 3. Control multimedia
    if any(w in p_lower for w in ("siguiente", "pasar cancion", "pasar pista", "siguiente tema")):
        return control_media("next")
    if any(w in p_lower for w in ("pausa", "pausar", "para la musica", "para", "stop")):
        return control_media("play_pause")
    if any(w in p_lower for w in ("sube el volumen", "subir volumen", "mas volumen")):
        return control_media("volume_up")
    if any(w in p_lower for w in ("baja el volumen", "bajar volumen", "menos volumen")):
        return control_media("volume_down")
    if any(w in p_lower for w in ("silencio", "silenciar", "mute")):
        return control_media("mute")

    # 4. Salto de anuncios
    if any(w in p_lower for w in ("salta el anuncio", "quitar anuncio", "saltar anuncio", "quita el anuncio")):
        return skip_ad()

    # 4b. Captura de pantalla directa por voz
    if any(w in p_lower for w in ("captura de pantalla", "haz una captura", "toma una captura", "saca una captura", "capturar pantalla", "screenshot", "hacer captura")):
        return take_screenshot()

    # 4c. Control básico de ratón y teclado por voz
    if any(w in p_lower for w in ("haz clic derecho", "clic derecho", "click derecho")):
        return mouse_click(button="right")
    if any(w in p_lower for w in ("doble clic", "haz doble clic", "double click")):
        return mouse_click(button="double")
    if any(w in p_lower for w in ("haz clic", "haz click", "da clic", "pulsa con el raton", "pulsa con el ratón", "click izquierdo", "clic izquierdo")):
        return mouse_click(button="left")
    if any(w in p_lower for w in ("scroll abajo", "desplaza abajo", "haz scroll abajo", "baja la pagina", "baja la página")):
        return mouse_scroll(-4)
    if any(w in p_lower for w in ("scroll arriba", "desplaza arriba", "haz scroll arriba", "sube la pagina", "sube la página")):
        return mouse_scroll(4)
    if any(w in p_lower for w in ("pulsa enter", "presiona enter", "da al enter", "pulsa intro", "dale a enter", "dale al enter")):
        return press_key("enter")
    if any(w in p_lower for w in ("pulsa escape", "presiona escape", "pulsa esc", "presiona esc")):
        return press_key("esc")

    # 4d. Borrado seguro de archivos / envío a la papelera con confirmación
    delete_match = re.search(r'(?:borra|borrar|elimina|eliminar|recicla|reciclar|manda a la papelera|envia a la papelera|envía a la papelera)\s+(?:el\s+archivo\s+|la\s+carpeta\s+|el\s+fichero\s+|el\s+|la\s+)?([^\s\?]+)', p_lower)
    if delete_match:
        target_item = delete_match.group(1).strip()
        if any(s in target_item for s in ("windows", "system32", "syswow64", "program files", "archivos de programa", "system", "c:\\")):
            return "Por seguridad del sistema operativo, tengo terminantemente prohibido borrar o alterar ficheros del sistema de Windows o que puedan dejar inservible el ordenador."
        is_confirmed = any(w in p_lower for w in ("confirmo", "estoy seguro", "seguro", "sí", "si"))
        return recycle_file_or_folder(target_item, confirmed=is_confirmed)

    # 5. Cambio de personalidad por voz
    if re.search(r'\b(modo|personalidad)\s+(estandar|estándar|clasico|clásico|jarvis)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("standard"), MAIN_LOOP)
        return "Personalidad Jarvis Clásico activada."
    if re.search(r'\b(modo|personalidad)\s+(natural|humano|humana)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("natural"), MAIN_LOOP)
        return "Personalidad Jarvis Natural activada."
    if re.search(r'\b(modo|personalidad)\s+(cyberpunk|hacker|netrunner)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("cyberpunk"), MAIN_LOOP)
        return "Protocolo Cyberpunk activado."
    if re.search(r'\b(modo|personalidad)\s+(chill|relax|relajado|relajada|colega)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("chill"), MAIN_LOOP)
        return "Modo Colega activado."
    if re.search(r'\b(modo|personalidad)\s+(cientifica|científica|tech|analista)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("scientist"), MAIN_LOOP)
        return "Modo Científica / Tech Lead activado."
    if re.search(r'\b(modo|personalidad)\s+(gamer|jugador|streamer)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("gamer"), MAIN_LOOP)
        return "Modo Gamer activado."
    if re.search(r'\b(modo|personalidad)\s+(zen|paz|calma|mentor|mentora)\b', p_lower):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("zen"), MAIN_LOOP)
        return "Modo Zen activado."
    if re.search(r'\b(modo|rol|personalidad)\s+(profesor|profesora|ingles|inglés|teacher)\b', p_lower) or any(w in p_lower for w in ("profesor de ingles", "profesor de inglés", "teacher mode", "clase de ingles", "practicar ingles", "practicar inglés")):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("english_teacher"), MAIN_LOOP)
        return "Rol Profesor de Inglés activado. Ready to practice!"
    if re.search(r'\b(modo|rol|personalidad)\s+(profesor|profesora|frances|francés|french)\b', p_lower) or any(w in p_lower for w in ("profesor de frances", "profesor de francés", "french teacher", "clase de frances", "clase de francés", "practicar frances", "practicar francés")):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("french_teacher"), MAIN_LOOP)
        return "Rol Profesor de Francés activado. Prêt à pratiquer !"
    if re.search(r'\b(modo|rol|personalidad)\s+(dev|developer|desarrollador|programador|arquitecto|software|codigo|código)\b', p_lower) or any(w in p_lower for w in ("modo dev", "modo developer", "modo programador", "compañero dev", "pair programming", "arquitectura de software")):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_personality_live("dev"), MAIN_LOOP)
        return "Rol Senior Dev activado. Listo para revisar código y arquitectura."

    # 6. Selección y prueba de voces neuronales ultra-naturales
    if any(k in p_lower for k in ("pon a jorge", "voz de jorge", "voz mas natural", "voz más natural", "menos robotica", "menos robótica", "no suenes a robot", "suenas como robot", "voz humana", "habla normal", "cambiar a jorge")):
        VOICE = "es-MX-JorgeNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Hola, he cambiado mi voz a Jorge. Esta voz es mucho más natural, cálida y humana. ¿A que suena mucho mejor?", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Jorge (Ultra-natural y cálida)."

    if any(k in p_lower for k in ("voz anterior", "voz de jarvis", "voz original", "pon a alvaro", "pon a álvaro", "voz de alvaro", "voz de álvaro")):
        VOICE = "es-ES-AlvaroNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Hola, he activado la voz clásica de Jarvis de Álvaro.", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Álvaro (Voz clásica de Jarvis)."

    if any(k in p_lower for k in ("pon a ximena", "voz de ximena", "voz femenina natural", "chica natural", "voz ximena")):
        VOICE = "es-ES-XimenaNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Hola, he cambiado mi voz a Ximena. Es una voz femenina de España muy fluida y conversacional. ¿Qué te parece?", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Ximena (Conversacional y fluida)."

    if any(k in p_lower for k in ("pon a dario", "pon a darío", "voz de dario", "voz de darío", "chico de españa", "voz joven", "voz de colega")):
        VOICE = "es-ES-DarioNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("¡Buenas! Soy Darío. Esta es mi voz de España, más joven, actual y cercana. ¿Qué tal se escucha?", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Darío (Joven y dinámica)."

    if any(k in p_lower for k in ("pon a dalia", "voz de dalia", "voz suave", "voz empatica", "voz zen")):
        VOICE = "es-MX-DaliaNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Hola, ahora estoy usando la voz de Dalia. Es suave, tranquila y empática.", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Dalia (Suave y empática)."

    if any(k in p_lower for k in ("pon a henri", "voz de henri", "voz francesa", "voz en frances", "voz en francés", "habla en frances", "habla en francés")):
        VOICE = "fr-FR-HenriNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("Bonjour ! La voix française d'Henri est maintenant activée. C'est un plaisir de parler avec vous.", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Henri (Français 🇫🇷)."

    if any(k in p_lower for k in ("pon a alonso", "voz de alonso", "voz gamer")):
        VOICE = "es-US-AlonsoNeural"
        save_voice_preference(VOICE)
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(speak("¡Hola! Soy Alonso. Voz dinámica y enérgica activada.", voice=VOICE), MAIN_LOOP)
        return "Voz cambiada a Alonso."

    # 7. Cambio de modelo 3D por voz (Claude vs Gemini)
    if any(k in p_lower for k in ("pon a gemini", "ponte a gemini", "modelo gemini", "activar gemini", "activa gemini", "cambiar a gemini")):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_avatar_model_live("gemini"), MAIN_LOOP)
        return "Modelo 3D cambiado a Gemini con visor reactivo."
    if any(k in p_lower for k in ("pon a claude", "ponte a claude", "modelo claude", "activar claude", "activa claude", "cambiar a claude")):
        if MAIN_LOOP and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(switch_avatar_model_live("claude"), MAIN_LOOP)
        return "Modelo 3D cambiado a Claude."

    # 8. Consulta de datos o clima directo en segundo plano sin abrir navegador
    if any(k in p_lower for k in ("que tiempo hace", "qué tiempo hace", "temperatura en", "clima en", "quien es ", "quién es ", "que es ", "qué es ")):
        return search_web_data(prompt)

    # 9. Consultar proyectos activos o memoria persistente
    if any(q in p_lower for q in ("que proyectos tenemos", "qué proyectos tenemos", "proyectos pendientes", "peticiones pendientes", "que tareas tengo", "qué tareas tengo", "que recuerdas", "qué recuerdas", "resumen de memoria")):
        summary = get_projects_and_memory_summary()
        return f"Aquí tienes el registro de memoria activa:\n{summary}"

    # 10. Anotación directa en memoria ("recuerda que...", "anota que...", "apunta que...")
    mem_save_match = re.search(r'^(?:recuerda que|anota que|apunta que|guarda en memoria que|recuerda:|anota:)\s+(.*)', p_lower)
    if mem_save_match:
        fact = mem_save_match.group(1).strip()
        if fact:
            scope = "global" if any(w in fact for w in ("proyecto", "tarea", "peticion", "petición", "global", "general")) else "role"
            return save_memory_note(fact, scope=scope)

    return None

async def _call_gemini(prompt: str, loop) -> str:
    """Envía la petición a Google Gemini."""
    global gemini_chat
    if not gemini_chat:
        raise ValueError("Sesión de Gemini no iniciada")
    try:
        response = await loop.run_in_executor(
            None, partial(gemini_chat.send_message, prompt, request_options={"timeout": 20, "retry": None})
        )
        try:
            return response.text.strip()
        except Exception:
            if hasattr(response, "candidates") and response.candidates:
                cand = response.candidates[0]
                if hasattr(cand, "content") and cand.content and hasattr(cand.content, "parts"):
                    texts = [p.text for p in cand.content.parts if hasattr(p, "text") and p.text]
                    if texts:
                        return " ".join(texts).strip()
    except Exception as e:
        if gemini_chat and hasattr(gemini_chat, "history") and gemini_chat.history:
            if gemini_chat.history[-1].role == "user":
                gemini_chat.history.pop()
        raise e
    return ""

async def _call_openai(prompt: str, loop) -> str:
    """Envía la petición a cualquier API compatible con OpenAI (OpenAI, Groq, DeepSeek, Ollama, OpenRouter)."""
    global OPENAI_HISTORY

    def _run():
        global OPENAI_HISTORY
        OPENAI_HISTORY.append({"role": "user", "content": prompt})
        if len(OPENAI_HISTORY) > 20:
            OPENAI_HISTORY = [OPENAI_HISTORY[0]] + OPENAI_HISTORY[-15:]

        resp = openai_client.chat.completions.create(
            model=ACTIVE_MODEL_NAME,
            messages=OPENAI_HISTORY,
            tools=OPENAI_TOOLS,
            tool_choice="auto"
        )
        msg = resp.choices[0].message
        if msg.tool_calls:
            OPENAI_HISTORY.append(msg)
            for tool_call in msg.tool_calls:
                fn_name = tool_call.function.name
                try:
                    fn_args = json.loads(tool_call.function.arguments or "{}")
                except Exception:
                    fn_args = {}
                if fn_name in TOOL_FUNCTIONS:
                    tool_res = TOOL_FUNCTIONS[fn_name](**fn_args)
                    OPENAI_HISTORY.append({
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": str(tool_res)
                    })
            followup = openai_client.chat.completions.create(
                model=ACTIVE_MODEL_NAME,
                messages=OPENAI_HISTORY
            )
            final_text = followup.choices[0].message.content or ""
            OPENAI_HISTORY.append({"role": "assistant", "content": final_text})
            return final_text
        else:
            final_text = msg.content or ""
            OPENAI_HISTORY.append({"role": "assistant", "content": final_text})
            return final_text

    return await loop.run_in_executor(None, _run)

async def _call_anthropic(prompt: str, loop) -> str:
    """Envía la petición a la API nativa de Anthropic Claude."""
    global CLAUDE_HISTORY

    def _run():
        global CLAUDE_HISTORY
        CLAUDE_HISTORY.append({"role": "user", "content": prompt})
        if len(CLAUDE_HISTORY) > 16:
            CLAUDE_HISTORY = CLAUDE_HISTORY[-14:]

        resp = anthropic_client.messages.create(
            model=ACTIVE_MODEL_NAME,
            system=SYSTEM_INSTRUCTION,
            max_tokens=400,
            messages=CLAUDE_HISTORY,
            tools=ANTHROPIC_TOOLS
        )
        tool_uses = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
        if tool_uses:
            CLAUDE_HISTORY.append({"role": "assistant", "content": resp.content})
            tool_results = []
            for tu in tool_uses:
                fn_name = tu.name
                fn_args = tu.input or {}
                if fn_name in TOOL_FUNCTIONS:
                    tool_res = TOOL_FUNCTIONS[fn_name](**fn_args)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": tu.id,
                        "content": str(tool_res)
                    })
            CLAUDE_HISTORY.append({"role": "user", "content": tool_results})
            followup = anthropic_client.messages.create(
                model=ACTIVE_MODEL_NAME,
                system=SYSTEM_INSTRUCTION,
                max_tokens=400,
                messages=CLAUDE_HISTORY
            )
            texts = [b.text for b in followup.content if getattr(b, "type", "") == "text"]
            final_text = " ".join(texts)
            CLAUDE_HISTORY.append({"role": "assistant", "content": followup.content})
            return final_text
        else:
            texts = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
            final_text = " ".join(texts)
            CLAUDE_HISTORY.append({"role": "assistant", "content": resp.content})
            return final_text

    return await loop.run_in_executor(None, _run)

async def ask_ai(prompt: str, origin_client=None):
    """Consulta al modelo de IA activo (Gemini, OpenAI, Claude, Groq, Ollama) con herramientas y memoria.
    origin_client: Si la petición viene de un móvil o cliente web, el audio se enviará únicamente a él."""
    # 0. Si hay una autorización de comando pendiente de un agente y el usuario responde por voz
    if check_pending_approval_voice(prompt):
        return

    if not (gemini_chat or openai_client or anthropic_client):
        msg = f"No has configurado la clave de API para {AI_PROVIDER.upper()} en el archivo .env todavía."
        print(f"\nJarvis > {msg}\n")
        await speak(msg, target_client=origin_client)
        return

    await notify_mascot("thinking", "Pensando...")
    loop = asyncio.get_running_loop()

    try:
        answer = ""
        if AI_PROVIDER == "gemini":
            answer = await _call_gemini(prompt, loop)
        elif anthropic_client and AI_PROVIDER in ("claude", "anthropic"):
            answer = await _call_anthropic(prompt, loop)
        elif openai_client:
            answer = await _call_openai(prompt, loop)
        else:
            answer = await _call_gemini(prompt, loop)

        if answer:
            pers_title = PERSONALITIES[CURRENT_PERSONALITY]["name"]
            print(f"\n{pers_title} [{AI_PROVIDER.upper()}] > {answer}\n")
            speech_text = clean_for_speech(answer)
            await speak(speech_text, target_client=origin_client)
            return
        else:
            raise ValueError("Respuesta vacía recibida del modelo de IA")

    except Exception as e:
        print(f"Aviso en API de IA ({AI_PROVIDER}): {e}")

        # 1. Fallback de intenciones locales (música, apps, control multimedia, etc.)
        fallback_action_result = handle_local_intent_fallback(prompt)
        if fallback_action_result:
            pers_title = PERSONALITIES[CURRENT_PERSONALITY]["name"]
            print(f"\n{pers_title} (Acción directa) > {fallback_action_result}\n")
            await speak(fallback_action_result, target_client=origin_client)
            return

        # 2. Aviso amigable de fallo
        await notify_mascot(state="idle", label="En espera")
        await speak("No he podido completar esa orden, ¿puedes repetírmela?", target_client=origin_client)

async def run_cli_command(command: str):
    """Ejecuta una instrucción en la consola mientras el monigote reacciona."""
    cmd_lower = command.lower()
    destructive_verbs = ["del ", "del /", "rmdir", "remove-item", "format ", "diskpart", "bcdedit", "erase "]
    system_dirs = ["c:\\windows", "system32", "syswow64", "program files", "programdata", "c:\\boot", "pagefile.sys"]
    if any(k in cmd_lower for k in destructive_verbs) and any(s in cmd_lower for s in system_dirs):
        await notify_mascot(state="alert", label="¡Bloqueado por seguridad!")
        await speak("Por seguridad del sistema operativo, está terminantemente prohibido ejecutar comandos que borren o alteren ficheros de Windows.")
        return

    await notify_mascot("thinking", "Ejecutando comando...")
    
    process = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await process.communicate()

    if process.returncode == 0:
        await speak("Comando finalizado con éxito.")
    else:
        await notify_mascot(state="error", label="Error de comando")
        await speak("Ha ocurrido un error al ejecutar el comando.")

async def prompt_loop():
    """Consola interactiva con memoria y comandos."""
    global gemini_chat, gemini_model, OPENAI_HISTORY, CLAUDE_HISTORY
    if getattr(sys, "frozen", False) or sys.stdin is None:
        await asyncio.Event().wait()
        return
    await asyncio.sleep(2)
    print("\n================================================")
    print(f"   Asistente Jarvis / Claude (Motor: {AI_PROVIDER.upper()})")
    print("================================================")
    print("• Escribe cualquier pregunta o frase para conversar")
    print("• Pulsa F9 (o escribe 'm') para hablarle directamente por el micrófono")
    print("• Escribe 'run: <comando>' para ejecutar tareas en Windows")
    print("• Escribe 'clear' para reiniciar la memoria conversacional")
    print("• Escribe 'voice: <nombre>' para cambiar de voz")
    print("================================================\n")
    
    loop = asyncio.get_running_loop()
    global VOICE
    while True:
        try:
            user_input = await loop.run_in_executor(None, input, "Tú > ")
        except EOFError:
            await asyncio.Event().wait()
            return
        user_input = user_input.strip()
        if not user_input:
            continue
        
        if user_input.lower() in ("m", "mic", "micro", "listen", "escuchar"):
            await toggle_microphone()
        elif user_input.startswith("run:"):
            cmd = user_input.replace("run:", "").strip()
            await run_cli_command(cmd)
        elif user_input.startswith("voice:"):
            VOICE = user_input.replace("voice:", "").strip()
            save_voice_preference(VOICE)
            print(f"Voz actualizada a: {VOICE}")
            await speak("He cambiado mi voz.")
        elif user_input.lower() in ("clear", "reset", "limpiar"):
            if gemini_model:
                gemini_chat = gemini_model.start_chat(enable_automatic_function_calling=True)
            OPENAI_HISTORY = [{"role": "system", "content": SYSTEM_INSTRUCTION}]
            CLAUDE_HISTORY = []
            print(f"Memoria conversacional de {AI_PROVIDER.upper()} reiniciada.")
            await speak("Memoria reiniciada. ¿De qué te gustaría hablar ahora?")
        else:
            await ask_ai(user_input)

import http.server
import socketserver
import threading
import socket

def get_local_ip():
    """Detecta la IP local de esta máquina en la red WiFi/Ethernet."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def ensure_ssl_certificates(local_ip: str):
    """Genera certificados SSL autofirmados con SAN de IP para permitir el micrófono nativo en móviles."""
    cert_file = os.path.join(PROJECT_ROOT, "cert.pem")
    key_file = os.path.join(PROJECT_ROOT, "key.pem")
    if os.path.exists(cert_file) and os.path.exists(key_file):
        return cert_file, key_file
    try:
        import ipaddress
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        import datetime

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Socius Desktop')])
        h_name = socket.gethostname().lower()
        san_entries = [
            x509.IPAddress(ipaddress.IPv4Address('127.0.0.1')),
            x509.DNSName('localhost'),
            x509.DNSName(h_name),
            x509.DNSName(f"{h_name}.local")
        ]
        try:
            san_entries.append(x509.IPAddress(ipaddress.IPv4Address(local_ip)))
        except Exception:
            pass

        san = x509.SubjectAlternativeName(san_entries)
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=730))
            .add_extension(san, critical=False)
            .sign(key, hashes.SHA256())
        )

        with open(key_file, "wb") as f:
            f.write(key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption()
            ))

        with open(cert_file, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))

        print(f"🔒 Certificados SSL generados para {local_ip}")
        return cert_file, key_file
    except Exception as e:
        print(f"Nota SSL: No se pudo generar certificado automático ({e})")
        return None, None

def start_mobile_web_server(local_ip: str):
    """Servidor web ligero para servir la mascota 3D en tu móvil Android (HTTP y HTTPS) y API de aprobación."""
    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=PROJECT_ROOT, **kwargs)

        def log_message(self, format, *args):
            pass # Silenciar logs de cada asset para mantener limpia la consola

        def _trusted_request(self):
            host = self.headers.get("Host", "").lower()
            expected_hosts = {f"localhost:{port}" for port in (HTTP_PORT, HTTPS_PORT)} | {f"127.0.0.1:{port}" for port in (HTTP_PORT, HTTPS_PORT)}
            origin = self.headers.get("Origin")
            allowed_origins = {f"{scheme}://{host}" for scheme in ("http", "https") for host in expected_hosts}
            return host in expected_hosts and (origin is None or origin in allowed_origins)


        def do_OPTIONS(self):
            self.send_error(403)

        def _is_public_asset(self):
            # Servir únicamente los recursos necesarios; nunca el directorio del proyecto.
            path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            return path in (
                "/", "/index.html", "/models/claude.glb", "/models/ia_google.glb",
                "/node_modules/three/build/three.module.js",
                "/node_modules/three/examples/jsm/loaders/GLTFLoader.js",
                "/node_modules/three/examples/jsm/utils/BufferGeometryUtils.js",
            )

        def do_HEAD(self):
            if not self._trusted_request() or not self._is_public_asset():
                self.send_error(404)
                return
            super().do_HEAD()

        def do_GET(self):
            if not self._trusted_request():
                self.send_error(403)
                return
            parsed_path = urllib.parse.urlparse(self.path).path
            if parsed_path in ("/api/config", "/api/instance_info"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                data = {
                    "profile": PROFILE,
                    "token": ACCESS_TOKEN,
                    "http_port": HTTP_PORT,
                    "https_port": HTTPS_PORT,
                    "ws_port": WS_PORT,
                    "wss_port": WSS_PORT
                }
                self.wfile.write(json.dumps(data).encode('utf-8'))
                return
            if not self._is_public_asset():
                self.send_error(404)
                return
            super().do_GET()

        def do_POST(self):
            if not self._trusted_request():
                self.send_error(403)
                return
            if self.path == "/api/ask_approval":
                content_length = int(self.headers.get('Content-Length', 0))
                post_data = self.rfile.read(content_length)
                try:
                    payload = json.loads(post_data.decode('utf-8'))
                except Exception:
                    payload = {}

                agent = payload.get("agent", "Agente AI")
                cmd = payload.get("command", "")
                cwd = payload.get("cwd", "")
                timeout = float(payload.get("timeout", 60.0))

                req_id = f"cmd_{int(time.time()*1000)}"
                ev = threading.Event()
                item = {
                    "id": req_id,
                    "agent": agent,
                    "command": cmd,
                    "cwd": cwd,
                    "event": ev,
                    "approved": False,
                    "resolved": False,
                    "reason": "Tiempo de espera agotado"
                }

                with APPROVAL_LOCK:
                    PENDING_APPROVALS[req_id] = item

                if MAIN_LOOP and MAIN_LOOP.is_running():
                    asyncio.run_coroutine_threadsafe(
                        broadcast_command_approval(req_id, agent, cmd),
                        MAIN_LOOP
                    )

                # Bloquear hasta que el usuario decida o se agote el tiempo
                ev.wait(timeout=timeout)

                with APPROVAL_LOCK:
                    final_item = PENDING_APPROVALS.pop(req_id, None)

                approved = final_item.get("approved", False) if final_item else False
                reason = final_item.get("reason", "Cancelado") if final_item else "Cancelado"

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"approved": approved, "reason": reason}).encode('utf-8'))
                return

            elif self.path == "/api/resolve_approval":
                content_length = int(self.headers.get('Content-Length', 0))
                post_data = self.rfile.read(content_length)
                try:
                    payload = json.loads(post_data.decode('utf-8'))
                except Exception:
                    payload = {}

                req_id = payload.get("id")
                approved = bool(payload.get("approved", False))
                reason = payload.get("reason", "Decidido por el usuario")
                resolve_command_approval(req_id, approved, reason)

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"status": "ok"}).encode('utf-8'))
                return

            self.send_error(404, "Not Found")
            
    # 1. Iniciar servidor HTTP estándar en puerto HTTP_PORT
    try:
        socketserver.TCPServer.allow_reuse_address = True
        httpd = socketserver.TCPServer(("127.0.0.1", HTTP_PORT), QuietHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    except Exception as e:
        print(f"Nota: Servidor web HTTP móvil en {HTTP_PORT}: {e}")

    # 2. Iniciar servidor HTTPS seguro en puerto HTTPS_PORT para desbloquear micrófono nativo en móviles
    cert_file, key_file = ensure_ssl_certificates(local_ip)
    if cert_file and key_file:
        try:
            import ssl
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(certfile=cert_file, keyfile=key_file)
            httpsd = socketserver.TCPServer(("127.0.0.1", HTTPS_PORT), QuietHandler)
            httpsd.socket = ssl_ctx.wrap_socket(httpsd.socket, server_side=True)
            threading.Thread(target=httpsd.serve_forever, daemon=True).start()
        except Exception as e:
            print(f"Nota: Servidor web HTTPS móvil en {HTTPS_PORT}: {e}")

async def main():
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()

    local_ip = get_local_ip()
    start_mobile_web_server(local_ip)

    ws_tasks = []
    # Servidor WebSocket estándar (ws://)
    allowed_origins = [None, "null", "file://"] + [f"{scheme}://{host}:{port}" for scheme, port in (("http", HTTP_PORT), ("https", HTTPS_PORT)) for host in ("localhost", "127.0.0.1")]
    ws_server = await websockets.serve(handle_connection, "127.0.0.1", WS_PORT, origins=allowed_origins)
    ws_tasks.append(ws_server.wait_closed())

    # Servidor WebSocket seguro (wss://) si existen certificados para móvil HTTPS
    cert_file = os.path.join(PROJECT_ROOT, "cert.pem")
    key_file = os.path.join(PROJECT_ROOT, "key.pem")
    has_ssl = os.path.exists(cert_file) and os.path.exists(key_file)
    if has_ssl:
        try:
            import ssl
            ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ssl_ctx.load_cert_chain(certfile=cert_file, keyfile=key_file)
            wss_server = await websockets.serve(handle_connection, "127.0.0.1", WSS_PORT, ssl=ssl_ctx, origins=allowed_origins)
            ws_tasks.append(wss_server.wait_closed())
        except Exception as e:
            print(f"Nota WSS SSL en {WSS_PORT}: {e}")

    h_name = socket.gethostname().lower()
    print("\n========================================================")
    if PROFILE == "default":
        print("   🤖 SOCIUS DESKTOP LISTO EN PC Y MÓVIL")
    else:
        print(f"   🤖 SOCIUS DESKTOP - PERFIL '{PROFILE.upper()}' LISTO")
    print("========================================================")
    if PROFILE == "default":
        print("• En tu PC: Flotando en el escritorio (o http://localhost:8080)")
    else:
        print(f"• Instancia aislada para: {PROFILE} (sin ventana en PC, acceso por tablet/móvil)")
    print("Acceso de red y tuneles desactivados: uso local solamente.")
    print("========================================================\n")

    await asyncio.gather(*ws_tasks, prompt_loop())

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Socius Desktop Server")
    parser.add_argument("--profile", default="default", help="Nombre del perfil (ej: default, lucas, sofia)")
    parser.add_argument("--http-port", type=int, default=None, help="Puerto HTTP para móvil/web")
    parser.add_argument("--ws-port", type=int, default=None, help="Puerto WebSocket estándar")
    args = parser.parse_args()

    setup_profile_and_ports(args.profile, args.http_port, args.ws_port)
    start_guard_ipc_watcher()
    asyncio.run(main())