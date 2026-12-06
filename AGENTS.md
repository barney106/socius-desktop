# Guía de Arquitectura y Directrices para Agentes (AGENTS.md)
> **Nota de actualización:** las secciones sobre acceso remoto, liberación automática de puertos y cierre de procesos son históricas. El servidor escucha en localhost, requiere un token para WebSocket, no termina procesos para liberar puertos y el túnel está desactivado. Consulta README.md y el código para el comportamiento vigente.
**Socius Desktop (Asistente y Compañero Virtual 3D)**

Este documento contiene el mapa técnico completo, convenciones y directrices de desarrollo para el proyecto **Socius Desktop** (anteriormente conocido como Claude Mascot). Los agentes deben consultar este archivo como fuente de verdad para evitar lecturas redundantes y ahorrar tokens.

---

## 1. Visión General del Proyecto

Un asistente virtual de escritorio flotante, ligero y transparente para Windows (**Socius Desktop**, del latín *socius*: compañero, aliado), diseñado para acompañar y supervisar ejecuciones de CLI de IA (Antigravity, Claude Code, Codex, terminal) y controlar el sistema por voz a coste cero de tokens de animación/audio.

* **Frontend:** Electron (ventana transparente frameless `330x580`) + Three.js (renderizado 100% 3D procedural del bot voxel `models/claude.glb` o el orbe tech `models/ia_google.glb`).
* **Backend:** Python asíncrono (`scripts/server.py` o binario silencioso compilado `socius-server.exe`) con WebSocket (`ws://localhost:8765`), síntesis de voz en tiempo real con `edge-tts` (gratuito) y servidor HTTP/IPC para el Guardián de Comandos (`http://127.0.0.1:8080`).

---

## 2. Mapa de Ficheros y Responsabilidades

