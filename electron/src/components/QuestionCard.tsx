import React, { useEffect, useState } from 'react';
import { useStore } from '../store/useStore';
import type { AskQuestion } from '../types';

/**
 * Inline multiple-choice card rendered above the composer whenever the
 * agent calls the `ask_question` tool. Matches the pattern users expect
 * from Cursor / Claude Desktop: the model asks, the user clicks, and the
 * answer streams back into the conversation.
 *
 * Single-select questions commit on click. Multi-select shows a submit
 * button that activates once at least one option is picked. Questions in
 * the same tool call are answered together before submission so the model
 * receives the whole batch in one tool result.
 */
export default function QuestionCard() {
  const pending = useStore(s => s.pendingQuestion);
  const respond = useStore(s => s.respondToQuestion);

  // Answers keyed by question id -> single string (single-select) or array
  // of strings (multi-select). Reset when a new question batch arrives so
  // chained asks don't leak state between rounds.
  const [answers, setAnswers] = useState<Record<string, string | string[]>>({});

  useEffect(() => { setAnswers({}); }, [pending?.request_id]);

  if (!pending) return null;
  const questions = pending.questions || [];
  if (questions.length === 0) return null;

  function pickSingle(q: AskQuestion, optionId: string) {
    // Auto-submit when every question has an answer and all are single-select.
    const next = { ...answers, [q.id]: optionId };
    setAnswers(next);
    maybeAutoSubmit(next);
  }

  function toggleMulti(q: AskQuestion, optionId: string) {
    const cur = Array.isArray(answers[q.id]) ? [...(answers[q.id] as string[])] : [];
    const idx = cur.indexOf(optionId);
    if (idx >= 0) cur.splice(idx, 1);
    else cur.push(optionId);
    setAnswers({ ...answers, [q.id]: cur });
  }

  function maybeAutoSubmit(candidate: Record<string, string | string[]>) {
    const allSingle = questions.every(q => !q.allow_multiple);
    const allAnswered = questions.every(q => {
      const v = candidate[q.id];
      return typeof v === 'string' && !!v;
    });
    if (allSingle && allAnswered) {
      respond(pending.request_id, candidate);
    }
  }

  function submit() {
    respond(pending.request_id, answers);
  }

  const canSubmit = questions.every(q => {
    const v = answers[q.id];
    if (q.allow_multiple) return Array.isArray(v) && v.length > 0;
    return typeof v === 'string' && !!v;
  });

  return (
    <div
      style={{
        border: '1px solid var(--accent-2)',
        borderRadius: 'var(--radius)',
        background: 'var(--bg-1)',
        padding: 14,
        display: 'flex',
        flexDirection: 'column',
        gap: 14,
      }}
    >
      <div style={{
        fontFamily: 'var(--font-mono)',
        fontSize: 10,
        textTransform: 'uppercase',
        letterSpacing: '0.12em',
        color: 'var(--accent-2)',
      }}>
        agent question{questions.length > 1 ? `s (${questions.length})` : ''}
      </div>

      {questions.map((q, qi) => {
        const multi = !!q.allow_multiple;
        const cur = answers[q.id];
        const selected = (optionId: string): boolean => {
          if (multi) return Array.isArray(cur) && cur.includes(optionId);
          return cur === optionId;
        };
        return (
          <div key={q.id} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{
              fontSize: 13,
              color: 'var(--fg-0)',
              lineHeight: 1.45,
              whiteSpace: 'pre-wrap',
            }}>
              {questions.length > 1 && (
                <span style={{
                  color: 'var(--fg-2)',
                  fontFamily: 'var(--font-mono)',
                  marginRight: 6,
                }}>
                  {qi + 1}.
                </span>
              )}
              {q.prompt}
              {multi && (
                <span style={{
                  marginLeft: 8,
                  fontSize: 10,
                  color: 'var(--fg-2)',
                  fontFamily: 'var(--font-mono)',
                }}>
                  (pick one or more)
                </span>
              )}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {q.options.map(opt => {
                const isSel = selected(opt.id);
                return (
                  <button
                    key={opt.id}
                    onClick={() => (multi ? toggleMulti(q, opt.id) : pickSingle(q, opt.id))}
                    style={{
                      textAlign: 'left',
                      padding: '8px 12px',
                      borderRadius: 'var(--radius)',
                      border: isSel ? '1px solid var(--accent-2)' : '1px solid var(--border-color, #333)',
                      background: isSel ? 'var(--bg-2)' : 'var(--bg-0, transparent)',
                      color: 'var(--fg-0)',
                      cursor: 'pointer',
                      fontFamily: 'var(--font-sans)',
                      fontSize: 13,
                      lineHeight: 1.4,
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 10,
                      transition: 'background 120ms ease, border-color 120ms ease',
                    }}
                  >
                    <span style={{
                      fontFamily: 'var(--font-mono)',
                      fontSize: 11,
                      color: isSel ? 'var(--accent-2)' : 'var(--fg-2)',
                      minWidth: 18,
                      paddingTop: 1,
                    }}>
                      {opt.id}
                    </span>
                    <span style={{ flex: 1, whiteSpace: 'pre-wrap' }}>{opt.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        );
      })}

      {questions.some(q => q.allow_multiple) || questions.length > 1 ? (
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span style={{
            flex: 1,
            color: 'var(--fg-2)',
            fontFamily: 'var(--font-mono)',
            fontSize: 10,
          }}>
            click an option to pick · submit sends all answers to the agent
          </span>
          <button
            className="primary"
            disabled={!canSubmit}
            onClick={submit}
          >
            submit
          </button>
        </div>
      ) : null}
    </div>
  );
}
