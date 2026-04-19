import React, { useEffect, useState } from 'react';
import { useStore, API_BASE } from '../store/useStore';

export default function SkillsPanel() {
  const { skills, toggleSkill, refreshSkills, projectRoot, settings } = useStore();
  const [newRoot, setNewRoot] = useState('');
  const [bodyFor, setBodyFor] = useState<string | null>(null);
  const [bodyText, setBodyText] = useState<string>('');

  useEffect(() => { refreshSkills(); }, [projectRoot]);

  async function addRoot() {
    if (!projectRoot || !newRoot.trim()) return;
    await fetch(`${API_BASE}/api/skills/add-root`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, path: newRoot.trim() }),
    });
    setNewRoot('');
    await refreshSkills();
  }

  async function removeRoot(path: string) {
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/skills/remove-root`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, path }),
    });
    await refreshSkills();
  }

  async function showBody(name: string) {
    if (!projectRoot) return;
    setBodyFor(name); setBodyText('loading…');
    const res = await fetch(`${API_BASE}/api/skills/body?root=${encodeURIComponent(projectRoot)}&name=${encodeURIComponent(name)}`);
    const data = await res.json();
    setBodyText(data.body || data.error || '');
  }

  const extraRoots = settings?.extra_skill_roots || [];

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      <div style={{
        fontFamily: 'var(--font-mono)', fontSize: 10,
        textTransform: 'uppercase', letterSpacing: '0.1em',
        color: 'var(--fg-2)', marginBottom: 8,
      }}>
        skills — reusable task playbooks injected into the system prompt
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {skills.length === 0 && (
          <div style={{ color: 'var(--fg-2)', fontSize: 11, fontFamily: 'var(--font-mono)', marginTop: 20 }}>
            no skills discovered — add a SKILL.md under .cursor/skills/, .forge/skills/, or add a custom root below
          </div>
        )}
        {skills.map(s => (
          <div key={s.name} style={{
            border: 'var(--border)',
            borderRadius: 'var(--radius)',
            background: 'var(--bg-1)',
            padding: '10px 12px',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div
                className={`switch ${s.enabled ? 'on' : ''}`}
                onClick={() => toggleSkill(s.name, !s.enabled)}
                title={s.enabled ? 'disable' : 'enable'}
              />
              <div style={{
                flex: 1, minWidth: 0,
                fontFamily: 'var(--font-mono)', fontWeight: 500,
                color: 'var(--fg-0)', fontSize: 13,
              }}>
                {s.name}
              </div>
              <button style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => showBody(s.name)}>
                view
              </button>
            </div>
            {s.description && (
              <div style={{
                marginTop: 6, fontSize: 12, color: 'var(--fg-1)',
                lineHeight: 1.45,
              }}>
                {s.description}
              </div>
            )}
            <div style={{
              marginTop: 6, fontSize: 10, color: 'var(--fg-2)',
              fontFamily: 'var(--font-mono)',
              display: 'flex', gap: 6, flexWrap: 'wrap',
            }}>
              <span className="badge">{s.source}</span>
              <span style={{ opacity: 0.6 }}>{s.path}</span>
            </div>
          </div>
        ))}
      </div>

      <div style={{ marginTop: 24 }}>
        <div style={{
          fontFamily: 'var(--font-mono)', fontSize: 10,
          textTransform: 'uppercase', letterSpacing: '0.1em',
          color: 'var(--fg-2)', marginBottom: 8,
        }}>
          extra skill roots
        </div>
        <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
          <input
            value={newRoot}
            onChange={(e) => setNewRoot(e.target.value)}
            placeholder="/path/to/your/skills"
            style={{ flex: 1 }}
            onKeyDown={(e) => e.key === 'Enter' && addRoot()}
          />
          <button onClick={addRoot} className="primary">add</button>
        </div>
        {extraRoots.length === 0 ? (
          <div style={{ color: 'var(--fg-2)', fontSize: 11, fontFamily: 'var(--font-mono)' }}>
            (defaults: .forge/skills, .cursor/skills, ~/.cursor/skills-cursor, ~/.codex/skills/codex-primary-runtime)
          </div>
        ) : (
          extraRoots.map(p => (
            <div key={p} style={{
              display: 'flex', alignItems: 'center', gap: 8, padding: '4px 0',
              fontFamily: 'var(--font-mono)', fontSize: 12,
            }}>
              <span style={{ flex: 1 }}>{p}</span>
              <button onClick={() => removeRoot(p)} style={{ fontSize: 10, padding: '1px 6px' }}>
                remove
              </button>
            </div>
          ))
        )}
      </div>

      {bodyFor && (
        <div className="cmd-backdrop" onClick={() => setBodyFor(null)}>
          <div className="cmd-box" style={{ width: 780, maxHeight: '80vh' }} onClick={(e) => e.stopPropagation()}>
            <div style={{
              padding: '10px 14px', borderBottom: 'var(--border)',
              display: 'flex', alignItems: 'center', gap: 8,
              fontFamily: 'var(--font-mono)',
            }}>
              <span style={{ color: 'var(--accent)' }}>skill:</span>
              <span style={{ flex: 1 }}>{bodyFor}</span>
              <button onClick={() => setBodyFor(null)}>close</button>
            </div>
            <pre style={{
              margin: 0, padding: 14,
              maxHeight: 'calc(80vh - 50px)', overflow: 'auto',
              background: 'var(--bg-0)', fontSize: 11, lineHeight: 1.55,
              whiteSpace: 'pre-wrap',
            }}>
              {bodyText}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
