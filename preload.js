const { contextBridge, ipcRenderer } = require('electron');
const fs = require('fs');
const path = require('path');
const rootArg = process.argv.find(arg => arg.startsWith('--socius-root='));
const root = rootArg ? rootArg.slice('--socius-root='.length) : __dirname;
const sendChannels = new Set(['close-app', 'window-drag', 'set-ignore-mouse-events']);
const receiveChannels = new Set(['trigger-mic', 'set-avatar-model', 'set-gemini-style', 'set-personality', 'set-tts-voice']);
contextBridge.exposeInMainWorld('socius', {
  getToken: () => { try { return fs.readFileSync(path.join(root, '.socius-token'), 'utf8').trim(); } catch { return ''; } },
  send: (channel, ...args) => { if (sendChannels.has(channel)) ipcRenderer.send(channel, ...args); },
  on: (channel, callback) => { if (receiveChannels.has(channel)) ipcRenderer.on(channel, (_event, ...args) => callback(null, ...args)); }
});
