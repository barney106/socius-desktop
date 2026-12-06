# Guía de Multi-Instancias y Perfiles Aislados (MULTI_INSTANCIAS.md)
> **Documento histórico:** el acceso desde móviles y otros equipos está desactivado; el servidor solo escucha en el PC local. El cierre de perfiles descrito abajo también ha cambiado: `detener_perfil.bat` indica cómo cerrar la consola manualmente. No sigas estas instrucciones para exponer el servidor.
**Socius Desktop — Asistente y Compañero Virtual 3D**

---

## 🌟 1. ¿Qué es el Sistema Multi-Instancia de Socius?

El sistema de **Multi-Instancias y Perfiles Aislados** permite que **varias personas (hijos, familiares, compañeros de clase o de trabajo)** disfruten de su propio asistente Socius de forma simultánea e independiente desde sus propios dispositivos (**tablets iPad / Android, smartphones, portátiles u otros ordenadores en la misma red**), alimentados por el mismo ordenador principal pero **sin saturar ni abrir ventanas adicionales en la pantalla del PC**.

Cada perfil cuenta con:
* **🤖 Personalidad y Rol independiente:** Un hijo puede tener el rol de *Gamer*, una hija el de *Profesor de Inglés*, y tú en el PC el de *Senior Dev* o *Jarvis Natural*.
* **🎭 Modelo 3D y Voz propia:** Puedes alternar entre el bot voxel *Claude* o el orbe holográfico *Gemini*, con cualquiera de las 6 voces neuronales ultra-naturales (`Jorge`, `Álvaro`, `Ximena`, `Henri`, `Dalia`, `Guy`).
* **🧠 Memoria y Notas aisladas:** Cada perfil tiene su propia carpeta de memoria en Markdown (`memory/profiles/<nombre>/`). Las notas, gustos y temas de conversación de tus hijos nunca se mezclarán con tus proyectos de trabajo o de programación.
* **🌐 Puertos y URL fijas dedicadas:** A cada perfil se le asigna automáticamente un puerto propio no conflictivo (ej. `8082`, `8084`, etc.), lo que permite guardar un marcador directo o acceso directo en la pantalla de inicio de la tablet para entrar siempre con un solo toque.

---

## 🚀 2. Inicio Rápido (1 Clic)

### A. Iniciar el perfil de un familiar o hijo (Segundo plano / Headless)

Abre la terminal o haz doble clic en:
```cmd
iniciar_perfil.bat <nombre>
```
*Ejemplo:*
```cmd
iniciar_perfil.bat lucas
```
*(Si no escribes ningún nombre, el script te preguntará amablemente cómo se llama el perfil).*

**¿Qué ocurre al ejecutarlo?**
1. Socius arranca el servidor para ese perfil en una consola independiente en segundo plano.
2. **No se abre ninguna ventana en el monitor de tu PC**, permitiéndote seguir trabajando o jugando sin interrupciones.
3. Muestra en pantalla la dirección de conexión local lista para copiar o teclear en la tablet:
   ```text
   • En móvil o tablet (misma red WiFi):
     👉 Por Nombre (sin IP): http://tu-pc.local:8082
     👉 Por IP local:        http://192.168.1.50:8082
     👉 HTTPS Seguro:        https://192.168.1.50:8445 (¡Micrófono nativo!)
   ```

---

### B. Conectar desde la Tablet o Móvil

1. Asegúrate de que la tablet o teléfono esté conectado a la **misma red Wi-Fi** que el ordenador.
2. Abre Google Chrome, Safari o tu navegador preferido.
3. Escribe la dirección que te indicó la consola, por ejemplo:
   ```text
   http://tu-pc.local:8082
   ```
4. **¡Listo!** El avatar 3D cobrará vida en la pantalla de la tablet, responderá con voz sintetizada ultra-humana y reaccionará en tiempo real.

> [!TIP]
> **Crear Acceso Directo / App en la Tablet:**
> En Chrome o Safari, pulsa en el menú de opciones (tres puntos o botón compartir) y selecciona **«Añadir a la pantalla de inicio»**. Socius se comportará exactamente como una aplicación nativa táctil a pantalla completa.

---

## 📊 3. Comandos y Utilidades de Gestión

