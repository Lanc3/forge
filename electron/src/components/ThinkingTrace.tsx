import React, { useEffect, useRef, useState } from 'react';

interface Props {
  text: string;
  active: boolean;
}

export default function ThinkingTrace({ text, active }: Props) {
  const [open, setOpen] = useState(active);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (active) setOpen(true);
    else if (text.length === 0) setOpen(false);
  }, [active, text.length]);

  useEffect(() => {
    if (open && bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [text, open]);

  if (!text) return null;

  return (
    <div className="thinking-block">
      <div className="thinking-head" onClick={() => setOpen(o => !o)}>
        <span>{open ? '▾' : '▸'}</span>
        <span className={active ? 'shimmer' : ''}>
          {active ? 'thinking...' : 'thought for a moment'}
        </span>
        <span style={{
          marginLeft: 'auto',
          color: 'var(--fg-2)',
          fontSize: 10,
        }}>
          {text.length.toLocaleString()} chars
        </span>
      </div>
      {open && (
        <div ref={bodyRef} className="thinking-body">
          {text}
          {active && <span className="caret" />}
        </div>
      )}
    </div>
  );
}
