import React, { useEffect, useState } from 'react';
import { useStore } from '../store/useStore';
import type { Rule } from '../types';

export default function RulesPanel() {
  const { rules, toggleRule, refreshRules, projectRoot } = useStore();
  const [viewing, setViewing] = useState<Rule | null>(null);

  useEffect(() => { refreshRules(); }, [projectRoot]);

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      <div style={{
        fontFamily: 'var(--font-mono)', fontSize: 10,
        textTransform: 'uppercase', letterSpacing: '0.1em',
        color: 'var(--fg-2)', marginBottom: 8,
      }}>
        rules — AGENTS.md / CLAUDE.md / .cursor/rules/ / .forge/rules/ injected into system prompt
      </div>

      {rules.length === 0 && (
        <div style={{ color: 'var(--fg-2)', fontSize: 11, fontFamily: 'var(--font-mono)', marginTop: 20 }}>
          no rules found — create an AGENTS.md in project root, or add files under .cursor/rules/*.md
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        {rules.map(r => (
          <div key={r.path} style={{
            border: 'var(--border)',
            borderRadius: 'var(--radius)',
            background: 'var(--bg-1)',
            padding: '10px 12px',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <div
                className={`switch ${r.enabled ? 'on' : ''}`}
                onClick={() => toggleRule(r.path, !r.enabled)}
                title={r.enabled ? 'disable' : 'enable'}
              />
              <div style={{
                flex: 1, minWidth: 0,
                fontFamily: 'var(--font-mono)', fontWeight: 500,
                color: 'var(--fg-0)', fontSize: 13,
              }}>
                {r.name}
              </div>
              <span className="badge">{r.source}</span>
              <button style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => setViewing(r)}>
                view
              </button>
            </div>
            <div style={{
              marginTop: 6, fontSize: 10, color: 'var(--fg-2)',
              fontFamily: 'var(--font-mono)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {r.path}
            </div>
          </div>
        ))}
      </div>

      {viewing && (
        <div className="cmd-backdrop" onClick={() => setViewing(null)}>
          <div className="cmd-box" style={{ width: 780, maxHeight: '80vh' }} onClick={(e) => e.stopPropagation()}>
            <div style={{
              padding: '10px 14px', borderBottom: 'var(--border)',
              display: 'flex', alignItems: 'center', gap: 8,
              fontFamily: 'var(--font-mono)',
            }}>
              <span style={{ color: 'var(--accent)' }}>rule:</span>
              <span style={{ flex: 1 }}>{viewing.name}</span>
              <button onClick={() => setViewing(null)}>close</button>
            </div>
            <pre style={{
              margin: 0, padding: 14,
              maxHeight: 'calc(80vh - 50px)', overflow: 'auto',
              background: 'var(--bg-0)', fontSize: 11, lineHeight: 1.55,
              whiteSpace: 'pre-wrap',
            }}>
              {viewing.content}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
