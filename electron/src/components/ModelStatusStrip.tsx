import React, { useEffect, useState } from 'react';
import { useStore } from '../store/useStore';

/**
 * Thin status strip that sits above the chat input. Reflects the
 * llama.cpp worker lifecycle (loading / crashed / respawning). Hides
 * itself when the model is ready -- unless we recently transitioned
 * from respawning to ready, in which case we flash a brief "model
 * restarted" confirmation so the user knows the backend recovered.
 */
export default function ModelStatusStrip() {
  const modelState = useStore(s => s.modelState);
  const modelInfo = useStore(s => s.modelInfo);
  const pendingSend = useStore(s => s.pendingSend);

  const [flashReady, setFlashReady] = useState(false);
  const [prevState, setPrevState] = useState(modelState);

  useEffect(() => {
    if (prevState !== modelState) {
      if (modelState === 'ready' && (prevState === 'respawning' || prevState === 'crashed')) {
        setFlashReady(true);
        const t = setTimeout(() => setFlashReady(false), 4000);
        return () => clearTimeout(t);
      }
      setPrevState(modelState);
    }
  }, [modelState, prevState]);

  if (modelState === 'ready' && !flashReady) return null;
  if (modelState === 'unknown') return null;

  let label = '';
  let color = 'var(--accent-2)';
  let border = 'var(--border)';

  switch (modelState) {
    case 'loading':
      label = 'loading Gemma 4 into VRAM...';
      break;
    case 'ready':
      label = flashReady ? 'model restarted — ready' : '';
      color = 'var(--success)';
      break;
    case 'crashed':
      label = `model crashed${modelInfo?.rc !== undefined ? ` (rc=${modelInfo.rc})` : ''} — attempting restart`;
      color = 'var(--danger)';
      border = '1px solid var(--danger)';
      break;
    case 'respawning': {
      const attempt = modelInfo?.attempt;
      const delay = modelInfo?.delay_s;
      label = attempt
        ? `model restarting (attempt ${attempt}${delay ? `, waiting ${delay}s` : ''})`
        : 'model restarting...';
      color = 'var(--accent-2)';
      break;
    }
  }

  if (!label) return null;

  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        padding: '6px 12px',
        borderTop: 'var(--border)',
        borderBottom: border === 'var(--border)' ? 'var(--border)' : border,
        background: 'var(--bg-1)',
        color,
        fontFamily: 'var(--font-mono)',
        fontSize: 11,
      }}
    >
      {(modelState === 'loading' || modelState === 'respawning') && (
        <span className="shimmer" aria-hidden>•</span>
      )}
      <span style={{ flex: 1 }}>{label}</span>
      {pendingSend && (modelState === 'loading' || modelState === 'respawning') && (
        <span style={{ color: 'var(--fg-2)', fontSize: 10 }}>
          waiting for model — your message will send on ready
        </span>
      )}
    </div>
  );
}