| Fichero | Rol / Responsabilidad |
| :--- | :--- |
| [main.js](main.js) | Configuración de ventana Electron (`transparent: true`, `frame: false`, `alwaysOnTop: true`), atajos globales (`F9`, `Alt+M`), menú contextual de clic derecho y auto-lanzador de `socius-server.exe` en producción. |
| [index.html](index.html) | Vista principal 100% 3D: Canvas Three.js WebGL, interfaz de usuario (`#toolbar`, `#chat-box`, `#personality-menu`, `#approval-modal`), análisis de audio para lipsync. |
| [scripts/server.py](scripts/server.py) | Cerebro backend: WebSocket en `8765`, auto-liberación de puertos huérfanos (8765/8080), TTS Edge-TTS (`es-MX-JorgeNeural`/`es-ES-AlvaroNeural`), STT con SpeechRecognition, 21 herramientas nativas de Windows (control de ratón, teclado, capturas de pantalla reales, ventanas activas, búsqueda web en segundo plano `search_web_data`), endpoints HTTP Guardián (`/api/ask_approval`). |
| [dev_start.bat](dev_start.bat) | Lanzador de desarrollo: inicia el servidor y la interfaz con consolas visibles para depurar. |
| [dev_stop.bat](dev_stop.bat) | Cierre rápido unificado: liquida ambos procesos (interfaz + backend) y libera los puertos 8765 y 8080 al instante. |
| [tunnel_start.bat](tunnel_start.bat) | Conexión remota 1-clic con Cloudflare Tunnel: descarga automática de `cloudflared.exe` si no existe y publica el puerto `8080` (HTTP + WebSockets) con SSL oficial gratuito para móviles fuera de la LAN. |
| [ACCESO_REMOTO.md](ACCESO_REMOTO.md) | Guía exhaustiva de conectividad móvil y remota: Cloudflare Tunnel (1 clic), Tailscale (Mesh VPN), mDNS local (`.local`) y Port Forwarding router NAT. |
| [scripts/build_backend.py](scripts/build_backend.py) | Script de compilación de `server.py` con PyInstaller a `socius-server.exe` silencioso (`--noconsole`). |
| [installer.iss](installer.iss) | Script de Inno Setup para generar el instalador distribuible `SociusDesktop_Setup_v1.0.0.exe`. |
| [scripts/guard_hook.py](scripts/guard_hook.py) | Script interceptor de comandos para Antigravity/Claude Code. Comunica con Socius vía HTTP o `%TEMP%/claude_mascot_ipc`. Devuelve `{"decision": "allow"}`. |
| [iniciar_perfil.bat](iniciar_perfil.bat) | Lanzador headless de instancias secundarias aisladas para familiares/hijos sin abrir ventana en PC. |
| [detener_perfil.bat](detener_perfil.bat) | Cierre limpio de una instancia/perfil específico liberando únicamente sus puertos. |
| [perfiles_activos.bat](perfiles_activos.bat) | Panel de consola que lista todos los perfiles, estado (`ACTIVO`/`DETENIDO`), puertos y URLs de conexión para tablets. |
| [iniciar_ventana_perfil.bat](iniciar_ventana_perfil.bat) | (Opcional) Abre una ventana flotante de Electron en el PC para un perfil secundario específico. |
| [MULTI_INSTANCIAS.md](MULTI_INSTANCIAS.md) | Guía exhaustiva de despliegue multi-instancia y perfiles para familias, aulas y uso simultáneo. |
| [settings.json](settings.json) | Persistencia de configuración local (`{"personality": "..."}`). |
| [models/claude.glb](models/claude.glb) | Malla 3D del bot voxel Claude (`Claude_Bot.001`, `Claude_Eye_L.001`, `Claude_Eye_R.001`). |
| [models/ia_google.glb](models/ia_google.glb) | Malla 3D del orbe tecnológico Gemini (`Sphere` cuerpo metálico, `Sphere.001` visor reactivo). |
| [memory/global.md](memory/global.md) | Memoria global compartida: proyectos activos, peticiones pendientes, perfil y notas comunes a todos los roles. |
| [memory/roles/dev.md](memory/roles/dev.md) | Memoria específica del Senior Dev: arquitectura, stack, decisiones técnicas y pair programming. |
| [memory/roles/english_teacher.md](memory/roles/english_teacher.md) | Memoria específica del Profesor de Inglés: historial de lecciones, vocabulario, modismos y corrección. |
| [memory/roles/french_teacher.md](memory/roles/french_teacher.md) | Memoria específica del Profesor de Francés: historial de lecciones, vocabulario, fonética y corrección en español. |
| [.env](.env) | Claves de API (`GEMINI_API_KEY`, `OPENAI_API_KEY`, etc.), proveedor (`AI_PROVIDER`), modelo activo y personalidad por defecto. |

---

## 3. Capas de Ventana, Reglas de Clics, Arrastre y Click-Through (CRÍTICO)

Para evitar que la ventana transparente de Electron bloquee los clics a las aplicaciones, carpetas o iconos del escritorio situados por debajo:

1. **Click-Through Inteligente en Áreas Transparentes (`setIgnoreMouseEvents`):**
   * Por defecto, la ventana opera con `mainWindow.setIgnoreMouseEvents(true, { forward: true })`.
   * Gracias a `{ forward: true }`, Windows permite que cualquier clic en el espacio vacío transparente atraviese la ventana y accione directamente las aplicaciones del fondo (navegador, VS Code, iconos del escritorio).
   * Al mover el cursor, un **Raycaster Three.js** en `index.html` comprueba en tiempo real si el ratón está sobre la malla 3D de la mascota (`isOver3DModel`) o sobre elementos de UI (`#ui-container`, `#toolbar`, `#chat-box`, `#personality-menu`).
   * Si está sobre la mascota o UI: emite `ipcRenderer.send('set-ignore-mouse-events', false)`. La mascota y los botones se vuelven interactivos de inmediato.
   * Si sale hacia el espacio transparente: emite `ipcRenderer.send('set-ignore-mouse-events', true, { forward: true })`.
2. **`html, body`:** Dimensiones explícitas `width: 100vw; height: 100vh;` con `-webkit-app-region: no-drag;` para no interferir con el paso de clics de Windows DWM.
3. **Capa de Arrastre Inteligente (`#drag-surface`):**
   * En reposo tiene `pointer-events: none;` para no atrapar clics en el vacío.
   * Se activa dinámicamente (`.active-drag` con `pointer-events: auto; cursor: grab;`) **únicamente** cuando el cursor está sobre la silueta del modelo 3D.
   * Arrastre mediante IPC fluido (`ipcRenderer.send('window-drag')` en `main.js`).
