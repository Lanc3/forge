const { app, BrowserWindow, ipcMain, dialog, Menu, shell } = require('electron');
const path = require('path');

const isDev = !app.isPackaged;
const isMac = process.platform === 'darwin';

const iconPath = path.join(__dirname, '../build/icon.png');
app.setName('Expansion Agentic Harness');

/** Placeholder until a public repo URL is set in package metadata. */
const DOCUMENTATION_URL = 'https://github.com';

let mainWindow = null;

function sendMenu(payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('app-menu', payload);
  }
}

function buildAppMenu() {
  /** @type {Electron.MenuItemConstructorOptions[]} */
  const template = [];

  if (isMac) {
    template.push({
      label: app.name,
      submenu: [
        { role: 'about' },
        { type: 'separator' },
        { role: 'services' },
        { type: 'separator' },
        { role: 'hide' },
        { role: 'hideOthers' },
        { role: 'unhide' },
        { type: 'separator' },
        { role: 'quit' },
      ],
    });
  }

  template.push(
    {
      label: 'File',
      submenu: [
        {
          label: 'Open project…',
          accelerator: 'CmdOrCtrl+O',
          click: () => sendMenu({ action: 'openProject' }),
        },
        {
          label: 'Settings…',
          accelerator: 'CmdOrCtrl+,',
          click: () => sendMenu({ action: 'openSettings' }),
        },
        ...(isMac
          ? []
          : [
              { type: 'separator' },
              {
                label: 'Quit',
                accelerator: 'CmdOrCtrl+Q',
                click: () => app.quit(),
              },
            ]),
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'undo' },
        { role: 'redo' },
        { type: 'separator' },
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        {
          label: 'Chat',
          accelerator: 'CmdOrCtrl+1',
          click: () => sendMenu({ action: 'setRightTab', tab: 'chat' }),
        },
        {
          label: 'Diff',
          accelerator: 'CmdOrCtrl+2',
          click: () => sendMenu({ action: 'setRightTab', tab: 'diff' }),
        },
        {
          label: 'Todos',
          accelerator: 'CmdOrCtrl+3',
          click: () => sendMenu({ action: 'setRightTab', tab: 'todos' }),
        },
        {
          label: 'Skills',
          accelerator: 'CmdOrCtrl+4',
          click: () => sendMenu({ action: 'setRightTab', tab: 'skills' }),
        },
        {
          label: 'MCP servers',
          accelerator: 'CmdOrCtrl+5',
          click: () => sendMenu({ action: 'setRightTab', tab: 'mcp' }),
        },
        {
          label: 'Rules',
          accelerator: 'CmdOrCtrl+6',
          click: () => sendMenu({ action: 'setRightTab', tab: 'rules' }),
        },
        {
          label: 'Checkpoints',
          accelerator: 'CmdOrCtrl+7',
          click: () => sendMenu({ action: 'setRightTab', tab: 'checkpoints' }),
        },
        { type: 'separator' },
        {
          label: 'Command palette',
          accelerator: 'CmdOrCtrl+K',
          click: () => sendMenu({ action: 'openCommandPalette' }),
        },
      ],
    },
    {
      label: 'Mode',
      submenu: [
        { label: 'Agent', click: () => sendMenu({ action: 'setMode', mode: 'agent' }) },
        { label: 'Plan', click: () => sendMenu({ action: 'setMode', mode: 'plan' }) },
        { label: 'Ask', click: () => sendMenu({ action: 'setMode', mode: 'ask' }) },
      ],
    },
    {
      label: 'Session',
      submenu: [
        { label: 'Cancel', click: () => sendMenu({ action: 'cancel' }) },
        { label: 'Clear history', click: () => sendMenu({ action: 'clearHistory' }) },
        { label: 'Compact history', click: () => sendMenu({ action: 'compact' }) },
      ],
    },
    {
      label: 'Window',
      submenu: [
        { role: 'minimize' },
        ...(isMac ? [{ role: 'zoom' }] : []),
        { role: 'close' },
      ],
    },
    {
      label: 'Help',
      submenu: [
        {
          label: 'Documentation',
          click: () => {
            shell.openExternal(DOCUMENTATION_URL);
          },
        },
      ],
    }
  );

  return template;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1000,
    minHeight: 600,
    backgroundColor: '#0e0e10',
    icon: iconPath,
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'default',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow = win;

  if (isDev) {
    win.loadURL('http://localhost:5173');
    if (process.env.FORGE_OPEN_DEVTOOLS === '1') {
      win.webContents.openDevTools({ mode: 'detach' });
    }
  } else {
    win.loadFile(path.join(__dirname, '../dist/index.html'));
  }

  win.on('closed', () => {
    mainWindow = null;
  });
}

app.whenReady().then(() => {
  createWindow();
  Menu.setApplicationMenu(Menu.buildFromTemplate(buildAppMenu()));
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
    Menu.setApplicationMenu(Menu.buildFromTemplate(buildAppMenu()));
  }
});

ipcMain.handle('dialog:openDirectory', async () => {
  const result = await dialog.showOpenDialog({ properties: ['openDirectory'] });
  if (result.canceled) return null;
  return result.filePaths[0];
});
