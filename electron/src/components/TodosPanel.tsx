import React from 'react';
import { useStore } from '../store/useStore';

const STATUS_META: Record<string, { icon: string; color: string; label: string }> = {
  pending:     { icon: '○', color: 'var(--fg-1)', label: 'pending' },
  in_progress: { icon: '◐', color: 'var(--accent)', label: 'in progress' },
  completed:   { icon: '✓', color: 'var(--success)', label: 'done' },
  cancelled:   { icon: '✗', color: 'var(--fg-2)', label: 'cancelled' },
};

export default function TodosPanel() {
  const { todos } = useStore();
  const done = todos.filter(t => t.status === 'completed').length;

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 10,
        marginBottom: 16,
        fontFamily: 'var(--font-mono)', fontSize: 11,
        color: 'var(--fg-2)',
      }}>
        <span style={{
          fontSize: 10, textTransform: 'uppercase', letterSpacing: '0.1em',
        }}>
          todos
        </span>
        {todos.length > 0 && (
          <span className="badge">{done}/{todos.length}</span>
        )}
      </div>

      {todos.length === 0 ? (
        <div style={{
          textAlign: 'center', marginTop: 60,
          color: 'var(--fg-2)', fontSize: 11,
          fontFamily: 'var(--font-mono)',
        }}>
          no todos — the harness will create some for complex tasks
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {todos.map(t => {
            const meta = STATUS_META[t.status] || STATUS_META.pending;
            const strike = t.status === 'completed' || t.status === 'cancelled';
            return (
              <div key={t.id} style={{
                display: 'flex', alignItems: 'flex-start', gap: 10,
                padding: '8px 10px',
                background: 'var(--bg-1)',
                border: 'var(--border)',
                borderLeft: `3px solid ${meta.color}`,
                borderRadius: 'var(--radius)',
                fontSize: 13,
              }}>
                <span
                  className={t.status === 'in_progress' ? 'shimmer' : ''}
                  style={{ color: meta.color, width: 14, fontFamily: 'var(--font-mono)' }}
                >
                  {meta.icon}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{
                    color: strike ? 'var(--fg-2)' : 'var(--fg-0)',
                    textDecoration: strike ? 'line-through' : 'none',
                    lineHeight: 1.45,
                  }}>
                    {t.content}
                  </div>
                </div>
                <span className={`badge ${
                  t.status === 'completed'   ? 'green' :
                  t.status === 'in_progress' ? 'accent' :
                  t.status === 'cancelled'   ? '' : ''
                }`}>
                  {meta.label}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