4. **Canvas 3D (`#canvas-3d`):**
   * `position: absolute; top: 0; left: 0; width: 100vw; height: 100vh; pointer-events: none; z-index: 1;`.
5. **Contenedor UI (`#ui-container`):**
   * `z-index: 100; pointer-events: none;` para situarse siempre por encima sin capturar clics fuera de los botones.
6. **Elementos Interactivos (`#toolbar`, `#chat-box`, `#personality-menu`, `#approval-modal`):**
   * `pointer-events: auto;` para recibir clics y eventos de ratón con normalidad.
   * Durante el arrastre (`isWindowDragging`) o mientras un menú, chat o modal esté abierto, `setIgnoreMouseEvents(false)` se mantiene bloqueado para una interacción perfecta.

---

## 4. Voces TTS Neuronales (Habladores), Personalidades y Pipeline de Síntesis de Ultra-Baja Latencia

El sintetizador de voz utiliza **Edge-TTS** con pre-limpieza estricta de markdown y código (`clean_text_for_tts`) para evitar pausas mecánicas y deletreo robótico de caracteres. Además, el usuario puede elegir cualquier hablador de forma independiente o por voz/menú:

| ID Voz | Nombre Mostrado | Género / Acento | Tono y Características |
| :--- | :--- | :--- | :--- |
| `es-MX-JorgeNeural` | **Jorge (⭐ Recomendada)** | Masculina (México) | **Ultra-natural, cálida, conversacional y humana (cero robótica).** |
| `es-ES-AlvaroNeural` | **Álvaro** | Masculina (España) | **Voz clásica y formal de Jarvis.** |
| `es-ES-XimenaNeural` | **Ximena** | Femenina (España) | Muy natural, expresiva, moderna y fluida. |
| `fr-FR-HenriNeural` | **Henri (Français 🇫🇷)** | Masculina (Francia) | **Voz nativa francesa clara, elegante, culta y pedagógica.** |
| `es-MX-DaliaNeural` | **Dalia** | Femenina (México) | Suave, empática, tranquila y agradable (*modo zen*). |
| `en-US-GuyNeural` | **Guy (Internacional 🌐)** | Masculina (Inglés US) | Fluida, profesional, natural y moderna en inglés internacional. |

Catálogo simétrico y cuadrado de **6 voces en rejilla 2x3**, perfectamente alineado sin botones huérfanos.

### Pipeline de Síntesis por Oraciones y Ultra-Baja Latencia (Cero Retardo):
Para eliminar la brecha entre la generación inmediata del texto por la IA y el inicio del audio:
1. **Eliminación de esperas artificiales:** Se eliminaron los retardos fijos `sleep(0.4)` previos a la síntesis.
2. **Pipelining por fragmentos (`split_sentences_for_speech`):**
   * El texto de la respuesta se divide en oraciones naturales e independientes.
   * La **primera oración** (8-12 palabras) se sintetiza inmediatamente en ~200-300ms y se envía al cliente de inmediato (`append_queue: false`).
   * El avatar 3D comienza a hablar y gesticular casi al instante (reduciendo el TTFB un 85-90%).
   * Mientras la primera oración suena por los altavoces durante 2-3 segundos, una tarea en segundo plano sintetiza secuencialmente las oraciones restantes y las emite con `append_queue: true`.
3. **Reproductor en cola sin pausas (`audioQueue` en `index.html`):**
   * El cliente reproduce los fragmentos consecutivamente de forma fluida mediante `voicePlayer.onended`, manteniendo el lipsync y el estado `speaking` activo de principio a fin.
   * Si el usuario interrumpe o activa el micrófono, la cola se vacía (`stopAndClearAudio()`) y la síntesis en segundo plano se cancela al instante (`IS_SPEAKING = False`).
4. **Velocidad de síntesis ágil:** Parámetro `rate="+5%"` en Edge-TTS para una entonación viva, dinámica y menor duración de síntesis.

