import React, { useEffect, useRef, useState } from 'react';
import { useStore, API_BASE } from '../store/useStore';
import ActivityPill from './ActivityPill';
import SummarizingBanner from './SummarizingBanner';
import ThinkingTrace from './ThinkingTrace';
import MarkdownMessage from './MarkdownMessage';
import ModelStatusStrip from './ModelStatusStrip';
import QuestionCard from './QuestionCard';

interface FileMatch {
  name: string;
  path: string;
  is_dir: boolean;
}

interface SlashEntry {
  cmd: string;
  desc: string;
  /** Built-in handled by the switch in submit(); otherwise it's a skill. */
  kind: 'builtin' | 'skill';
  /** Skill name (without leading slash) — only set when kind === 'skill'. */
  skillName?: string;
}

const BUILTIN_SLASH_COMMANDS: SlashEntry[] = [
  { cmd: '/clear',   desc: 'clear conversation history', kind: 'builtin' },
  { cmd: '/compact', desc: 'force summarize long history (optionally: /compact preserve <instructions>)', kind: 'builtin' },
  { cmd: '/mode',    desc: '<agent|plan|ask> — switch mode', kind: 'builtin' },
  { cmd: '/model',   desc: '<profile> — switch inference profile', kind: 'builtin' },
  { cmd: '/skills',  desc: 'open skills panel', kind: 'builtin' },
  { cmd: '/mcp',     desc: 'open mcp panel', kind: 'builtin' },
  { cmd: '/rules',   desc: 'open rules panel', kind: 'builtin' },
  { cmd: '/help',    desc: 'show this list', kind: 'builtin' },
];

const BUILTIN_NAMES = new Set(BUILTIN_SLASH_COMMANDS.map(c => c.cmd.slice(1)));

/** Thin wrapper so the card gets padding + margin consistent with the
 *  rest of the chat pane but stays out of the scrollable turns list. */
function QuestionCardWrapper() {
  const pending = useStore(s => s.pendingQuestion);
  if (!pending) return null;
  return (
    <div style={{ padding: '0 12px 12px' }}>
      <QuestionCard />
    </div>
  );
}

