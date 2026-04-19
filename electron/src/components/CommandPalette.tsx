import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useStore } from '../store/useStore';

interface Command {
  id: string;
  label: string;
  hint?: string;
  run: () => void;
}

export default function CommandPalette() {
  const store = useStore();
  const [query, setQuery] = useState('');
  const [idx, setIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => { inputRef.current?.focus(); }, []);

  const commands: Command[] = useMemo(() => [
    { id: 'chat',   label: 'open chat',        hint: '1', run: () => store.setRightTab('chat') },
    { id: 'diff',   label: 'open diff',        hint: '2', run: () => store.setRightTab('diff') },
    { id: 'todos',  label: 'open todos',       hint: '3', run: () => store.setRightTab('todos') },
    { id: 'skills', label: 'open skills',      hint: '4', run: () => store.setRightTab('skills') },
    { id: 'mcp',    label: 'open mcp servers', hint: '5', run: () => store.setRightTab('mcp') },
    { id: 'rules',  label: 'open rules',       hint: '6', run: () => store.setRightTab('rules') },
    { id: 'ckpt',   label: 'open checkpoints', hint: '7', run: () => store.setRightTab('checkpoints') },
    { id: 'agent',  label: 'mode: agent',      hint: 'autonomous', run: () => store.setMode('agent') },
    { id: 'plan',   label: 'mode: plan',       hint: 'readonly',   run: () => store.setMode('plan') },
    { id: 'ask',    label: 'mode: ask',        hint: 'readonly',   run: () => store.setMode('ask') },
    { id: 'clear',  label: 'clear history',    hint: '/clear',     run: () => store.clearHistory() },
    { id: 'compact',label: 'compact (summarize) history', hint: '/compact', run: () => store.compact() },
    { id: 'settings', label: 'open settings',  hint: 'Ctrl+,',     run: () => store.openSettings() },
    ...store.profiles.map(p => ({
      id: 'profile:' + p.name,
      label: `profile: ${p.name}`,
      hint: p.description,
      run: () => store.setProfile(p.name),
    })),
  ], [store]);

  const filtered = commands.filter(c =>
    !query || c.label.toLowerCase().includes(query.toLowerCase()) ||
    (c.hint || '').toLowerCase().includes(query.toLowerCase())
  );

  function close() { store.closeCommandPalette(); }

  function onKey(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Escape') { close(); return; }
    if (e.key === 'ArrowDown') { e.preventDefault(); setIdx(i => Math.min(filtered.length - 1, i + 1)); return; }
    if (e.key === 'ArrowUp')   { e.preventDefault(); setIdx(i => Math.max(0, i - 1)); return; }
    if (e.key === 'Enter') {
      const cmd = filtered[idx];
      if (cmd) { cmd.run(); close(); }
    }
  }

  return (
    <div className="cmd-backdrop" onClick={close}>
      <div className="cmd-box" onClick={(e) => e.stopPropagation()}>
        <input
          ref={inputRef}
          className="cmd-input"
          placeholder="type a command..."
          value={query}
          onChange={(e) => { setQuery(e.target.value); setIdx(0); }}
          onKeyDown={onKey}
        />
        <div className="cmd-list">
          {filtered.length === 0 ? (
            <div style={{
              padding: 20, color: 'var(--fg-2)', textAlign: 'center',
              fontFamily: 'var(--font-mono)', fontSize: 12,
            }}>
              no matches
            </div>
          ) : (
            filtered.map((c, i) => (
              <div
                key={c.id}
                className={`cmd-item ${i === idx ? 'selected' : ''}`}
                onMouseEnter={() => setIdx(i)}
                onClick={() => { c.run(); close(); }}
              >
                <span style={{ color: 'var(--fg-0)' }}>{c.label}</span>
                {c.hint && <span className="hint">{c.hint}</span>}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
