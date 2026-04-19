import React, { useEffect, useRef, useState } from 'react';
import type { ToolActivity } from '../types';
import { useStore } from '../store/useStore';

const TOOL_VERBS: Record<string, string> = {
  bash:         'running',
  view:         'reading',
  edit:         'editing',
  write:        'writing',
  glob:         'finding',
  grep:         'searching',
  sub_agent:    'delegating',
  memory_write: 'remembering',
  memory_read:  'recalling',
  skill_load:   'loading skill',
  todo_write:   'updating todos',
};

function targetLabel(input: Record<string, any>): string {
  return (
    input.path ||
    input.file_path ||
    input.pattern ||
    input.command?.slice(0, 80) ||
    input.prompt?.slice(0, 80) ||
    input.key ||
    input.search ||
    input.name ||
    ''
  );
}

export default function ActivityPill({ activity }: { activity: ToolActivity }) {
  const killBash = useStore(s => s.killBash);
  const [expanded, setExpanded] = useState(false);
  const streamRef = useRef<HTMLPreElement>(null);

  const verb = TOOL_VERBS[activity.tool_name] || activity.tool_name;
  const target = targetLabel(activity.tool_input);
  const running = activity.status === 'running';
  const hasStream = activity.stream_lines.length > 0;
  const hasOutput = hasStream || !!activity.content;

  // Auto-expand while running and live lines streaming
  useEffect(() => {
    if (running && hasStream) setExpanded(true);
  }, [running, hasStream]);

  useEffect(() => {
    if (expanded && streamRef.current) {
      streamRef.current.scrollTop = streamRef.current.scrollHeight;
    }
  }, [activity.stream_lines.length, activity.content, expanded]);

  const statusColor = {
    running:   'var(--accent)',
    completed: 'var(--success)',
    error:     'var(--danger)',
    denied:    'var(--warning)',
  }[activity.status];

  const duration = activity.finished_at
    ? ((activity.finished_at - activity.started_at) / 1000).toFixed(1)
    : null;

  return (
    <div style={{
      borderLeft: `2px solid ${statusColor}`,
      paddingLeft: 10,
      fontFamily: 'var(--font-mono)',
      fontSize: 11,
    }}>
      <div
        onClick={() => hasOutput && setExpanded(x => !x)}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          cursor: hasOutput ? 'pointer' : 'default',
          color: 'var(--fg-1)',
          lineHeight: '20px',
        }}
      >
        <span
          className={running ? 'shimmer' : ''}
          style={{
            width: 6, height: 6, borderRadius: '50%',
            background: statusColor, flexShrink: 0,
          }}
        />
        <span style={{ color: 'var(--fg-0)', fontWeight: 500 }}>{verb}</span>
        {target && (
          <span style={{
            color: 'var(--fg-2)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            flex: 1,
            minWidth: 0,
          }}>
            {target}
          </span>
        )}
        {duration && (
          <span style={{ color: 'var(--fg-2)', fontSize: 10 }}>{duration}s</span>
        )}
        {activity.tool_name === 'bash' && running && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              killBash(activity.tool_call_id);
            }}
            style={{
              flexShrink: 0,
              fontSize: 10,
              padding: '2px 8px',
              borderRadius: 4,
              border: '1px solid var(--danger)',
              background: 'var(--bg-1)',
              color: 'var(--danger)',
              cursor: 'pointer',
              fontFamily: 'var(--font-mono)',
            }}
          >
            Stop
          </button>
        )}
        {activity.metadata?.user_killed && (
          <span className="badge" style={{ borderColor: 'var(--warning)', color: 'var(--warning)' }}>
            stopped
          </span>
        )}
        {activity.metadata?.exit_code !== undefined && !activity.metadata?.user_killed && (
          <span className={`badge ${activity.metadata.exit_code === 0 ? 'green' : 'danger'}`}>
            exit {activity.metadata.exit_code}
          </span>
        )}
        {activity.sub_agent && (
          <span style={{
            color: 'var(--accent-2)',
            fontSize: 10,
            fontFamily: 'var(--font-mono)',
          }}>
            turn {activity.sub_agent.turns}
            {activity.sub_agent.tools.length > 0 && ` · ${activity.sub_agent.tools.length} tools`}
          </span>
        )}
        {hasOutput && (
          <span style={{ color: 'var(--fg-2)', fontSize: 10, width: 10, textAlign: 'right' }}>
            {expanded ? '−' : '+'}
          </span>
        )}
      </div>

      {activity.sub_agent && activity.sub_agent.tools.length > 0 && (
        <div style={{
          marginTop: 4,
          marginLeft: 12,
          paddingLeft: 8,
          borderLeft: '1px dashed var(--fg-2)',
          display: 'flex',
          flexDirection: 'column',
          gap: 2,
        }}>
          {activity.sub_agent.tools.slice(-6).map((t, i) => {
            const subTarget = targetLabel(t.tool_input || {});
            const subVerb = TOOL_VERBS[t.tool_name] || t.tool_name;
            return (
              <div key={i} style={{
                fontSize: 10,
                color: 'var(--fg-2)',
                display: 'flex', gap: 6, alignItems: 'center',
                fontFamily: 'var(--font-mono)',
              }}>
                <span style={{ color: 'var(--accent-2)' }}>↳</span>
                <span>{subVerb}</span>
                {subTarget && (
                  <span style={{
                    overflow: 'hidden', textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap', minWidth: 0, flex: 1,
                  }}>{subTarget}</span>
                )}
              </div>
            );
          })}
          {activity.sub_agent.completed && activity.sub_agent.elapsed_ms !== undefined && (
            <div style={{
              fontSize: 10, color: 'var(--fg-2)',
              fontFamily: 'var(--font-mono)', marginLeft: 14,
            }}>
              done · {(activity.sub_agent.elapsed_ms / 1000).toFixed(1)}s
              {activity.sub_agent.summary_length !== undefined && (
                ` · ${activity.sub_agent.summary_length} chars`
              )}
            </div>
          )}
        </div>
      )}

      {expanded && (
        <pre ref={streamRef} style={{
          marginTop: 6,
          padding: 8,
          background: 'var(--bg-0)',
          border: 'var(--border)',
          borderRadius: 4,
          fontSize: 11,
          maxHeight: 240,
          overflow: 'auto',
          whiteSpace: 'pre-wrap',
          color: 'var(--fg-1)',
        }}>
          {hasStream ? (
            activity.stream_lines.map((l, i) => (
              <div key={i} style={{
                color: l.stream === 'stderr' ? 'var(--warning)' : 'var(--fg-1)',
              }}>
                {l.line}
              </div>
            ))
          ) : (
            activity.content
          )}
          {running && hasStream && <span className="caret" />}
        </pre>
      )}
    </div>
  );
}
