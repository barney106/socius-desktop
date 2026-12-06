const { app, BrowserWindow, screen, Menu, globalShortcut, ipcMain } = require('electron');
const path = require('path');
const { spawn, exec } = require('child_process');

let mainWindow = null;
let pyServerProcess = null;

// Permitir reproducción de audio sin requerir clic previo
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

function killPythonServer() {
  if (pyServerProcess) {
    try {
      pyServerProcess.kill();
    } catch (e) {}
    pyServerProcess = null;
  }
}

function startPythonServer() {
  // En modo empaquetado (producción), arrancar el backend en segundo plano 100% invisible
  if (app.isPackaged) {
    const serverExe = path.join(process.resourcesPath, 'server', 'socius-server.exe');
    try {
      pyServerProcess = spawn(serverExe, [], {
        windowsHide: true,
        detached: false,
        stdio: 'ignore'
      });
      pyServerProcess.on('error', (err) => {
        console.error('Fallo iniciando socius-server en segundo plano:', err);
      });
    } catch (err) {
      console.error('Error al spawnear socius-server:', err);
    }
  }
}

// Soporte de cierre limpio coordinado
ipcMain.on('close-app', () => {
  killPythonServer();
  app.quit();
});

// Soporte de arrastre de ventana fluido vía IPC (doble protección frente a bugs de DWM)
ipcMain.on('window-drag', (event, { mouseX, mouseY }) => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    const point = screen.getCursorScreenPoint();
    mainWindow.setPosition(Math.round(point.x - mouseX), Math.round(point.y - mouseY));
  }
});

// Soporte de click-through para zonas transparentes (evita bloquear clics a ventanas del fondo)
ipcMain.on('set-ignore-mouse-events', (event, ignore, options) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (win && !win.isDestroyed()) {
    win.setIgnoreMouseEvents(ignore, options || { forward: true });
  }
});

function triggerMicrophone() {
  // Notificar al renderer directamente para accionar el botón de micro
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('trigger-mic');
  }
}

