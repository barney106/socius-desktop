# Guía de Conexión Remota y Móvil: Socius Desktop

> **Acceso remoto desactivado:** esta versión escucha solo en el PC local y bloquea el lanzador de túnel. Las instrucciones siguientes son históricas y no funcionarán hasta implementar acceso remoto autenticado.

Esta guía explica detalladamente cómo conectarte a tu compañero 3D **Socius Desktop** desde cualquier teléfono móvil (Android / iOS) o tablet, tanto dentro de tu casa como desde cualquier lugar fuera de tu red local.

---

## Comparativa Rápida de Métodos

| Método | Dónde funciona | ¿Requiere abrir puertos? | Certificado SSL (Micro 🎤) | Dificultad |
| :--- | :--- | :---: | :---: | :---: |
| **1. Cloudflare Tunnel (⭐ Recomendado)** | **Cualquier lugar (4G/5G/WiFi)** | ❌ **No** | ✅ **Oficial (Automático)** | **1 Clic (`tunnel_start.bat`)** |
| **2. Tailscale (VPN Mesh Privada)** | **Cualquier lugar (4G/5G/WiFi)** | ❌ **No** | ⚠️ Requiere flag o cert | Media (instalar app) |
| **3. mDNS Local (`.local`)** | **Misma red WiFi** | ❌ **No** | ⚠️ Autofirmado / flag | Fácil (sin IP manual) |
| **4. Port Forwarding (NAT clásico)** | **Cualquier lugar** | ✅ **Sí (en router)** | ⚠️ Manual con Let's Encrypt | Avanzada |

---

## 🌟 Opción 1: Cloudflare Tunnel (Método Oficial de 1 Clic)

**Cloudflare Tunnel** (`cloudflared`) crea un túnel cifrado saliente directo desde tu PC a la red perimetral de Cloudflare. 

### Ventajas clave:
* **Cero configuración de red:** No necesitas tocar tu router, ni abrir puertos, ni configurar NAT ni tener IP fija.
* **Micro nativo desbloqueado al 100%:** Cloudflare proporciona automáticamente un certificado SSL oficial válido a nivel mundial (`https://`), lo que hace que iOS Safari y Android Chrome desbloqueen el micrófono del teléfono (`🎤`) sin ninguna advertencia de seguridad.
* **Soporte Full Duplex de WebSockets:** El servidor de Socius Desktop (`server.py`) incluye un proxy inverso integrado en el puerto `8080` que tuneliza tanto los archivos 3D como los WebSockets en el mismo enlace.

### Cómo usarlo con el lanzador automático:
1. Asegúrate de tener Socius Desktop iniciado (`dev_start.bat` o la app instalada).
2. Haz doble clic en el archivo [tunnel_start.bat](tunnel_start.bat).
3. Si es la primera vez, el script **descargará automáticamente el binario oficial portátil `cloudflared.exe`** desde el repositorio oficial de GitHub de Cloudflare.
4. En la consola verás una línea con tu enlace público gratuito:
   ```text
   Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):
   👉 https://algo-aleatorio.trycloudflare.com
   ```
5. Abre esa dirección en el navegador de tu móvil o tablet (Safari en iPhone o Chrome en Android).
6. ¡Listo! Tendrás a Socius flotando en tu móvil con voz sincronizada, reconocimiento de voz y animación 3D reactiva en tiempo real.

---

## 🔒 Opción 2: Red Privada Mesh (Tailscale)

Para usuarios que no quieren un enlace público y prefieren una red privada virtual cifrada punto a punto:

1. **Instalar Tailscale en el PC:** Descarga e instala [Tailscale](https://tailscale.com/) en tu ordenador Windows.
2. **Instalar Tailscale en tu móvil:** Descarga la app de Tailscale desde Google Play Store o Apple App Store.
3. **Iniciar sesión:** Inicia sesión con la misma cuenta en ambos dispositivos.
4. **Conexión:**
   - Tailscale asignará a tu ordenador una IP virtual privada del rango `100.x.y.z` (por ejemplo `100.85.20.10`) o un nombre MagicDNS (por ejemplo `mi-pc.tailscale.net`).
   - En el navegador de tu móvil, abre:
     `http://100.x.y.z:8080`
5. **Micrófono en Chrome Móvil:** Al ser una conexión HTTP, para usar el micro nativo en Android puedes activar la flag en Chrome: `chrome://flags/#unsafely-treat-insecure-origin-as-secure` y añadir `http://100.x.y.z:8080`. O utilizar el botón de **Micro Remoto del PC (`🖥️`)** que Socius ofrece en la interfaz móvil.

---

## 🏠 Opción 3: Nombre de Host Local mDNS (`.local` en la misma Wi-Fi)

Si solo quieres conectarte cuando estás en casa en la misma red Wi-Fi sin memorizar ni teclear la dirección IP numérica del PC:

1. Socius Desktop anuncia automáticamente su nombre de host en la red local mediante protocolo mDNS.
2. Abre el navegador de tu móvil conectado a la misma red Wi-Fi y escribe:
   ```text
   http://<NOMBRE_DE_TU_PC>.local:8080
   ```
   *(Por ejemplo: `http://torre.local:8080`)*
3. El nombre de tu equipo aparece indicado en la consola de Socius Desktop al arrancar.
4. Funciona de manera nativa en Windows 10/11, macOS, iOS (iPhone/iPad) y dispositivos Android modernos.

---

## ⚙️ Opción 4: Port Forwarding Tradicional (Router NAT + DDNS)

Para usuarios avanzados con router accesible:

1. Asigna una IP local fija a tu PC en el router (ej. `192.168.1.100`).
2. En el panel de administración de tu router (habitualmente `192.168.1.1`), ve a la sección de **Port Forwarding / Reenvío de Puertos**.
3. Abre el puerto externo `8080` hacia el puerto interno `8080` de la IP de tu PC (`192.168.1.100`), protocolo TCP.
4. Configura un servicio de DNS dinámico gratuito (como DuckDNS o No-IP) si tu proveedor de internet no te proporciona IP pública estática.
5. Accede desde tu móvil mediante `http://tu-subdominio.duckdns.org:8080`.
*(Nota: Si usas este método, se recomienda activar un proxy inverso con HTTPS o usar Cloudflare Tunnel por seguridad).*
