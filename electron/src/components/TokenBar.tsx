import React from 'react';
import { useStore } from '../store/useStore';

const HISTORY_BUDGET = 24000;  // matches agent_loop.HISTORY_TOKEN_BUDGET

export default function TokenBar() {
  const { tokenUsage, env } = useStore();

  // "context used" = last prompt tokens (what actually hit the model this turn).
  // Falls back to cumulative input+output if we haven't done a turn yet.
  const ctxUsed = tokenUsage.last_prompt || (tokenUsage.total_input + tokenUsage.total_output);
  const ctxMax = env?.n_ctx || 65536;
  const ctxPct = Math.min(100, Math.round((ctxUsed / ctxMax) * 100));

  const histUsed = tokenUsage.history_tokens || (tokenUsage.total_input + tokenUsage.total_output);
  const histPct = Math.min(100, Math.round((histUsed / HISTORY_BUDGET) * 100));

  let histColor = 'var(--accent-2)';
  if (histPct > 85) histColor = 'var(--danger)';
  else if (histPct > 70) histColor = 'var(--warning)';

  let ctxColor = 'var(--accent-2)';
  if (ctxPct > 85) ctxColor = 'var(--danger)';
  else if (ctxPct > 70) ctxColor = 'var(--warning)';

  const hasBreakdown =
    (tokenUsage.system_tokens ?? 0) +
    (tokenUsage.rag_tokens ?? 0) +
    (tokenUsage.history_only_tokens ?? 0) +
    (tokenUsage.tool_result_tokens ?? 0) > 0;

  const breakdownLine = hasBreakdown
    ? `\nlast prompt composition:\n` +
      `  system:       ${(tokenUsage.system_tokens ?? 0).toLocaleString()}\n` +
      `  retrieval:    ${(tokenUsage.rag_tokens ?? 0).toLocaleString()}\n` +
      `  history:      ${(tokenUsage.history_only_tokens ?? 0).toLocaleString()}\n` +
      `  tool results: ${(tokenUsage.tool_result_tokens ?? 0).toLocaleString()}\n` +
      `  (chars/token: ${(tokenUsage.chars_per_token ?? 4).toFixed(2)})`
    : '';

  return (
    <div
      title={
        `last prompt: ${tokenUsage.last_prompt.toLocaleString()}\n` +
        `last completion: ${tokenUsage.last_completion.toLocaleString()}\n` +
        `session total in: ${tokenUsage.total_input.toLocaleString()}\n` +
        `session total out: ${tokenUsage.total_output.toLocaleString()}` +
        breakdownLine
      }
      style={{
        display: 'flex', alignItems: 'center', gap: 10,
        fontFamily: 'var(--font-mono)', fontSize: 10,
        color: 'var(--fg-2)',
      }}
    >
      <Meter label="ctx"  pct={ctxPct}  color={ctxColor}
             value={`${ctxUsed.toLocaleString()}/${ctxMax.toLocaleString()}`} />
      <Meter label="hist" pct={histPct} color={histColor}
             value={`${histUsed.toLocaleString()}/${HISTORY_BUDGET.toLocaleString()}`} />
    </div>
  );
}

function Meter({ label, pct, color, value }: { label: string; pct: number; color: string; value: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <span>{label}</span>
      <div style={{
        width: 90, height: 5,
        background: 'var(--bg-3)',
        borderRadius: 3, overflow: 'hidden',
      }}>
        <div style={{
          width: `${pct}%`, height: '100%',
          background: color, transition: 'width 0.3s',
        }} />
      </div>
      <span style={{ color: 'var(--fg-1)', minWidth: 70, textAlign: 'right' }}>
        {value}
      </span>
    </div>
  );
}
