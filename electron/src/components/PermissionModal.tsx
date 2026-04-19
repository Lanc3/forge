import React, { useEffect } from 'react';
import { useStore } from '../store/useStore';
import type { PermissionRequest } from '../types';

export default function PermissionModal({ request }: { request: PermissionRequest }) {
  const { respondToPermission } = useStore();

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Enter') respondToPermission(request.request_id, true);
      if (e.key === 'Escape') respondToPermission(request.request_id, false);
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [request]);

  const command = request.tool_input.command || JSON.stringify(request.tool_input, null, 2);

  return (
    <div style={{
      position: 'fixed',
      inset: 0,
      background: 'rgba(0, 0, 0, 0.6)',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      zIndex: 1000,
    }}>
      <div style={{
        background: 'var(--bg-1)',
        border: '1px solid var(--warning)',
        borderRadius: 8,
        padding: 20,
        width: 540,
        boxShadow: '0 10px 40px rgba(0, 0, 0, 0.5)',
      }}>
        <div style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          marginBottom: 12,
        }}>
          <span style={{
            width: 10, height: 10,
            background: 'var(--warning)',
            borderRadius: '50%',
          }} className="shimmer" />
          <span style={{
            fontFamily: 'var(--font-mono)',
            fontSize: 11,
            textTransform: 'uppercase',
            letterSpacing: '0.1em',
            color: 'var(--warning)',
          }}>
            approval needed · {request.tool_name}
          </span>
        </div>

        <pre style={{
          margin: 0,
          padding: 12,
          background: 'var(--bg-0)',
          border: 'var(--border)',
          borderRadius: 'var(--radius)',
          fontSize: 12,
          maxHeight: 200,
          overflow: 'auto',
          whiteSpace: 'pre-wrap',
          color: 'var(--fg-0)',
        }}>
          {command}
        </pre>

        <div style={{
          display: 'flex',
          gap: 8,
          justifyContent: 'flex-end',
          marginTop: 16,
        }}>
          <button
            className="danger"
            onClick={() => respondToPermission(request.request_id, false)}
          >
            deny · esc
          </button>
          <button
            className="primary"
            onClick={() => respondToPermission(request.request_id, true)}
          >
            approve · enter
          </button>
        </div>
      </div>
    </div>
  );
}
