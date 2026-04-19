import React, { useEffect } from 'react';
import { APP_DISPLAY_NAME, APP_ICON_URL } from './branding';
import { useStore } from './store/useStore';
import type { AppMenuPayload } from './forge';
import FileTree from './components/FileTree';
import DiffViewer from './components/DiffViewer';
import ChatPanel from './components/ChatPanel';
import TokenBar from './components/TokenBar';
import PermissionModal from './components/PermissionModal';
import WelcomeScreen from './components/WelcomeScreen';
import ModeSwitcher from './components/ModeSwitcher';
import ProfilePicker from './components/ProfilePicker';
import RightPanelTabs from './components/RightPanelTabs';
import TodosPanel from './components/TodosPanel';
import SkillsPanel from './components/SkillsPanel';
import RulesPanel from './components/RulesPanel';
import McpPanel from './components/McpPanel';
import CheckpointsPanel from './components/CheckpointsPanel';
import CommandPalette from './components/CommandPalette';
import SettingsModal from './components/SettingsModal';
import ToastStack from './components/ToastStack';

function handleAppMenu(payload: AppMenuPayload) {
  const s = useStore.getState();
  const needProject = () => {
    if (!s.projectRoot) {
      s.pushToast('info', 'open a project first');
      return false;
    }
    return true;
  };

  switch (payload.action) {
    case 'openProject':
      void (async () => {
        const dir = await window.forge.openDirectory();
        if (dir) s.setProjectRoot(dir);
      })();
      break;
    case 'openSettings':
      s.openSettings();
      break;
    case 'openCommandPalette':
      s.openCommandPalette();
      break;
    case 'setRightTab':
      if (!needProject()) return;
      s.setRightTab(payload.tab);
      break;
    case 'setMode':
      if (!needProject()) return;
      s.setMode(payload.mode);
      break;
    case 'cancel':
      if (!needProject()) return;
      s.cancel();
      break;
    case 'clearHistory':
      if (!needProject()) return;
      s.clearHistory();
      break;
    case 'compact':
      if (!needProject()) return;
      s.compact();
      break;
    default:
      break;
  }
}

export default function App() {
  const {
    projectRoot, connect, disconnect, pendingPermission,
    rightTab, openCommandPalette, openSettings, commandPaletteOpen,
    settingsOpen, busy,
  } = useStore();

  useEffect(() => {
    if (projectRoot) connect();
    return () => disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectRoot]);

  useEffect(() => {
    const dispose = window.forge.onAppMenu(handleAppMenu);
    return dispose;
  }, []);

  // Global keyboard shortcuts
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        openCommandPalette();
      }
      if (mod && e.key === ',') {
        e.preventDefault();
        openSettings();
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [openCommandPalette, openSettings]);

  const overlays = (
    <>
      {commandPaletteOpen && <CommandPalette />}
      {settingsOpen && <SettingsModal />}
      <ToastStack />
    </>
  );

  if (!projectRoot) {
    return (
      <>
        <WelcomeScreen />
        {overlays}
      </>
    );
  }

  return (
    <>
      <div style={{ display: 'flex', flexDirection: 'column', height: '100vh' }}>
        <header style={{
          height: 42,
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          padding: '0 14px',
          borderBottom: 'var(--border)',
          background: 'var(--bg-1)',
          flexShrink: 0,
        } as any}>
          <div style={{
            display: 'flex', alignItems: 'center', gap: 8, minWidth: 0,
            fontFamily: 'var(--font-mono)', fontWeight: 500,
            letterSpacing: '0.04em', fontSize: 11,
          }} title={APP_DISPLAY_NAME}>
            <img
              src={APP_ICON_URL}
              alt=""
              style={{
                height: 20,
                width: 'auto',
                maxWidth: 36,
                objectFit: 'contain',
                flexShrink: 0,
              }}
            />
            <span style={{
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {APP_DISPLAY_NAME}
            </span>
            <span style={{
              display: 'inline-block', width: 8, height: 8,
              borderRadius: 2, background: busy ? 'var(--accent)' : 'var(--fg-2)',
              flexShrink: 0,
            }} className={busy ? 'shimmer' : ''} />
          </div>
          <span style={{
            color: 'var(--fg-2)', fontFamily: 'var(--font-mono)',
            fontSize: 11, maxWidth: 300,
            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          }} title={projectRoot}>
            {projectRoot}
          </span>
          <ModeSwitcher />
          <ProfilePicker />
          <div style={{ flex: 1 }} />
          <TokenBar />
          <button
            onClick={openCommandPalette}
            title="Command palette (Ctrl+K)"
            style={{ fontSize: 11, padding: '3px 8px' }}
          >
            ⌘K
          </button>
          <button
            onClick={openSettings}
            title="Settings (Ctrl+,)"
            style={{ fontSize: 11, padding: '3px 8px' }}
          >
            settings
          </button>
        </header>

        <div style={{ flex: 1, display: 'flex', minHeight: 0 }}>
          <aside style={{
            width: 220,
            borderRight: 'var(--border)',
            background: 'var(--bg-1)',
            overflow: 'auto',
            flexShrink: 0,
          }}>
            <FileTree />
          </aside>

          <main style={{
            flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0,
            background: 'var(--bg-0)',
          }}>
            <RightPanelTabs />
            <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
              {rightTab === 'chat'        && <ChatPanel />}
              {rightTab === 'diff'        && <DiffViewer />}
              {rightTab === 'todos'       && <TodosPanel />}
              {rightTab === 'skills'      && <SkillsPanel />}
              {rightTab === 'mcp'         && <McpPanel />}
              {rightTab === 'rules'       && <RulesPanel />}
              {rightTab === 'checkpoints' && <CheckpointsPanel />}
            </div>
          </main>
        </div>

        {pendingPermission && <PermissionModal request={pendingPermission} />}
      </div>
      {overlays}
    </>
  );
}