### Catálogo de 10 Roles y Especialidades (Desacoplados de la Voz):
1. **`standard` (Jarvis Clásico):** Asistente formal, culto y eficiente.
2. **`natural` (Jarvis Natural ⭐):** Compañero empático, humano y conversacional.
3. **`dev` (Senior Dev / Pair Programmer ⭐):** Arquitecto de software senior y sparring técnico para debatir planes de desarrollo, arquitectura, refactorizaciones y diseño de software.
4. **`chill` (Colega Colega):** Relajado, amigable, buena onda y cero estrés.
5. **`cyberpunk` (Hacker Cyberpunk):** Netrunner clandestina, fría y táctica.
6. **`scientist` (Científica / Tech Lead):** Rigurosa, analítica y experta en sistemas y computación.
7. **`gamer` (Gamer / Streamer):** Hiper-enérgico, entusiasta del hardware y videojuegos.
8. **`zen` (Mentora Zen):** Sabia, serena, pausada y enfocada en paz mental.
9. **`english_teacher` (Profesor de Inglés):** Compañero pedagógico bilingüe (ES/EN) para practicar conversación cotidiana, modismos y corrección amigable. **Regla estricta: Todas las correcciones gramaticales, explicaciones de errores y aclaraciones de vocabulario se imparten obligatoriamente en español** para máxima claridad.
10. **`french_teacher` (Profesor de Francés):** Compañero pedagógico bilingüe (ES/FR) para practicar conversación cotidiana, fonética y corrección constructiva. **Regla estricta: Todas las correcciones gramaticales, explicaciones de errores y aclaraciones de vocabulario se imparten obligatoriamente en español** para máxima claridad.

> **Clarificación Conceptual (Roles vs. Voces):** Las personalidades actúan fundamentalmente como **roles de trabajo y especialidades del asistente** (Dev, Profesor, Asistente General, Netrunner, etc.), mientras que las **voces TTS** (Habladores) son la expresión acústica independiente. La selección de rol NO altera la voz activa. Persistencia independiente de voz en `settings.json` (`"voice": "..."`) y de rol en (`"personality": "..."`). Ambos se configuran libremente desde el menú `🎭`, clic derecho o por voz.

---

## 5. Modelos 3D y Animación Procedural en Three.js

* **Selector de Avatar Dual (`claude` vs `gemini`):** Se puede alternar entre el bot voxel Claude y el orbe tech Gemini desde el menú `🎭`, clic derecho o por voz (*«Ponte a Gemini»* / *«Ponte a Claude»*). Persiste en `settings.json` (`"avatar_model"`).
* **Comportamiento 3D de Claude (`claude.glb`):**
  * Control de escala Y en ojos reales (`Claude_Eye_L.001` y `Claude_Eye_R.001`) con parpadeo automático cada 3.6s.
  * Squash & Stretch elástico sincronizado con el volumen de audio en `speaking`.
* **Comportamiento 3D de Gemini (`ia_google.glb`):**
  * **Chasis `Sphere` con Identidad Google Gemini:** El gris acero apagado se sustituye proceduralmente por acabados oficiales de Gemini:
    * **Azul Cósmico Gemini (Oficial / por defecto):** Titanio espacial índigo profundo (`#141d33`, metalness: `0.85`, roughness: `0.22`) con capa de laca *clearcoat*.
    * **Blanco Cerámico Pixel:** Acabado porcelana tecnológico Google Pixel (`#e2e8f0`).
    * **Negro Obsidiana:** Titanio espacial oscuro (`#0a0d14`).
    * Se puede alternar entre ellos con la tecla `9` o desde el menú contextual de clic derecho.
  * **Orbe Tecnológico Rígido:** No se deforma con squash & stretch elástico como Claude; mantiene su volumen esférico metálico sólido y levita con pulsos magnéticos.
  * **Lente Óptico y Visor Reactivo Procedural 512x512 en `Sphere.001`:**
    * Mapeo UV planar frontal generado dinámicamente centrado en `(0.5, 0.5)` sin distorsión.
    * Anillos ópticos HUD y diales de precisión de apertura giratorios en contrarrotación con 16 marcas de escala periférica.
    * Núcleo icónico con la **Estrella Cuadrangular Oficial de Google Gemini (✦)** que pulsa y se expande en tiempo real con el volumen de la voz.
    * Arco de reflejo especular de cristal curvado (lente de cámara premium) que aporta volumen y profundidad tridimensional.
    * Transición cromática rítmica en habla:
      * `Hablando_01`: Verde Esmeralda Neón (`#00e676`) + Verde Menta + Fotón central blanco.
      * `Hablando_02`: Azul Cian Eléctrico Google Gemini (`#00b0ff`) + Azul Royal.
    * `PointLight` frontal dedicada que proyecta la luz dinámica activa sobre el chasis metálico exterior.
