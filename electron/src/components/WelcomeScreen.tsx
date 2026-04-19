import React, { useState } from 'react';
import { useStore } from '../store/useStore';
import { APP_DISPLAY_NAME, APP_ICON_URL } from '../branding';

export default function WelcomeScreen() {
  const { setProjectRoot } = useStore();
  const [manual, setManual] = useState('');

  async function pickDir() {
    const dir = await (window as any).forge?.openDirectory();
    if (dir) setProjectRoot(dir);
  }

  return (
    <div style={{
      height: '100vh',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      flexDirection: 'column',
      gap: 24,
      background: 'radial-gradient(ellipse at center, #14161c 0%, #0a0b0d 70%)',
    }}>
      <div style={{ textAlign: 'center' }}>
        <img
          src={APP_ICON_URL}
          alt=""
          style={{
            height: 72,
            width: 'auto',
            maxWidth: 'min(90vw, 320px)',
            objectFit: 'contain',
            marginBottom: 8,
          }}
        />
        <div style={{
          fontFamily: 'var(--font-mono)',
          fontSize: 28,
          fontWeight: 500,
          letterSpacing: '-0.02em',
          lineHeight: 1.2,
          maxWidth: 520,
        }}>
          {APP_DISPLAY_NAME}
        </div>
        <div style={{
          color: 'var(--fg-2)',
          marginTop: 8,
          fontSize: 13,
        }}>
          local agentic coding harness
        </div>
      </div>

      <div style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
        width: 420,
      }}>
        <button
          className="primary"
          onClick={pickDir}
          style={{ padding: '10px 16px', fontSize: 13 }}
        >
          open project directory
        </button>

        <div style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          color: 'var(--fg-2)',
          fontSize: 11,
        }}>
          <div style={{ flex: 1, height: 1, background: 'var(--bg-3)' }} />
          or paste a path
          <div style={{ flex: 1, height: 1, background: 'var(--bg-3)' }} />
        </div>

        <div style={{ display: 'flex', gap: 8 }}>
          <input
            placeholder="/path/to/your/project"
            value={manual}
            onChange={(e) => setManual(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && manual && setProjectRoot(manual)}
            style={{ flex: 1 }}
          />
          <button disabled={!manual} onClick={() => setProjectRoot(manual)}>
            open
          </button>
        </div>
      </div>

      <div style={{
        position: 'absolute',
        bottom: 24,
        color: 'var(--fg-2)',
        fontSize: 11,
        fontFamily: 'var(--font-mono)',
      }}>
        gemma 4 · local · 65k ctx
      </div>
    </div>
  );
}