function createWindow() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width, height } = primaryDisplay.workAreaSize;

  const winWidth = 330;
  const winHeight = 580;

  mainWindow = new BrowserWindow({
    width: winWidth,
    height: winHeight,
    x: width - winWidth - 20,
    y: height - winHeight - 30,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    resizable: false,
    hasShadow: false,
    skipTaskbar: true,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: false, // El preload lee el token local mediante fs; el renderer sigue aislado.
      preload: path.join(__dirname, 'preload.js'),
      additionalArguments: [`--socius-root=${app.isPackaged ? path.dirname(process.execPath) : __dirname}`]
    }
  });

  // Habilitar click-through inicial en áreas transparentes
  mainWindow.setIgnoreMouseEvents(true, { forward: true });

  const args = process.argv;
  let wsPort = null;
  let profile = null;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--ws-port' && args[i + 1]) wsPort = args[i + 1];
    if (args[i] === '--profile' && args[i + 1]) profile = args[i + 1];
  }
  const queryObj = {};
  if (wsPort) queryObj.ws = wsPort;
  if (profile) queryObj.profile = profile;

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-navigate', (event) => event.preventDefault());
  mainWindow.loadFile('index.html', { query: queryObj });

  // Atajo de teclado para recarga rápida (F5 o Ctrl+R)
  mainWindow.webContents.on('before-input-event', (event, input) => {
    if (input.key === 'F5' || (input.control && input.key.toLowerCase() === 'r')) {
      mainWindow.reload();
      event.preventDefault();
    }
  });

  // Menú contextual para poder recargar o cerrar la ventana sin bordes
  mainWindow.webContents.on('context-menu', () => {
    const contextMenu = Menu.buildFromTemplate([
      { label: 'Recargar Mascota (F5)', click: () => mainWindow.reload() },
      {
        label: '🌐 Modelo 3D Activo',
        submenu: [
          {
            label: '🤖 Claude (Voxel 3D)',
            click: () => mainWindow.webContents.send('set-avatar-model', 'claude')
          },
          {
            label: '♊ Gemini - Azul Cósmico (Oficial)',
            click: () => mainWindow.webContents.send('set-gemini-style', 'cosmic')
          },
          {
            label: '♊ Gemini - Blanco Cerámico Pixel',
            click: () => mainWindow.webContents.send('set-gemini-style', 'white')
          },
          {
            label: '♊ Gemini - Negro Obsidiana',
            click: () => mainWindow.webContents.send('set-gemini-style', 'obsidian')
          }
        ]
      },
      {
        label: '🎭 Rol / Especialidad',
        submenu: [
          {
            label: '🤖 Jarvis Clásico (Formal y culto)',
            click: () => mainWindow.webContents.send('set-personality', 'standard')
          },
          {
            label: '✨ Jarvis Natural ⭐ (Humano y empático)',
            click: () => mainWindow.webContents.send('set-personality', 'natural')
          },
          {
            label: '💻 Senior Dev / Pair Prog ⭐ (Arquitectura y código)',
            click: () => mainWindow.webContents.send('set-personality', 'dev')
          },
          {
            label: '😎 Colega Colega (Relajado y cercano)',
            click: () => mainWindow.webContents.send('set-personality', 'chill')
          },
          {
            label: '⚡ Hacker Cyberpunk (Netrunner táctica)',
            click: () => mainWindow.webContents.send('set-personality', 'cyberpunk')
          },
          {
            label: '🔬 Científica / Tech Lead (Analítica y sistemas)',
            click: () => mainWindow.webContents.send('set-personality', 'scientist')
          },
          {
            label: '🎮 Gamer / Streamer (Enérgico y juegos)',
            click: () => mainWindow.webContents.send('set-personality', 'gamer')
          },
          {
            label: '🌸 Mentora Zen (Calma y templanza)',
            click: () => mainWindow.webContents.send('set-personality', 'zen')
          },
          {
            label: '🎓 Profesor de Inglés (Bilingüe ES/EN)',
            click: () => mainWindow.webContents.send('set-personality', 'english_teacher')
          },
          {
            label: '🥖 Profesor de Francés (Bilingüe ES/FR)',
            click: () => mainWindow.webContents.send('set-personality', 'french_teacher')
          }
        ]
      },
      {
        label: '🎙️ Voces TTS (Habladores)',
        submenu: [
          {
            label: '👨 Jorge (Ultra-natural y cálida ⭐ Recomendada)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'es-MX-JorgeNeural')
          },
          {
            label: '👨 Álvaro (España - Voz clásica de Jarvis)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'es-ES-AlvaroNeural')
          },
          {
            label: '👩 Ximena (España - Conversacional y fluida)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'es-ES-XimenaNeural')
          },
          {
            label: '🇫🇷 Henri (Français - Internacional)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'fr-FR-HenriNeural')
          },
          {
            label: '👩 Dalia (México - Suave / Zen)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'es-MX-DaliaNeural')
          },
          {
            label: '🌐 Guy (English US - Internacional)',
            click: () => mainWindow.webContents.send('set-tts-voice', 'en-US-GuyNeural')
          }
        ]
      },
      { label: 'Herramientas de Desarrollador', click: () => mainWindow.webContents.toggleDevTools() },
      { type: 'separator' },
      { label: 'Cerrar Socius Desktop', click: () => { killPythonServer(); app.quit(); } }
    ]);
    contextMenu.popup();
  });
}

app.whenReady().then(() => {
  startPythonServer();
  createWindow();

  // Atajos globales: F9 y también Alt+M (útil si F9 requiere pulsar tecla Fn en portátiles)
  const shortcuts = ['F9', 'Alt+M', 'CommandOrControl+Shift+Space'];
  shortcuts.forEach(shortcutKey => {
    try {
      globalShortcut.register(shortcutKey, () => {
        triggerMicrophone();
      });
    } catch (err) {
      console.warn(`No se pudo registrar ${shortcutKey}:`, err);
    }
  });
});

app.on('will-quit', () => {
  killPythonServer();
  globalShortcut.unregisterAll();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});