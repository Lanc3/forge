import React, { useEffect, useState } from 'react';
import { useStore, API_BASE } from '../store/useStore';

interface FileNode {
  name: string;
  path: string;
  is_dir: boolean;
  children?: FileNode[];
}

async function fetchTree(root: string, subpath: string = ''): Promise<FileNode[]> {
  const resp = await fetch(`${API_BASE}/api/files/list?root=${encodeURIComponent(root)}&path=${encodeURIComponent(subpath)}`);
  if (!resp.ok) return [];
  return resp.json();
}

function Entry({
  node,
  depth,
  projectRoot,
  fileTreeEpoch,
}: {
  node: FileNode;
  depth: number;
  projectRoot: string;
  fileTreeEpoch: number;
}) {
  const [open, setOpen] = useState(false);
  const [children, setChildren] = useState<FileNode[]>([]);

  useEffect(() => {
    if (!node.is_dir || !open || !projectRoot) return;
    let cancelled = false;
    fetchTree(projectRoot, node.path).then(data => {
      if (!cancelled) setChildren(data);
    });
    return () => { cancelled = true; };
  }, [open, projectRoot, node.path, node.is_dir, fileTreeEpoch]);

  function toggle() {
    if (!node.is_dir) return;
    setOpen(o => !o);
  }

  return (
    <>
      <div
        onClick={toggle}
        style={{
          padding: `3px 8px 3px ${8 + depth * 14}px`,
          fontSize: 12,
          color: node.is_dir ? 'var(--fg-0)' : 'var(--fg-1)',
          cursor: node.is_dir ? 'pointer' : 'default',
          userSelect: 'none',
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          fontFamily: 'var(--font-mono)',
        }}
        onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--bg-2)'; }}
        onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
      >
        <span style={{ color: 'var(--fg-2)', width: 10, fontSize: 10 }}>
          {node.is_dir ? (open ? '▾' : '▸') : ''}
        </span>
        {node.name}
      </div>
      {open && children.map(c => (
        <Entry
          key={c.path}
          node={c}
          depth={depth + 1}
          projectRoot={projectRoot}
          fileTreeEpoch={fileTreeEpoch}
        />
      ))}
    </>
  );
}

export default function FileTree() {
  const projectRoot = useStore(s => s.projectRoot);
  const fileTreeEpoch = useStore(s => s.fileTreeEpoch);
  const bumpFileTreeEpoch = useStore(s => s.bumpFileTreeEpoch);
  const [roots, setRoots] = useState<FileNode[]>([]);

  useEffect(() => {
    if (projectRoot) fetchTree(projectRoot).then(setRoots);
  }, [projectRoot, fileTreeEpoch]);

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === 'visible') bumpFileTreeEpoch();
    };
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, [bumpFileTreeEpoch]);

  return (
    <div>
      <div style={{
        padding: '10px 12px',
        fontSize: 10,
        textTransform: 'uppercase',
        letterSpacing: '0.1em',
        color: 'var(--fg-2)',
        fontFamily: 'var(--font-mono)',
        fontWeight: 500,
      }}>
        explorer
      </div>
      {roots.map(n => (
        <Entry
          key={n.path}
          node={n}
          depth={0}
          projectRoot={projectRoot || ''}
          fileTreeEpoch={fileTreeEpoch}
        />
      ))}
    </div>
  );
}