export default function ChatPanel() {
  const {
    turns, busy, sendMessage, cancel,
    clearHistory, compact, setMode, setProfile,
    setRightTab, projectRoot, todos,
    modelState, skills,
  } = useStore();

  // Merge built-ins with every enabled skill so the slash menu surfaces
  // user-authored skills like /start, /plan, /review, etc. Skill names that
  // collide with a built-in command are skipped so built-in behaviour wins.
  const allSlashCommands: SlashEntry[] = React.useMemo(() => {
    const skillEntries: SlashEntry[] = (skills || [])
      .filter(s => s.enabled && !BUILTIN_NAMES.has(s.name))
      .map(s => ({
        cmd: `/${s.name}`,
        desc: s.description || `skill · ${s.source || 'user'}`,
        kind: 'skill',
        skillName: s.name,
      }));
    // Built-ins first (stable ordering), then skills sorted alphabetically.
    skillEntries.sort((a, b) => a.cmd.localeCompare(b.cmd));
    return [...BUILTIN_SLASH_COMMANDS, ...skillEntries];
  }, [skills]);
  const modelReady = modelState === 'ready' || modelState === 'unknown';
  const [input, setInput] = useState('');
  const [slashOpen, setSlashOpen] = useState(false);
  const [slashIdx, setSlashIdx] = useState(0);
  const [atOpen, setAtOpen] = useState(false);
  const [atMatches, setAtMatches] = useState<FileMatch[]>([]);
  const [atIdx, setAtIdx] = useState(0);
  const [atQuery, setAtQuery] = useState('');
  const scrollRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({
      top: scrollRef.current.scrollHeight,
      behavior: 'smooth',
    });
  }, [turns, busy]);

  // Detect slash / @ triggers after input changes
  useEffect(() => {
    const caret = textRef.current?.selectionStart ?? input.length;
    const before = input.slice(0, caret);

    // Slash command: only when it's the very first char of the message.
    // Accept hyphens / underscores / digits so multi-word skill names
    // like "/consolidate-memory" or "/setup-cowork" keep the menu open.
    if (/^\/[a-zA-Z0-9_-]*$/.test(before) && turns.length >= 0) {
      setSlashOpen(true); setSlashIdx(0);
    } else {
      setSlashOpen(false);
    }

    // @ mentions: @ followed by non-space up to caret
    const atMatch = before.match(/(^|\s)@([^\s@]{0,80})$/);
    if (atMatch) {
      const q = atMatch[2];
      setAtQuery(q);
      setAtOpen(true);
      setAtIdx(0);
      if (projectRoot) {
        fetch(`${API_BASE}/api/files/search?root=${encodeURIComponent(projectRoot)}&q=${encodeURIComponent(q)}&limit=12`)
          .then(r => r.ok ? r.json() : [])
          .then(matches => setAtMatches(Array.isArray(matches) ? matches : []))
          .catch(() => setAtMatches([]));
      }
    } else {
      setAtOpen(false);
    }
  }, [input, projectRoot, turns.length]);

  function applyAtPick(m: FileMatch) {
    const caret = textRef.current?.selectionStart ?? input.length;
    const before = input.slice(0, caret).replace(/@[^\s@]*$/, `@${m.path} `);
    const after = input.slice(caret);
    const next = before + after;
    setInput(next);
    setAtOpen(false);
    setTimeout(() => textRef.current?.focus(), 0);
  }

  function applySlashPick(cmd: string) {
    setInput(cmd + ' ');
    setSlashOpen(false);
    setTimeout(() => textRef.current?.focus(), 0);
  }

  function submit() {
    const msg = input.trim();
    if (!msg || busy) return;

    // Slash-command handling
    if (msg.startsWith('/')) {
      const [cmd, ...rest] = msg.slice(1).split(/\s+/);
      const arg = rest.join(' ');
      switch (cmd) {
        case 'clear':   clearHistory(); setInput(''); return;
        case 'compact': {
          // "/compact preserve <instructions>" → passes the instructions
          // through to the summarizer as a preservation hint.
          let preserve: string | undefined;
          if (rest[0] === 'preserve') preserve = rest.slice(1).join(' ');
          else if (arg) preserve = arg;
          compact(preserve);
          setInput('');
          return;
        }
        case 'mode':
          if (arg === 'agent' || arg === 'plan' || arg === 'ask') setMode(arg);
          setInput(''); return;
        case 'model':
          if (arg) setProfile(arg);
          setInput(''); return;
        case 'skills': setRightTab('skills'); setInput(''); return;
        case 'mcp':    setRightTab('mcp');    setInput(''); return;
        case 'rules':  setRightTab('rules');  setInput(''); return;
        case 'help':
          // Keep it in input so user sees the help — insert into a local system turn? Just clear for now.
          setInput(''); return;
      }

      // Not a built-in — check if it matches a user skill. If so, rewrite
      // the message into a natural-language invocation so the agent will
      // call skill_load(name) and follow the skill's SKILL.md.
      const skill = (skills || []).find(s => s.enabled && s.name === cmd);
      if (skill) {
        const extra = arg ? `\n\nUser input: ${arg}` : '';
        sendMessage(
          `Please invoke the "${skill.name}" skill (call the skill_load tool with name="${skill.name}", then follow its instructions).${extra}`
        );
        setInput('');
        return;
      }
    }

    sendMessage(msg);
    setInput('');
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (slashOpen) {
      const filtered = allSlashCommands.filter(s => s.cmd.startsWith(input));
      if (e.key === 'ArrowDown') { e.preventDefault(); setSlashIdx(i => Math.min(filtered.length - 1, i + 1)); return; }
      if (e.key === 'ArrowUp')   { e.preventDefault(); setSlashIdx(i => Math.max(0, i - 1)); return; }
      if (e.key === 'Tab' || (e.key === 'Enter' && filtered[slashIdx])) {
        e.preventDefault();
        applySlashPick(filtered[slashIdx].cmd);
        return;
      }
      if (e.key === 'Escape') { setSlashOpen(false); return; }
    }
    if (atOpen && atMatches.length > 0) {
      if (e.key === 'ArrowDown') { e.preventDefault(); setAtIdx(i => Math.min(atMatches.length - 1, i + 1)); return; }
      if (e.key === 'ArrowUp')   { e.preventDefault(); setAtIdx(i => Math.max(0, i - 1)); return; }
      if (e.key === 'Tab' || e.key === 'Enter') {
        e.preventDefault();
        applyAtPick(atMatches[atIdx]);
        return;
      }
      if (e.key === 'Escape') { setAtOpen(false); return; }
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  }

  const filteredSlash = allSlashCommands.filter(s => s.cmd.startsWith(input));
  const activeTurnId = turns[turns.length - 1]?.id;

  return (
    <>
      <div
        ref={scrollRef}
        style={{
          flex: 1, overflow: 'auto',
          padding: '16px 20px 8px',
          display: 'flex', flexDirection: 'column', gap: 18,
        }}
      >
        {turns.length === 0 && (
          <div style={{
            color: 'var(--fg-2)',
            fontSize: 12, textAlign: 'center',
            marginTop: 60, fontFamily: 'var(--font-mono)',
          }}>
            <div style={{ marginBottom: 8 }}>ask the harness to build, edit, or investigate your code</div>
            <div style={{ fontSize: 10, color: 'var(--fg-2)', opacity: 0.8 }}>
              type / for commands — type @ to mention files
            </div>
          </div>
        )}

        {turns.map(turn => {
          const isActive = turn.id === activeTurnId && busy;
          return (
            <div key={turn.id}>
              {turn.role === 'user' ? (
                <div style={{
                  background: 'var(--bg-2)',
                  border: 'var(--border)',
                  borderLeft: '2px solid var(--accent-2)',
                  borderRadius: 'var(--radius)',
                  padding: '10px 14px',
                  fontSize: 13,
                  whiteSpace: 'pre-wrap',
                  lineHeight: 1.5,
                }}>
                  {turn.content}
                </div>
              ) : (
                <div style={{ fontSize: 13 }}>
                  <ThinkingTrace
                    text={turn.thinking}
                    active={isActive && !turn.content && turn.tool_activities.length === 0}
                  />
                  {turn.tool_activities.length > 0 && (
                    <div style={{
                      display: 'flex', flexDirection: 'column',
                      gap: 4, marginBottom: 10,
                    }}>
                      {turn.tool_activities.map(a => (
                        <ActivityPill key={a.tool_call_id} activity={a} />
                      ))}
                    </div>
                  )}
                  {turn.content && (
                    <MarkdownMessage text={turn.content} streaming={isActive} />
                  )}
                  {isActive && !turn.content && turn.tool_activities.length === 0 && !turn.thinking && (
                    <div className="shimmer" style={{
                      color: 'var(--fg-2)',
                      fontFamily: 'var(--font-mono)',
                      fontSize: 11,
                    }}>
                      reasoning...
                    </div>
                  )}
                  {turn.error && (
                    <div style={{
                      marginTop: 8,
                      padding: '6px 10px',
                      border: '1px solid var(--danger)',
                      borderRadius: 'var(--radius)',
                      color: 'var(--danger)',
                      fontFamily: 'var(--font-mono)',
                      fontSize: 11,
                    }}>
                      <div>{turn.error}</div>
                      {turn.error_raw_excerpt && (
                        <details style={{ marginTop: 6 }}>
                          <summary style={{ cursor: 'pointer', opacity: 0.8 }}>
                            raw model output (what failed to parse)
                          </summary>
                          <pre style={{
                            marginTop: 6,
                            padding: 8,
                            background: 'var(--bg-1)',
                            border: '1px solid var(--border-color, #333)',
                            borderRadius: 4,
                            color: 'var(--fg-2)',
                            fontSize: 10,
                            lineHeight: 1.4,
                            maxHeight: 240,
                            overflow: 'auto',
                            whiteSpace: 'pre-wrap',
                            wordBreak: 'break-word',
                          }}>
                            {turn.error_raw_excerpt}
                          </pre>
                        </details>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}

        {todos.length > 0 && (
          <div style={{
            border: 'var(--border)',
            borderRadius: 'var(--radius)',
            background: 'var(--bg-1)',
            padding: '8px 12px',
          }}>
            <div style={{
              fontFamily: 'var(--font-mono)', fontSize: 10,
              textTransform: 'uppercase', letterSpacing: '0.08em',
              color: 'var(--fg-2)', marginBottom: 6,
            }}>
              todos ({todos.filter(t => t.status === 'completed').length}/{todos.length})
            </div>
            {todos.map(t => {
              const icon = t.status === 'completed' ? '✓'
                : t.status === 'in_progress' ? '◐'
                : t.status === 'cancelled' ? '✗' : '○';
              const color = t.status === 'completed' ? 'var(--success)'
                : t.status === 'in_progress' ? 'var(--accent)'
                : t.status === 'cancelled' ? 'var(--fg-2)' : 'var(--fg-1)';
              const decoration = t.status === 'completed' || t.status === 'cancelled' ? 'line-through' : 'none';
              return (
                <div key={t.id} style={{
                  display: 'flex', gap: 8, padding: '2px 0',
                  fontSize: 12, color, textDecoration: decoration,
                }}>
                  <span className={t.status === 'in_progress' ? 'shimmer' : ''} style={{ width: 12 }}>{icon}</span>
                  <span style={{ flex: 1 }}>{t.content}</span>
                </div>
              );
            })}
          </div>
        )}

        <SummarizingBanner />
      </div>

      <ModelStatusStrip />

      <QuestionCardWrapper />

      <div style={{
        borderTop: 'var(--border)',
        padding: 12,
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
        position: 'relative',
      }}>
        {slashOpen && filteredSlash.length > 0 && (
          <div className="menu-popup" style={{ maxHeight: 320, overflowY: 'auto' }}>
            {filteredSlash.map((s, i) => (
              <div
                key={s.cmd}
                className={`menu-item ${i === slashIdx ? 'selected' : ''}`}
                onMouseDown={(e) => { e.preventDefault(); applySlashPick(s.cmd); }}
              >
                <span style={{
                  color: s.kind === 'skill' ? 'var(--accent-2)' : 'var(--accent)',
                  minWidth: 110,
                }}>
                  {s.cmd}
                </span>
                {s.kind === 'skill' && (
                  <span style={{
                    fontSize: 9,
                    textTransform: 'uppercase',
                    letterSpacing: '0.08em',
                    color: 'var(--fg-2)',
                    border: '1px solid var(--border-color, #333)',
                    borderRadius: 3,
                    padding: '0 4px',
                    marginRight: 6,
                  }}>
                    skill
                  </span>
                )}
                <span className="desc">{s.desc}</span>
              </div>
            ))}
          </div>
        )}

        {atOpen && atMatches.length > 0 && (
          <div className="menu-popup">
            {atMatches.map((m, i) => (
              <div
                key={m.path}
                className={`menu-item ${i === atIdx ? 'selected' : ''}`}
                onMouseDown={(e) => { e.preventDefault(); applyAtPick(m); }}
              >
                <span style={{ color: m.is_dir ? 'var(--accent-2)' : 'var(--fg-0)', minWidth: 140 }}>
                  {m.is_dir ? '📁 ' : ''}{m.name}
                </span>
                <span className="desc">{m.path}</span>
              </div>
            ))}
          </div>
        )}

        <textarea
          ref={textRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="describe the change you want — / for commands, @ for files"
          rows={3}
          style={{ width: '100%', fontFamily: 'var(--font-sans)' }}
        />
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span style={{
            color: 'var(--fg-2)',
            fontFamily: 'var(--font-mono)',
            fontSize: 10,
          }}>
            ⏎ send · ⇧⏎ newline · / commands · @ files
          </span>
          <div style={{ flex: 1 }} />
          {busy ? (
            <button className="danger" onClick={cancel}>cancel</button>
          ) : (
            <button
              className="primary"
              disabled={!input.trim() || !modelReady}
              onClick={submit}
              title={!modelReady ? 'Gemma 4 is still loading' : undefined}
            >
              {modelReady ? 'send' : 'loading...'}
            </button>
          )}
        </div>
      </div>
    </>
  );
}
