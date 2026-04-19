import React from 'react';
import { useStore } from '../store/useStore';

export default function SummarizingBanner() {
  const { summarizing } = useStore();
  if (!summarizing.active) return null;

  return (
    <div style={{
      display: 'flex',
      alignItems: 'center',
      gap: 10,
      padding: '10px 12px',
      background: 'var(--bg-2)',
      border: '1px dashed var(--warning)',
      borderRadius: 'var(--radius)',
      fontFamily: 'var(--font-mono)',
      fontSize: 11,
    }}>
      <span className="shimmer" style={{
        width: 8, height: 8,
        background: 'var(--warning)',
        borderRadius: '50%',
      }} />
      <span style={{ color: 'var(--warning)' }}>summarizing</span>
      <span style={{ color: 'var(--fg-2)' }}>{summarizing.progress || 'compressing history...'}</span>
    </div>
  );
}