| Archivo / Comando | Función |
| :--- | :--- |
| [iniciar_perfil.bat](iniciar_perfil.bat) `[nombre]` | Inicia una instancia headless para ese perfil, auto-asignando puertos libres si es nuevo. |
| [detener_perfil.bat](detener_perfil.bat) `[nombre]` | Detiene de forma limpia el servidor de ese perfil y libera sus puertos específicos, **sin afectar al asistente principal del PC ni a otros perfiles**. |
| [perfiles_activos.bat](perfiles_activos.bat) | Muestra una tabla con todos los perfiles configurados, su estado (`ACTIVO` / `DETENIDO`), sus puertos y la URL de acceso para la tablet. |
| [iniciar_ventana_perfil.bat](iniciar_ventana_perfil.bat) `[nombre]` | *(Opcional)* Si deseas abrir una ventana gráfica flotante de Electron en el propio PC para ese perfil concreto. |
| [dev_start.bat](dev_start.bat) | Inicia el asistente principal (`default`) con ventana flotante en el escritorio del PC (`8080` / `8765`). |
| [dev_stop.bat](dev_stop.bat) | Cierra el asistente principal (`default`) y su ventana de Electron sin interrumpir los perfiles de los niños. |

---

## 🏗️ 4. Arquitectura Técnica y Aislamiento

### Mapeo de Puertos Predeterminado

| Instancia | Puerto HTTP | Puerto WS | Puerto HTTPS | Puerto WSS | Uso Previsto |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`default` (Principal)** | `8080` | `8765` | `8443` | `8766` | Ventana flotante en PC + móvil del usuario principal. |
| **Perfil 1 (ej: `lucas`)** | `8082` | `8767` | `8445` | `8768` | Tablet 1 / Hijo 1. |
| **Perfil 2 (ej: `sofia`)** | `8084` | `8769` | `8447` | `8770` | Tablet 2 / Hija 2. |
| **Perfil `N`** | `8080 + 2N` | `8765 + 2N` | Automático | Automático | Nuevos miembros de la familia o alumnos. |

### Persistencia y Jerarquía de Archivos

```text
claude-mascot/
├── settings.json                   <- Configuración del perfil principal (PC)
├── settings_lucas.json             <- Configuración de Lucas (avatar, voz, rol, puertos)
├── settings_sofia.json             <- Configuración de Sofía (avatar, voz, rol, puertos)
│
├── memory/
│   ├── global.md                   <- Memoria global del perfil principal
│   ├── roles/                      <- Roles del perfil principal
│   │   ├── dev.md
│   │   └── english_teacher.md
│   │
│   └── profiles/                   <- Carpetas completamente aisladas por perfil
│       ├── lucas/
│       │   ├── global.md           <- Gustos, juegos favoritos y notas de Lucas
│       │   └── roles/
│       │       └── gamer.md
│       └── sofia/
│           ├── global.md           <- Gustos, objetivos y notas de Sofía
│           └── roles/
│               └── english_teacher.md
```

### Detección Dinámica de WebSocket en Frontend (`index.html`)

El frontend de Socius incluye un algoritmo de auto-descubrimiento en `connectWS()`:
1. Si se le pasa `?ws=...` en la URL (como hace `iniciar_ventana_perfil.bat`), se conecta directamente a ese puerto.
2. Si se accede desde un navegador web en un puerto HTTP personalizado (ej. `http://...:8082`), realiza una consulta ultraligera a `GET /api/config`.
3. El backend responde con el puerto WebSocket correspondiente (`ws_port: 8767`).
4. Si la consulta fallara, cuenta con un cálculo heurístico de respaldo automático `8765 + (locPort - 8080)`.

---

## 🔒 5. Privacidad y Seguridad

1. **Protección en Git (`.gitignore`):**
   Tanto la carpeta `memory/` como todos los archivos `settings*.json` están incluidos en `.gitignore`. Las conversaciones, notas íntimas, progresos académicos y configuraciones de tu familia **nunca se subirán ni expondrán en repositorios de código**.
2. **Guardián de Comandos Aislado:**
   El vigilante de interceptación de comandos de consola del PC (`guard_hook.py`) solo opera con el perfil principal (`default`), garantizando que las consultas de las tablets de los niños nunca autoricen ni interfieran con herramientas del sistema operativo.
3. **Liberación Quirúrgica de Puertos:**
   Cada script de inicio y detención solo actúa sobre los puertos exactos de la instancia a la que pertenece (`free_ports(WS_PORT, WSS_PORT, HTTP_PORT, HTTPS_PORT)`), protegiendo la ejecución de todas las demás sesiones concurrentes.
