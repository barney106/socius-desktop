#!/usr/bin/env python3
"""
guard_hook.py - Guardián de ejecución de comandos para Mascot & Agentes AI.
Compatible con Antigravity (AGY), Claude Code (CLI), Codex CLI y scripts personalizados.
"""

import sys
import os
import json
import time
import tempfile
import argparse
import urllib.request
import urllib.error

MASCOT_API_URL = "http://127.0.0.1:8080/api/ask_approval"
GUARD_IPC_DIR = os.path.join(tempfile.gettempdir(), "claude_mascot_ipc")

def ask_via_file_ipc(agent: str, command: str, strict: bool, is_antigravity: bool):
    """Canal IPC alternativo mediante archivos para cuando Windows bloquea sockets en sandboxes."""
    try:
        os.makedirs(GUARD_IPC_DIR, exist_ok=True)
    except Exception:
        pass

    req_id = f"ipc_{int(time.time()*1000)}_{os.getpid()}"
    req_file = os.path.join(GUARD_IPC_DIR, f"req_{req_id}.json")
    res_file = os.path.join(GUARD_IPC_DIR, f"res_{req_id}.json")

    try:
        with open(req_file, "w", encoding="utf-8") as f:
            json.dump({
                "id": req_id,
                "agent": agent,
                "command": command,
                "timeout": 60.0
            }, f)
    except Exception as e:
        return None

    # Esperar a que la mascota recoja y responda la solicitud
    start_t = time.time()
    server_picked_up = False

    while time.time() - start_t < 60.0:
        # Si el archivo de respuesta ya fue creado por la mascota
        if os.path.exists(res_file):
            try:
                with open(res_file, "r", encoding="utf-8") as rf:
                    res_data = json.load(rf)
                try:
                    os.remove(res_file)
                except Exception:
                    pass
                return res_data.get("approved", False), res_data.get("reason", "")
            except Exception:
                pass

        # Si tras 2.5s la mascota no ha recogido el archivo req_file, el servidor no está corriendo
        if not server_picked_up:
            if not os.path.exists(req_file):
                server_picked_up = True
            elif time.time() - start_t > 2.5:
                # El servidor no está activo
                try:
                    os.remove(req_file)
                except Exception:
                    pass
                return None

        time.sleep(0.1)

    # Limpieza por timeout
    for p in (req_file, res_file):
        if os.path.exists(p):
            try: os.remove(p)
            except Exception: pass
    return False, "Tiempo de espera agotado"

def parse_input():
    agent_name = "Agente AI"
    command_str = ""
    is_json_hook = False
    is_claude = False

    parser = argparse.ArgumentParser(description="Mascot Command Approval Hook")
    parser.add_argument("--agent", default=None, help="Nombre del agente (Claude Code, Antigravity, etc.)")
    parser.add_argument("--command", default=None, help="Comando a validar")
    parser.add_argument("--strict", action="store_true", help="Bloquear si la mascota no está activa")
    args, unknown = parser.parse_known_args()

    # Si se pasa --command por argumento, se usa directamente sin esperar por stdin
    if args.command:
        command_str = args.command
        agent_name = args.agent or agent_name
        return agent_name, command_str.strip(), False, False, args.strict

    # 1. Intentar leer stdin (cuando el agente invoca el hook pasándole un JSON por pipe cerrado)
    stdin_data = ""
    try:
        if not sys.stdin.isatty():
            stdin_data = sys.stdin.read().strip()
    except Exception:
        pass

    if stdin_data:
        try:
            payload = json.loads(stdin_data)
            is_json_hook = True
            
            # Formato Antigravity (AGY) o Claude Code
            if "toolCall" in payload:
                agent_name = args.agent or "Antigravity (AGY)"
                tool_call = payload.get("toolCall", {})
                tool_args = tool_call.get("args", {})
                command_str = tool_args.get("CommandLine") or tool_args.get("command") or ""
            elif "tool_name" in payload or "tool_input" in payload:
                is_claude = True
                tool_input = payload.get("tool_input", {})
                command_str = tool_input.get("CommandLine") or tool_input.get("command") or ""
                agent_name = args.agent or ("Antigravity (AGY)" if "CommandLine" in tool_input else "Claude Code")
            elif "command" in payload:
                agent_name = payload.get("agent") or args.agent or agent_name
                command_str = payload.get("command", "")
        except Exception:
            # Si no era JSON, tratar el stdin completo como el comando
            command_str = stdin_data

    # Argumentos CLI tienen prioridad sobre lo detectado si se pasaron explícitamente
    if args.agent:
        agent_name = args.agent
    if args.command:
        command_str = args.command

    return agent_name, command_str.strip(), is_json_hook, is_claude, args.strict

