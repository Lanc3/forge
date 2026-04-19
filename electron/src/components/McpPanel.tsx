import React, { useEffect, useState } from 'react';
import { useStore } from '../store/useStore';

export default function McpPanel() {
  const { mcpServers, refreshMcp, saveMcpServer, removeMcpServer, restartMcpServer, projectRoot } = useStore();
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: '', command: '', args: '', enabled: true });

  useEffect(() => {
    refreshMcp();
    const t = setInterval(() => refreshMcp(), 5000);
    return () => clearInterval(t);
  }, [projectRoot]);

  function resetForm() {
    setForm({ name: '', command: '', args: '', enabled: true });
    setAdding(false);
  }

  async function save() {
    if (!form.name || !form.command) return;
    await saveMcpServer({
      name:    form.name,
      command: form.command,
      args:    form.args.split(/\s+/).filter(Boolean),
      enabled: form.enabled,
    });
    resetForm();
  }

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12,
      }}>
        <span style={{
          fontFamily: 'var(--font-mono)', fontSize: 10,
          textTransform: 'uppercase', letterSpacing: '0.1em',
          color: 'var(--fg-2)',
        }}>
          mcp servers ({mcpServers.filter(m => m.running).length}/{mcpServers.length} running)
        </span>
        <div style={{ flex: 1 }} />
        <button className="primary" onClick={() => setAdding(a => !a)}>
          {adding ? 'cancel' : '+ add server'}
        </button>
      </div>

      {adding && (
        <div style={{
          border: '1px dashed var(--accent)',
          borderRadius: 'var(--radius)',
          padding: 12, marginBottom: 14, background: 'var(--bg-1)',
        }}>
          <div className="field">
            <label>name</label>
            <input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="e.g. github" />
          </div>
          <div className="field">
            <label>command</label>
            <input value={form.command} onChange={e => setForm({ ...form, command: e.target.value })} placeholder="e.g. npx" />
          </div>
          <div className="field">
            <label>args (space-separated)</label>
            <input value={form.args} onChange={e => setForm({ ...form, args: e.target.value })} placeholder="e.g. -y @modelcontextprotocol/server-github" />
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
            <div className={`switch ${form.enabled ? 'on' : ''}`}
                 onClick={() => setForm({ ...form, enabled: !form.enabled })} />
            <span style={{ fontSize: 12 }}>enabled on start</span>
            <div style={{ flex: 1 }} />
            <button className="primary" onClick={save}>save</button>
          </div>
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {mcpServers.length === 0 && (
          <div style={{ color: 'var(--fg-2)', fontSize: 11, fontFamily: 'var(--font-mono)', marginTop: 20 }}>
            no mcp servers configured
          </div>
        )}
        {mcpServers.map(m => (
          <div key={m.name} style={{
            border: 'var(--border)',
            borderRadius: 'var(--radius)',
            background: 'var(--bg-1)',
            padding: '10px 12px',
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <span style={{
                width: 8, height: 8, borderRadius: '50%',
                background: m.running ? 'var(--success)' : (m.enabled ? 'var(--warning)' : 'var(--fg-2)'),
                flexShrink: 0,
              }} className={m.running ? '' : (m.enabled ? 'shimmer' : '')} />
              <span style={{
                fontFamily: 'var(--font-mono)', fontWeight: 500,
                color: 'var(--fg-0)', fontSize: 13,
              }}>
                {m.name}
              </span>
              <span className={`badge ${m.running ? 'green' : (m.enabled ? 'warn' : '')}`}>
                {m.running ? 'running' : (m.enabled ? 'starting' : 'disabled')}
              </span>
              {m.tools.length > 0 && (
                <span className="badge blue">{m.tools.length} tools</span>
              )}
              <div style={{ flex: 1 }} />
              <button style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => restartMcpServer(m.name)}>
                restart
              </button>
              <button style={{ fontSize: 11, padding: '2px 8px' }} className="danger" onClick={() => removeMcpServer(m.name)}>
                remove
              </button>
            </div>
            <div style={{
              marginTop: 6, fontFamily: 'var(--font-mono)', fontSize: 11,
              color: 'var(--fg-2)',
              overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {m.command} {(m.args || []).join(' ')}
            </div>
            {m.tools.length > 0 && (
              <div style={{ marginTop: 8, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {m.tools.map(t => (
                  <span key={t.name} className="badge" title={t.description}>
                    {t.name}
                  </span>
                ))}
              </div>
            )}
            {m.stderr && m.stderr.length > 0 && (
              <details style={{ marginTop: 8 }}>
                <summary style={{
                  cursor: 'pointer',
                  fontFamily: 'var(--font-mono)', fontSize: 10,
                  color: 'var(--fg-2)',
                }}>
                  stderr ({m.stderr.length} lines)
                </summary>
                <pre style={{
                  margin: 4, padding: 8, background: 'var(--bg-0)',
                  border: 'var(--border)', borderRadius: 4,
                  fontSize: 10, maxHeight: 160, overflow: 'auto',
                }}>
                  {m.stderr.join('\n')}
                </pre>
              </details>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