* **Estados Cinemáticos:**
  * `idle`: Levitación suave con respiración senoidal.
  * `listening`: Inclinación hacia delante atenta al micro (`rotation.x: 0.18`).
  * `thinking`: Bote rápido y balanceo curioso.
  * `working` / `tool`: Vaivén concentrado de trabajo.
  * `happy` / `success`: Bote alegre de tarea completada.
  * `error` / `alert`: Sacudida lateral rápida en alerta.

---

## 6. Guardián de Comandos, Borrado Seguro a la Papelera y Protección Crítica del Sistema

* **Guardián de Comandos (`scripts/guard_hook.py`):** Intercepta herramientas de ejecución de comandos (`run_command`, CLI, Claude Code). Incluye filtro proactivo que bloquea en el acto cualquier comando destructivo dirigido a rutas de Windows o unidades completas (`C:\Windows`, `System32`, `pagefile.sys`, etc.).
* **Modo Permisivo (Fail-Safe):** Si el servidor de la mascota NO está ejecutándose y no es modo estricto, `scripts/guard_hook.py` devuelve `{"decision": "allow"}` con `exit 0` para NO romper el entorno de desarrollo del agente.
* **Borrado Seguro a la Papelera de Reciclaje (`recycle_file_or_folder`):**
  * **Cero Borrado Permanente:** Todo borrado de archivos o carpetas se realiza **exclusivamente enviándolos a la Papelera de Reciclaje de Windows** (mediante la API nativa de Shell `Microsoft.VisualBasic.FileIO.FileSystem::DeleteFile/DeleteDirectory` con `SendToRecycleBin` o `send2trash`), permitiendo recuperarlos o restaurarlos en cualquier momento.
  * **Confirmación Previa Obligatoria (`confirmed=False`):** Cuando el usuario pide borrar un archivo o carpeta, el asistente **localiza el elemento y solicita confirmación explícita previa** (*«¿Estás seguro de que quieres enviar [archivo] a la papelera de reciclaje? Confírmamelo para proceder»*). Solo tras la confirmación afirmativa del usuario se ejecuta con `confirmed=True`.
