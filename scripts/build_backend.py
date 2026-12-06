"""
Script de automatización para compilar el backend de Socius Desktop
a un binario .exe 100% silencioso y sin ventana de consola (--noconsole).
"""
import os
import sys
import subprocess
import shutil

def main():
    print("=======================================================")
    print("  Compilando Backend Silencioso: socius-server.exe")
    print("=======================================================")

    # 1. Asegurar PyInstaller
    try:
        import PyInstaller
        print(f"[OK] PyInstaller detectado ({PyInstaller.__version__})")
    except ImportError:
        print("[INFO] Instalando PyInstaller...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    scripts_dir = os.path.dirname(os.path.abspath(__file__))
    project_dir = os.path.dirname(scripts_dir)
    server_script = os.path.join(scripts_dir, "server.py")
    dist_dir = os.path.join(project_dir, "dist", "server")

    # Comando PyInstaller con flag --noconsole para cero ventanas CMD
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name=socius-server",
        "--noconsole",          # <- CERO VENTANA DE COMANDOS (100% Silencioso)
        "--clean",
        "--onedir",             # Modo carpeta para carga ultra-rápida sin descomprimir en temp
        "--distpath=" + dist_dir,
        "--workpath=" + os.path.join(project_dir, "build"),
        "--collect-data=edge_tts",
        "--hidden-import=engineio.async_drivers.threading",
        "--hidden-import=websockets.legacy",
        "--hidden-import=websockets.legacy.server",
        server_script
    ]

    print("[INFO] Ejecutando compilación con PyInstaller...")
    subprocess.check_call(cmd)
    
    print("\n[ÉXITO] socius-server.exe generado en:")
    print(os.path.join(dist_dir, "socius-server", "socius-server.exe"))

if __name__ == "__main__":
    main()
