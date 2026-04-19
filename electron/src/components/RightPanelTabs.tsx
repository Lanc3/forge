import React from 'react';
import { useStore, RightPanelTab } from '../store/useStore';

const TABS: { id: RightPanelTab; label: string }[] = [
  { id: 'chat',        label: 'chat' },
  { id: 'diff',        label: 'diff' },
  { id: 'todos',       label: 'todos' },
  { id: 'skills',      label: 'skills' },
  { id: 'mcp',         label: 'mcp' },
  { id: 'rules',       label: 'rules' },
  { id: 'checkpoints', label: 'checkpoints' },
];

export default function RightPanelTabs() {
  const { rightTab, setRightTab, todos, skills, rules, mcpServers } = useStore();
  const todoCount  = todos.filter(t => t.status !== 'completed' && t.status !== 'cancelled').length;
  const skillCount = skills.filter(s => s.enabled).length;
  const ruleCount  = rules.filter(r => r.enabled).length;
  const mcpCount   = mcpServers.filter(m => m.running).length;

  function count(id: RightPanelTab): number | null {
    switch (id) {
      case 'todos':  return todoCount  || null;
      case 'skills': return skillCount || null;
      case 'rules':  return ruleCount  || null;
      case 'mcp':    return mcpCount   || null;
      default: return null;
    }
  }

  return (
    <div className="tab-row">
      {TABS.map(t => {
        const n = count(t.id);
        return (
          <button
            key={t.id}
            className={`tab ${rightTab === t.id ? 'active' : ''}`}
            onClick={() => setRightTab(t.id)}
          >
            {t.label}
            {n !== null && <span className="count">{n}</span>}
          </button>
        );
      })}
    </div>
  );
}
