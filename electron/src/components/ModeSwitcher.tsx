import React from 'react';
import { useStore } from '../store/useStore';
import type { Mode } from '../types';

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: 'agent', label: 'agent', hint: 'Full autonomy: read, write, edit, run shell' },
  { id: 'plan',  label: 'plan',  hint: 'Read-only + sub-agent + todos, no mutations' },
  { id: 'ask',   label: 'ask',   hint: 'Read-only Q&A, no mutations or sub-agents' },
];

export default function ModeSwitcher() {
  const { mode, setMode } = useStore();
  return (
    <div className="segment" title="Agent interaction mode">
      {MODES.map(m => (
        <button
          key={m.id}
          className={mode === m.id ? 'active' : ''}
          onClick={() => setMode(m.id)}
          title={m.hint}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}
