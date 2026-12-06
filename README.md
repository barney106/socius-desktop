# Socius Desktop

Socius es un asistente visual para Windows con una ventana flotante, avatares 3D, chat, voz y herramientas de escritorio. Puede conectarse a varios proveedores de IA mediante una clave propia o usar un modelo local con Ollama.

**Estado: proyecto en desarrollo.** El uso local se ha probado con Gemini; el instalador, una instalación limpia, algunas funciones de voz y la interacción física de la ventana necesitan más pruebas. El acceso desde otros dispositivos y el túnel público están desactivados.

## Así es Socius

| Avatar Claude | Avatar Gemini | Roles y ajustes |
| :---: | :---: | :---: |
| <img src="docs/capturas/avatar-claude.png" alt="Avatar Claude de Socius" width="200"> | <img src="docs/capturas/avatar-gemini.png" alt="Avatar Gemini de Socius" width="200"> | <img src="docs/capturas/ajustes.png" alt="Menú de roles y ajustes de Socius" width="200"> |

## Funciones

- Dos avatares 3D intercambiables, con animación procedural y sincronización de voz.
- Chat y síntesis de voz con Edge-TTS; reconocimiento de voz mediante el micrófono del PC.
- Roles y voces configurables de forma independiente, y memoria local en Markdown.
- Herramientas para interactuar con Windows, como abrir aplicaciones o controlar el ratón y el teclado. Su uso concede al asistente capacidad de actuar en el equipo.
- Integración opcional con el guardián de comandos de terminal. El hook funciona en modo permisivo si Socius no está disponible, salvo que se utilice `--strict`.

## Requisitos

- Windows 10 u 11 de 64 bits, Python 3.10 o posterior y Node.js 18 o posterior.
- Internet para instalar dependencias y para las funciones que usan servicios externos, como proveedores de IA, reconocimiento de voz y Edge-TTS.
- Una clave del proveedor de IA elegido o una instancia local compatible, como Ollama. La disponibilidad, condiciones y precios dependen del proveedor.
- Micrófono y altavoces si se desea usar voz.

## Instalación desde el código

En una terminal de Windows:

```powershell
git clone https://github.com/barney106/socius-desktop.git
cd socius-desktop
npm install
python -m pip install -r requirements.txt
copy .env.example .env
```

Edita `.env`, selecciona el proveedor y escribe únicamente la clave correspondiente. Por ejemplo:

```env
AI_PROVIDER=gemini
GEMINI_API_KEY=pon_aqui_tu_clave
AI_MODEL=
VOICE=es-MX-JorgeNeural
```

La plantilla enumera las variables para Gemini, OpenAI, Anthropic, Groq, DeepSeek y OpenRouter. Para Ollama, selecciona `AI_PROVIDER=ollama` y configura el modelo o la URL si es necesario. Deja vacías las claves que no utilices. No compartas tu `.env`.

Para iniciar la versión de desarrollo, ejecuta `dev_start.bat` o `start.bat`. Cierra la ventana de Socius desde su menú y después cierra la consola `Socius-Server`. Los scripts `dev_stop.bat` y `detener_perfil.bat` muestran instrucciones de cierre manual.

## Controles

Usa **💬** para abrir el chat, **🎤** o **F9** / **Alt+M** para el micrófono, y **🎭** para cambiar avatar, rol o voz. El menú contextual ofrece controles adicionales. La ventana admite arrastre sobre el avatar y paso de clics por las áreas transparentes.

## Privacidad y seguridad

- `.env`, `.socius-token`, certificados, `settings*.json` y `memory/` son datos locales excluidos mediante `.gitignore`. Esta protección no elimina archivos que ya estén registrados en un repositorio ni protege una copia compartida manualmente.
- El servidor HTTP y WebSocket escucha en `127.0.0.1`; el WebSocket utiliza un token local. No expongas estos servicios a Internet ni compartas el token.
- El acceso móvil, los túneles públicos y la conexión desde otros equipos están desactivados. Los documentos históricos de acceso remoto y perfiles no describen funcionalidades remotas disponibles en esta versión.
- Las solicitudes a proveedores externos y las funciones de voz o búsqueda pueden enviarles los datos necesarios para responder. El uso de Ollama permite ejecutar localmente la inferencia de lenguaje, pero otras funciones pueden seguir usando Internet.
- Revisa los permisos y las acciones del asistente: las protecciones del guardián no sustituyen una revisión humana de los comandos.

## Estructura

`index.html`, `main.js` y `preload.js` contienen la interfaz Electron y su puente aislado. `scripts/server.py` implementa el servidor y las herramientas; `scripts/guard_hook.py`, el hook opcional; y `models/` contiene los avatares. Los ajustes y la memoria se generan localmente.

El proyecto incluye un script de compilación del backend y una plantilla de Inno Setup, pero todavía no se ha validado un instalador completo desde cero. Para desarrollo, utiliza las instrucciones anteriores.

## Licencias

El código del proyecto se distribuye bajo la licencia [MIT](LICENSE). Three.js 0.160.0 es una dependencia local con licencia MIT; su aviso se encuentra en `node_modules/three/LICENSE` tras instalar las dependencias.
