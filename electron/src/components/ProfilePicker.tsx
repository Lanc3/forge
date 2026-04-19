import React from 'react';
import { useStore } from '../store/useStore';

export default function ProfilePicker() {
  const { profile, profiles, setProfile } = useStore();
  return (
    <select
      value={profile}
      onChange={(e) => setProfile(e.target.value)}
      title="Inference profile"
      style={{
        fontFamily: 'var(--font-mono)',
        fontSize: 11,
        padding: '4px 8px',
        background: 'var(--bg-2)',
        color: 'var(--fg-0)',
        border: 'var(--border)',
        borderRadius: 'var(--radius)',
        cursor: 'pointer',
      }}
    >
      {profiles.length === 0 && (
        <option value={profile}>{profile}</option>
      )}
      {profiles.map(p => (
        <option key={p.name} value={p.name}>{p.name}</option>
      ))}
    </select>
  );
}
