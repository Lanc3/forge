import React, { useEffect, useState } from 'react';
import { useStore, API_BASE } from '../store/useStore';

export default function SettingsModal() {
  const {
    closeSettings, env, profile, mode, profiles,
    projectRoot, settings, refreshSettings,
    setMode, setProfile,
  } = useStore();

  const [saving, setSaving] = useState(false);

  useEffect(() => { refreshSettings(); }, [projectRoot]);

  async function persist(patch: Record<string, any>) {
    if (!projectRoot) return;
    setSaving(true);
    try {
      await fetch(`${API_BASE}/api/settings/set`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: projectRoot, settings: patch }),
      });
      await refreshSettings();
    } finally { setSaving(false); }
  }

  return (
    <div className="cmd-backdrop" onClick={closeSettings}>
      <div className="cmd-box" style={{ width: 600, maxHeight: '85vh' }} onClick={e => e.stopPropagation()}>
        <div style={{
          padding: '12px 16px', borderBottom: 'var(--border)',
          display: 'flex', alignItems: 'center',
          fontFamily: 'var(--font-mono)', fontSize: 12,
        }}>
          <span style={{ color: 'var(--accent)' }}>settings</span>
          <div style={{ flex: 1 }} />
          {saving && <span className="shimmer" style={{ color: 'var(--fg-2)', fontSize: 11 }}>saving…</span>}
          <button onClick={closeSettings} style={{ marginLeft: 10 }}>close</button>
        </div>
        <div style={{ padding: 16, overflow: 'auto', maxHeight: 'calc(85vh - 54px)' }}>
          <div style={{
            fontFamily: 'var(--font-mono)', fontSize: 10,
            textTransform: 'uppercase', letterSpacing: '0.1em',
            color: 'var(--fg-2)', marginBottom: 10,
          }}>
            runtime
          </div>

          <div className="field">
            <label>mode</label>
            <select value={mode} onChange={e => {
              setMode(e.target.value as any);
              persist({ mode: e.target.value });
            }}>
              <option value="agent">agent — full autonomy</option>
              <option value="plan">plan — read-only + sub-agent</option>
              <option value="ask">ask — read-only Q&A</option>
            </select>
          </div>

          <div className="field">
            <label>inference profile</label>
            <select value={profile} onChange={e => {
              setProfile(e.target.value);
              persist({ profile: e.target.value });
            }}>
              {profiles.map(p => (
                <option key={p.name} value={p.name}>
                  {p.name} — {p.description}
                </option>
              ))}
            </select>
          </div>

          <div style={{
            marginTop: 24, marginBottom: 10,
            fontFamily: 'var(--font-mono)', fontSize: 10,
            textTransform: 'uppercase', letterSpacing: '0.1em',
            color: 'var(--fg-2)',
          }}>
            project
          </div>
          <div className="field">
            <label>project root</label>
            <input readOnly value={projectRoot || ''} />
          </div>

          <div style={{
            marginTop: 24, marginBottom: 10,
            fontFamily: 'var(--font-mono)', fontSize: 10,
            textTransform: 'uppercase', letterSpacing: '0.1em',
            color: 'var(--fg-2)',
          }}>
            backend
          </div>
          {env ? (
            <div style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--fg-1)' }}>
              <div><span style={{ color: 'var(--fg-2)' }}>model:</span> {env.model_path}</div>
              <div><span style={{ color: 'var(--fg-2)' }}>n_ctx:</span> {env.n_ctx.toLocaleString()} tokens</div>
              <div><span style={{ color: 'var(--fg-2)' }}>python:</span> {env.python_exe}</div>
              <div><span style={{ color: 'var(--fg-2)' }}>host:</span> {env.host}:{env.port}</div>
            </div>
          ) : (
            <div style={{ color: 'var(--fg-2)', fontSize: 11, fontFamily: 'var(--font-mono)' }}>
              loading…
            </div>
          )}

          {settings && (
            <>
              <div style={{
                marginTop: 24, marginBottom: 10,
                fontFamily: 'var(--font-mono)', fontSize: 10,
                textTransform: 'uppercase', letterSpacing: '0.1em',
                color: 'var(--fg-2)',
              }}>
                context engineering
              </div>
              <div style={{
                fontFamily: 'var(--font-mono)', fontSize: 10,
                color: 'var(--fg-2)', marginBottom: 10,
              }}>
                Controls how Forge packs the prompt. Defaults match the pre-upgrade
                behavior; switching to <b>balanced</b> + <b>protect_last_k=3</b> +
                <b> tool_result_max_chars=8000</b> reproduces a Cursor-style
                context diet.
              </div>

              <div className="field">
                <label>retrieval mode</label>
                <select
                  value={settings.retrieval_mode ?? 'full'}
                  onChange={e => persist({ retrieval_mode: e.target.value })}
                >
                  <option value="off">off — no code chunks (system prompt only)</option>
                  <option value="minimal">minimal — only files named in the query</option>
                  <option value="balanced">balanced — path-first, then TF-IDF fill</option>
                  <option value="full">full — current TF-IDF across repo</option>
                </select>
              </div>

              <div className="field">
                <label>chunk budget (tokens; 0 = default 32,000)</label>
                <input
                  type="number" min={0}
                  defaultValue={settings.chunk_budget_tokens ?? 0}
                  onBlur={e => persist({ chunk_budget_tokens: Math.max(0, Number(e.target.value) || 0) })}
                />
              </div>

              <div className="field">
                <label>tool result max chars (0 = unlimited)</label>
                <input
                  type="number" min={0}
                  defaultValue={settings.tool_result_max_chars ?? 0}
                  onBlur={e => persist({ tool_result_max_chars: Math.max(0, Number(e.target.value) || 0) })}
                />
              </div>

              <div className="field">
                <label>protect last K turns on summarize (0 = replace-all)</label>
                <input
                  type="number" min={0} max={20}
                  defaultValue={settings.protect_last_k ?? 0}
                  onBlur={e => persist({ protect_last_k: Math.max(0, Number(e.target.value) || 0) })}
                />
              </div>

              <div className="field">
                <label>
                  <input
                    type="checkbox"
                    checked={settings.auto_compact !== false}
                    onChange={e => persist({ auto_compact: e.target.checked })}
                  />
                  {' '}auto-compact when history crosses threshold
                </label>
              </div>

              <div className="field">
                <label>
                  <input
                    type="checkbox"
                    checked={!!settings.honor_gitignore}
                    onChange={e => persist({ honor_gitignore: e.target.checked })}
                  />
                  {' '}honor .gitignore + .forgeignore in indexer and glob/grep
                </label>
              </div>

              <div style={{
                marginTop: 24, marginBottom: 10,
                fontFamily: 'var(--font-mono)', fontSize: 10,
                textTransform: 'uppercase', letterSpacing: '0.1em',
                color: 'var(--fg-2)',
              }}>
                toggles
              </div>
              <div style={{
                fontFamily: 'var(--font-mono)', fontSize: 11,
                color: 'var(--fg-2)',
              }}>
                Manage per-skill and per-rule toggles in the <b>skills</b> and <b>rules</b> tabs.
                Manage MCP servers in the <b>mcp</b> tab.
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
