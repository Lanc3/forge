import React, { useEffect, useState } from 'react';
import { useStore, API_BASE } from '../store/useStore';

interface Checkpoint {
  bucket: number;
  created_at: number;
  patches: string[];
  paths: string[];
}

export default function CheckpointsPanel() {
  const { sessionId, turns } = useStore();
  const [checkpoints, setCheckpoints] = useState<Checkpoint[]>([]);

  async function refresh() {
    const res = await fetch(`${API_BASE}/api/checkpoints/session/${sessionId}`);
    if (res.ok) setCheckpoints(await res.json());
  }

  useEffect(() => { refresh(); }, [sessionId, turns]);

  async function revertAll() {
    if (!confirm(`Revert every patch in this session?`)) return;
    await fetch(`${API_BASE}/api/checkpoints/revert-all/${sessionId}`, { method: 'POST' });
    await refresh();
  }

  async function revertPatch(patchId: string) {
    await fetch(`${API_BASE}/api/patches/revert`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch_id: patchId }),
    });
    await refresh();
  }

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12,
        fontFamily: 'var(--font-mono)', fontSize: 10,
        textTransform: 'uppercase', letterSpacing: '0.1em',
        color: 'var(--fg-2)',
      }}>
        checkpoints ({checkpoints.length})
        <div style={{ flex: 1 }} />
        {checkpoints.length > 0 && (
          <button className="danger" onClick={revertAll}>revert all</button>
        )}
      </div>

      {checkpoints.length === 0 ? (
        <div style={{
          textAlign: 'center', marginTop: 60, color: 'var(--fg-2)',
          fontSize: 11, fontFamily: 'var(--font-mono)',
        }}>
          no checkpoints — the harness creates one per turn that edits files
        </div>
      ) : (
        checkpoints.slice().reverse().map((c, i) => (
          <div key={c.bucket} style={{
            border: 'var(--border)',
            borderRadius: 'var(--radius)',
            background: 'var(--bg-1)',
            marginBottom: 10, padding: 12,
          }}>
            <div style={{
              display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8,
              fontFamily: 'var(--font-mono)', fontSize: 11,
            }}>
              <span style={{ color: 'var(--accent)' }}>
                checkpoint #{checkpoints.length - i}
              </span>
              <span style={{ color: 'var(--fg-2)' }}>
                {new Date(c.created_at * 1000).toLocaleTimeString()}
              </span>
              <span className="badge">{c.patches.length} patches</span>
              <span className="badge blue">{c.paths.length} files</span>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              {c.paths.map(p => (
                <div key={p} style={{
                  fontFamily: 'var(--font-mono)', fontSize: 12,
                  color: 'var(--fg-1)',
                }}>
                  {p}
                </div>
              ))}
            </div>
            <div style={{ marginTop: 10, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {c.patches.map(pid => (
                <button key={pid} style={{ fontSize: 10, padding: '2px 6px' }}
                        onClick={() => revertPatch(pid)}>
                  revert {pid.slice(0, 8)}
                </button>
              ))}
            </div>
          </div>
        ))
      )}
    </div>
  );
}