* **Prohibición Absoluta de Borrado de Ficheros de Sistema (En Todas las Personalidades):**
  * Incluida en `COMMON_TOOL_GUIDE` e inyectada en **todos los roles y modelos**: *"NO PUEDO BORRAR FICHEROS DE SISTEMA NI FICHEROS QUE DEJEN INSERVIBLE EL PC"*.
  * Blindaje programático duro con `is_system_or_critical_path()` que bloquea de raíz cualquier intento sobre `C:\Windows`, `System32`, `SysWOW64`, `Program Files`, `ProgramData`, raíces de unidad (`C:\`, `D:\`), `bootmgr`, drivers (`.sys`, `.drv`) o ficheros del registro, negándose rotundamente con aviso de seguridad.
* **Regla Global de Honestidad y Veracidad Estricta (Cero Alucinaciones):**
  * Aplicada en `COMMON_TOOL_GUIDE` a **todos los roles y proveedores de IA**.
  * El asistente tiene terminantemente prohibido asumir o fingir el éxito de una acción. Si una herramienta falla o no encuentra un ejecutable (ej. una app no instalada), debe comunicarlo con total honestidad y claridad al usuario basándose en el resultado real de la herramienta.
  * `open_app` cuenta con resolución multi-vía: URI/Store UWP nativa (WhatsApp `whatsapp:`, Spotify `spotify:`), búsqueda en accesos directos del Menú Inicio (`.lnk`), ejecutables en `PATH` y respaldo web honesto si no está instalado.

---

## 7. Compañero Móvil Web y Enrutamiento Selectivo de Audio

Cuando se accede a Socius Desktop desde el navegador de un smartphone (`http://<IP_PC>:8080` o `https://<IP_PC>:8443`):
1. **Doble Puerto HTTP y HTTPS Seguro:** `server.py` sirve en paralelo HTTP estándar (`:8080` / `ws://8765`) y HTTPS seguro (`:8443` / `wss://8766`) con certificados SSL autogenerados con SAN de IP. Al entrar por HTTPS o habilitar la flag en Chrome (`chrome://flags/#unsafely-treat-insecure-origin-as-secure`), el navegador móvil reconoce el contexto seguro y desbloquea el micrófono nativo del teléfono (`🎤`).
2. **Detección de Entorno y Responsive:** `!isElectron` activa `body.in-browser` (fondo radial tech, contenedor centrado con max-width 440px, botones táctiles de 36px, sin botón de cierre de ventana ni drag de escritorio, e input a 16px para evitar auto-zoom en iOS Safari/Android Chrome). El evento `window.resize` reajusta cámara y canvas Three.js dinámicamente al rotar la pantalla.
3. **Desbloqueo de Audio Táctil:** El evento `touchstart` / `click` inicial desbloquea la política de *autoplay* de Safari/Chrome móvil (`audioCtx.resume()` y `voicePlayer.play()`).
4. **Enrutamiento Selectivo de Voz (PC Silencioso, Audio en el Móvil):**
   * En `server.py`, `notify_mascot(..., target_client=websocket)` envía el payload con audio base64 **únicamente al socket del móvil solicitante**.
   * El cliente de escritorio (Electron) recibe el evento de estado `speaking` **sin audio**, reproduciendo la animación visual del avatar 3D en riguroso silencio sin sonar por los altavoces de la habitación.
5. **Doble Modo de Micrófono Web / Móvil:**
   * **Micro del Teléfono (`🎤`):** Instanciación limpia bajo demanda de Web Speech API (`SpeechRecognition`) en cada pulsación para evitar bugs de `InvalidStateError` en WebKit/Chromium. Activa el estado `listening` en el modelo 3D en tiempo real.
   * **Micro Remoto del PC (`🖥️`):** Botón complementario visible en web que permite activar a distancia el micrófono de sala del ordenador (`toggle_listen` con `MIC_ORIGIN_CLIENT`) y recibir la respuesta sintetizada de vuelta en el móvil.
   * **Respaldo Inteligente por Bloqueo HTTP:** Si el navegador móvil deniega el micro debido a restricciones de seguridad en orígenes HTTP no seguros (`isSecureContext === false`), Socius avisa de inmediato, resalta el micro del PC (`🖥️`) y abre el campo de chat enfocado para aprovechar el dictado por voz del teclado nativo (Gboard / iOS) que opera con total precisión sin restricciones de navegador.
6. **Retorno Sincronizado a Idle (Cero Saltitos Residuales en PC):**
   * El evento `speech_ended` emitido por el reproductor del móvil al terminar de hablar se retransmite a través del WebSocket hacia el cliente Electron para devolver inmediatamente el avatar del PC a estado `idle`.
   * Además, se incluye un temporizador de seguridad de doble capa (`duration` estimada en `server.py` e `index.html`) para evitar que el avatar del escritorio quede atascado en bucle cinemático de habla.
7. **Acceso Sin IP y Fuera de la Red Local ([ACCESO_REMOTO.md](ACCESO_REMOTO.md)):**
   * **Opción 1: Cloudflare Tunnel (Oficial / 1 Clic con `tunnel_start.bat`):** Genera un túnel saliente seguro con SSL oficial gratuito, desbloqueando el micrófono móvil (`🎤`) sin avisos de seguridad y sin abrir puertos en el router.
   * **Opción 2: Red Privada Mesh (Tailscale):** VPN segura punto a punto para acceder mediante IP virtual (`100.x.y.z:8080`) sin exponer enlaces públicos.
   * **Opción 3: Nombre de host local mDNS:** Acceso directo en la misma red Wi-Fi sin escribir la IP numérica: `http://<hostname>.local:8080`.
   * **Opción 4: Port Forwarding NAT clásico:** Apertura manual de puerto `8080` en router hacia IP local fija + DDNS.

---

## 8. Sistema de Memoria Persistente en Markdown

Socius cuenta con un sistema de memoria jerárquica en archivos Markdown locales (`memory/`) con coste prácticamente nulo de tokens:
1. **Memoria Global Compartida (`memory/global.md`):** Accesible por **cualquiera de los 9 roles**. Mantiene el registro de proyectos activos, peticiones pendientes, perfil del usuario y notas globales.
2. **Memoria Específica de Rol (`memory/roles/<role_id>.md`):**
   * `dev.md`: Stack técnico de proyectos, decisiones de arquitectura, hojas de ruta y refactorizaciones.
   * `english_teacher.md`: Nivel del alumno, historial de lecciones, vocabulario nuevo/idioms y puntos a reforzar.
3. **Purga Automática FIFO de 30 Días:** Las notas con fecha en formato `- [YYYY-MM-DD]: ...` se limpian automáticamente si superan los 30 días de antigüedad al cargarse, manteniendo el contexto siempre compacto y ligero. Las notas de perfil permanente nunca caducan.
4. **Herramientas de IA y Comandos Directos:**
   * `save_memory_note(note, scope='role'|'global')`: Guarda hechos clave de forma autónoma o cuando el usuario dice *«recuerda que...»*, *«anota que...»*.
   * `get_projects_and_memory_summary()`: Resumen rápido de proyectos y tareas pendientes cuando el usuario pregunta *«¿qué proyectos tenemos pendientes?»*, *«¿qué recuerdas?»*.
5. **Privacidad en Git y Creación Automática desde Cero:**
   * La carpeta `memory/` está listada en `.gitignore` para que las notas privadas, proyectos y registros del usuario **nunca** se sincronicen ni expongan en repositorios Git públicos o remotos.
   * La función `ensure_memory_structure()` en `server.py` genera automáticamente al arrancar la jerarquía de carpetas y las plantillas limpias (`global.md`, `roles/dev.md`, `roles/english_teacher.md`) si no existen, garantizando que el instalador (`installer.iss`) y las instalaciones limpias funcionen desde cero sin configurar nada manualmente.

---

## 9. Arquitectura Multi-Instancia y Perfiles Aislados ([MULTI_INSTANCIAS.md](MULTI_INSTANCIAS.md))

Permite ejecutar de forma simultánea múltiples asistentes Socius para varios miembros de la familia (hijos, pareja) o alumnos en el mismo ordenador host sin interferencias:

1. **Modo Headless / Cero Intrusión en Monitor PC:**
   * Las instancias secundarias se inician con `iniciar_perfil.bat <nombre>` (`python scripts/server.py --profile <nombre>`).
   * No abren ninguna ventana en el monitor del PC, ejecutándose en segundo plano y sirviendo directamente a las tablets o móviles de los niños.
2. **Aislamiento Total de Configuración y Memoria:**
   * Archivo de ajustes propio: `settings_<perfil>.json` (avatar 3D, voz TTS, rol y puertos dedicados).
   * Directorio de memoria Markdown independiente: `memory/profiles/<perfil>/` (`global.md` y `roles/`). Las conversaciones, gustos o notas de los niños jamás se mezclan con los proyectos técnicos o de trabajo del perfil principal.
3. **Mapeo Automático y Persistente de Puertos:**
   * Auto-asignación de puertos libres pares (ej: `8082/8767`, `8084/8769`) guardados en el `settings_<perfil>.json` para que los marcadores o accesos directos de las tablets sigan funcionando siempre.
   * Auto-descubrimiento en el frontend (`index.html`) mediante endpoint `GET /api/config` para emparejar automáticamente la conexión WebSocket (`ws://` o `wss://`).
4. **Liberación Quirúrgica de Puertos:**
   * `free_ports(*ports)` en `server.py` y `detener_perfil.bat <nombre>` solo liberan los puertos asociados al perfil en cuestión, evitando desconectar o reiniciar el asistente del PC o de otros usuarios activos.
   * `perfiles_activos.bat` audita el estado en tiempo real de todos los perfiles configurados.