def respond(approved: bool, reason: str, is_json_hook: bool):
    if is_json_hook:
        decision = "allow" if approved else "deny"
        output = {"decision": decision}
        if not approved:
            output["reason"] = reason or "Rechazado por el usuario en Claude Mascot."
        print(json.dumps(output))
        sys.exit(0)
    else:
        if approved:
            sys.exit(0)
        else:
            sys.stderr.write(f"\n[GUARDIA] {reason}\n")
            sys.exit(1)

def main():
    try:
        agent, command, is_json_hook, is_claude, strict = parse_input()
    except Exception:
        agent, command, is_json_hook, is_claude, strict = "Agente AI", "", True, False, False

    # Si no hay comando concreto (o es solo espacios), permitir
    if not command:
        respond(True, "Sin comando para verificar.", is_json_hook)

    # 0. Verificación de seguridad proactiva: Bloqueo absoluto de borrado de ficheros de sistema
    cmd_lower = command.lower()
    destructive_verbs = ["del ", "del /", "rmdir", "remove-item", "format ", "diskpart", "bcdedit", "erase "]
    system_dirs = ["c:\\windows", "system32", "syswow64", "program files", "programdata", "pagefile.sys", "bootmgr", "c:\\boot"]
    if any(k in cmd_lower for k in destructive_verbs) and any(s in cmd_lower for s in system_dirs):
        respond(False, "SEGURIDAD CRÍTICA: Comando bloqueado automáticamente. Intento de borrado o alteración de ficheros de sistema o directorios protegidos de Windows.", is_json_hook)

    # Preparar petición a la Mascota
    req_payload = json.dumps({
        "agent": agent,
        "command": command,
        "cwd": os.getcwd()
    }).encode("utf-8")

    req = urllib.request.Request(
        MASCOT_API_URL,
        data=req_payload,
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(req, timeout=65) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            approved = res_data.get("approved", False)
            reason = res_data.get("reason", "Acción bloqueada por el usuario.")
            respond(approved, reason, is_json_hook)
    except urllib.error.URLError:
        # 1. Intentar por canal IPC de archivos (para sandboxes de Windows con sockets bloqueados)
        ipc_res = ask_via_file_ipc(agent, command, strict, is_json_hook)
        if ipc_res is not None:
            approved, reason = ipc_res
            respond(approved, reason, is_json_hook)

        # 2. Si tampoco hay respuesta por IPC, la mascota no está activa
        if strict:
            respond(False, "La Mascota no está ejecutándose y el modo estricto está activo.", is_json_hook)
        else:
            # Si la mascota no está activa y no es estricto, permitir para no bloquear
            respond(True, "Mascota inactiva, permitido por omisión.", is_json_hook)
    except Exception as e:
        # En caso de error inesperado o timeout cuando no es estricto, no bloquear herramientas
        if strict:
            respond(False, f"Error o tiempo de espera agotado: {e}", is_json_hook)
        else:
            respond(True, f"Error ignorado en modo permisivo: {e}", is_json_hook)

if __name__ == "__main__":
    main()
