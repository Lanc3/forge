const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('forge', {
  openDirectory: () => ipcRenderer.invoke('dialog:openDirectory'),
  onAppMenu: (callback) => {
    const channel = 'app-menu';
    const handler = (_event, payload) => {
      callback(payload);
    };
    ipcRenderer.on(channel, handler);
    return () => {
      ipcRenderer.removeListener(channel, handler);
    };
  },
});
