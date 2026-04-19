import React, { useEffect, useState } from 'react';
import { diffLines } from 'diff';
import { useStore, API_BASE } from '../store/useStore';
import type { Patch } from '../types';

interface FullPatch {
  patch_id: string;
  path: string;
  old_text?: string;
  new_text?: string;
  created_at: number;
}

async function fetchPatches(sessionId: string): Promise<Patch[]> {
  const resp = await fetch(`${API_BASE}/api/patches/session/${sessionId}`);
  if (!resp.ok) return [];
  return resp.json();
}

async function fetchPatch(patchId: string): Promise<FullPatch | null> {
  const resp = await fetch(`${API_BASE}/api/patches/${patchId}`);
  if (!resp.ok) return null;
  return resp.json();
}

function DiffBlock({ oldText, newText }: { oldText: string; newText: string }) {
  const changes = diffLines(oldText, newText);
  return (
    <pre style={{
      margin: 0,
      padding: '8px 0',
      fontSize: 12,
      lineHeight: 1.5,
      overflow: 'auto',
    }}>
      {changes.map((part, i) => {
        const bg = part.added ? 'var(--diff-add)' : part.removed ? 'var(--diff-del)' : 'transparent';
        const bd = part.added ? 'var(--diff-add-ln)' : part.removed ? 'var(--diff-del-ln)' : 'transparent';
        const marker = part.added ? '+' : part.removed ? '−' : ' ';
        const color = part.added ? 'var(--success)' : part.removed ? 'var(--danger)' : 'var(--fg-1)';
        return (
          <div key={i} style={{
            background: bg,
            borderLeft: `2px solid ${bd}`,
            padding: '1px 12px 1px 8px',
            color,
          }}>
            {part.value.split('\n').slice(0, -1).map((line, j) => (
              <div key={j}><span style={{ color: 'var(--fg-2)', marginRight: 8 }}>{marker}</span>{line}</div>
            ))}
          </div>
        );
      })}
    </pre>
  );
}

export default function DiffViewer() {
  const { sessionId, turns, revertPatch } = useStore();
  const [patches, setPatches] = useState<Patch[]>([]);
  const [fullPatches, setFullPatches] = useState<Record<string, FullPatch>>({});

  async function refresh() {
    const p = await fetchPatches(sessionId);
    setPatches(p);
    for (const patch of p) {
      if (!fullPatches[patch.patch_id]) {
        const full = await fetchPatch(patch.patch_id);
        if (full) setFullPatches(prev => ({ ...prev, [patch.patch_id]: full }));
      }
    }
  }

  useEffect(() => { refresh(); }, [sessionId, turns]);

  async function handleRevert(patchId: string) {
    await revertPatch(patchId);
    await refresh();
  }

  return (
    <div style={{ flex: 1, overflow: 'auto' }}>
      <div style={{
        padding: '10px 16px',
        fontSize: 10,
        textTransform: 'uppercase',
        letterSpacing: '0.1em',
        color: 'var(--fg-2)',
        fontFamily: 'var(--font-mono)',
        fontWeight: 500,
        borderBottom: 'var(--border)',
        display: 'flex',
        alignItems: 'center',
        gap: 8,
      }}>
        changes
        <span style={{
          color: 'var(--fg-0)',
          background: 'var(--bg-2)',
          padding: '1px 6px',
          borderRadius: 3,
          fontSize: 10,
        }}>
          {patches.length}
        </span>
      </div>

      {patches.length === 0 ? (
        <div style={{
          textAlign: 'center',
          color: 'var(--fg-2)',
          fontFamily: 'var(--font-mono)',
          fontSize: 11,
          marginTop: 60,
        }}>
          no changes yet — ask the harness to edit a file
        </div>
      ) : (
        <div style={{ padding: '8px 0' }}>
          {patches.slice().reverse().map(p => {
            const full = fullPatches[p.patch_id];
            return (
              <div key={p.patch_id} style={{
                margin: '8px 12px',
                border: 'var(--border)',
                borderRadius: 'var(--radius)',
                background: 'var(--bg-1)',
                overflow: 'hidden',
              }}>
                <div style={{
                  padding: '8px 12px',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 12,
                  borderBottom: 'var(--border)',
                  background: 'var(--bg-2)',
                }}>
                  <span style={{
                    fontFamily: 'var(--font-mono)',
                    fontSize: 11,
                    color: 'var(--fg-0)',
                    flex: 1,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}>
                    {p.path}
                  </span>
                  <span style={{
                    fontSize: 10,
                    color: 'var(--fg-2)',
                    fontFamily: 'var(--font-mono)',
                  }}>
                    {p.patch_id}
                  </span>
                  <button onClick={() => handleRevert(p.patch_id)} style={{ fontSize: 11, padding: '2px 8px' }}>
                    revert
                  </button>
                </div>
                {full && (
                  <DiffBlock oldText={full.old_text || ''} newText={full.new_text || ''} />
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
