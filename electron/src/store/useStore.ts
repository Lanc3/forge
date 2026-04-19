import { create } from 'zustand';
import type {
  AgentEvent, ChatTurn, PermissionRequest, ToolActivity, TokenUsage,
  TodoItem, Skill, Rule, McpServer, Mode, InferenceProfileInfo, ForgeSettings, EnvInfo,
  ModelState, PendingQuestion,
} from '../types';

const API_BASE = 'http://127.0.0.1:8790';
const WS_BASE  = 'ws://127.0.0.1:8790';

/** Bumped when tools (or revert) change files so the explorer refetches. */
const WORKSPACE_FILE_TOOLS = new Set(['write', 'edit']);

function uuid() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

interface Toast {
  id: string;
  kind: 'info' | 'error' | 'success';
  text: string;
}

export type RightPanelTab = 'chat' | 'diff' | 'todos' | 'skills' | 'mcp' | 'rules' | 'checkpoints';

interface ForgeState {
  sessionId: string;
  projectRoot: string | null;
  turns: ChatTurn[];
  pendingPermission: PermissionRequest | null;
  pendingQuestion: PendingQuestion | null;
  busy: boolean;
  tokenUsage: TokenUsage;
  summarizing: { active: boolean; progress: string };
  ws: WebSocket | null;
  reconnectAttempts: number;

  mode: Mode;
  profile: string;
  profiles: InferenceProfileInfo[];
  todos: TodoItem[];
  skills: Skill[];
  rules: Rule[];
  mcpServers: McpServer[];
  settings: ForgeSettings | null;
  env: EnvInfo | null;

  rightTab: RightPanelTab;
  commandPaletteOpen: boolean;
  settingsOpen: boolean;
  toasts: Toast[];

  // Model worker state (surfaced via the new MODEL_* WS events). The UI
  // disables sends until the supervisor reports READY, and queues anything
  // the user types while still loading.
  modelState: ModelState;
  modelInfo: Record<string, any>;
  pendingSend: string | null;

  /** Increment to force the file explorer to refetch from the API. */
  fileTreeEpoch: number;
  bumpFileTreeEpoch: () => void;

  // Actions
  setProjectRoot: (root: string) => void;
  connect: () => void;
  disconnect: () => void;
  sendMessage: (content: string) => void;
  cancel: () => void;
  clearHistory: () => void;
  compact: (preserve?: string) => void;
  setMode: (mode: Mode) => void;
  setProfile: (profile: string) => void;
  respondToPermission: (requestId: string, granted: boolean) => void;
  /** Submit the user's ask_question picks back to the agent. `answers`
   * maps question id -> picked option id (string) or list of picked ids
   * when allow_multiple is true. */
  respondToQuestion: (requestId: string, answers: Record<string, string | string[]>) => void;
  /** Stop an in-flight bash (dev server, etc.). Omit toolCallId to kill all for this session. */
  killBash: (toolCallId?: string) => Promise<void>;
  ingestEvent: (event: AgentEvent) => void;
  revertPatch: (patchId: string) => Promise<void>;

  setRightTab: (tab: RightPanelTab) => void;
  openCommandPalette: () => void;
  closeCommandPalette: () => void;
  openSettings: () => void;
  closeSettings: () => void;
  pushToast: (kind: Toast['kind'], text: string) => void;
  dismissToast: (id: string) => void;

  // Loaders for side-panel data
  refreshSkills: () => Promise<void>;
  refreshRules: () => Promise<void>;
  refreshMcp: () => Promise<void>;
  refreshSettings: () => Promise<void>;
  toggleSkill: (name: string, enabled: boolean) => Promise<void>;
  toggleRule: (path: string, enabled: boolean) => Promise<void>;
  saveMcpServer: (s: Partial<McpServer> & { name: string }) => Promise<void>;
  removeMcpServer: (name: string) => Promise<void>;
  restartMcpServer: (name: string) => Promise<void>;
}

export const useStore = create<ForgeState>((set, get) => ({
  sessionId: uuid(),
  projectRoot: null,
  turns: [],
  pendingPermission: null,
  pendingQuestion: null,
  busy: false,
  tokenUsage: {
    total_input: 0, total_output: 0,
    last_prompt: 0, last_completion: 0,
    history_tokens: 0,
  },
  summarizing: { active: false, progress: '' },
  ws: null,
  reconnectAttempts: 0,

  mode: 'agent',
  profile: 'gemma4_coder',
  profiles: [],
  todos: [],
  skills: [],
  rules: [],
  mcpServers: [],
  settings: null,
  env: null,

  rightTab: 'chat',
  commandPaletteOpen: false,
  settingsOpen: false,
  toasts: [],

  modelState: 'unknown',
  modelInfo: {},
  pendingSend: null,

  fileTreeEpoch: 0,
  bumpFileTreeEpoch: () => set(s => ({ fileTreeEpoch: s.fileTreeEpoch + 1 })),

  setProjectRoot: (root) => set({ projectRoot: root }),

  connect: () => {
    const { sessionId, projectRoot, ws: existing } = get();
    if (existing) existing.close();
    if (!projectRoot) return;

    const url = `${WS_BASE}/ws/agent/${sessionId}?project_root=${encodeURIComponent(projectRoot)}`;
    const ws = new WebSocket(url);
    ws.onopen = () => {
      set({ reconnectAttempts: 0 });
    };
    ws.onmessage = (e) => {
      try {
        const event: AgentEvent = JSON.parse(e.data);
        get().ingestEvent(event);
      } catch {}
    };
    ws.onclose = () => {
      set({ ws: null, busy: false });
      // Auto-reconnect with backoff
      const attempts = get().reconnectAttempts + 1;
      set({ reconnectAttempts: attempts });
      const delay = Math.min(15000, 500 * 2 ** attempts);
      if (get().projectRoot) {
        setTimeout(() => { if (!get().ws) get().connect(); }, delay);
      }
    };
    ws.onerror = () => {
      get().pushToast('error', 'websocket error — retrying...');
    };
    set({ ws });

    // Load side-panel data opportunistically
    fetch(`${API_BASE}/api/settings/profiles`).then(r => r.json())
      .then(profiles => set({ profiles })).catch(() => {});
    fetch(`${API_BASE}/api/settings/env`).then(r => r.json())
      .then(env => set({ env })).catch(() => {});
    get().refreshSkills();
    get().refreshRules();
    get().refreshMcp();
    get().refreshSettings();
  },

  disconnect: () => {
    const { ws } = get();
    if (ws) {
      ws.onclose = null;  // don't auto-reconnect
      ws.close();
    }
    set({ ws: null });
  },

  sendMessage: (content) => {
    const { ws, turns, modelState } = get();
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      get().connect();
      setTimeout(() => get().sendMessage(content), 200);
      return;
    }

    // Gemma 4 is still loading -- park the text and flush it as soon as
    // MODEL_READY arrives. The UI shows "waiting for model" so it's clear
    // the message wasn't dropped.
    if (modelState !== 'ready') {
      set({ pendingSend: content });
      return;
    }

    const userTurn: ChatTurn = {
      id: uuid(), role: 'user', content,
      thinking: '', tool_activities: [], timestamp: Date.now(),
    };
    const assistantTurn: ChatTurn = {
      id: uuid(), role: 'assistant', content: '',
      thinking: '', tool_activities: [], timestamp: Date.now(),
    };

    set({ turns: [...turns, userTurn, assistantTurn], busy: true });

    ws.send(JSON.stringify({
      type: 'user_message', content, session_id: get().sessionId,
    }));
  },

  cancel: () => {
    const { ws, sessionId } = get();
    if (!ws) return;
    ws.send(JSON.stringify({ type: 'cancel', session_id: sessionId }));
  },

  clearHistory: () => {
    const { ws, sessionId } = get();
    set({ turns: [], todos: [],
          tokenUsage: { total_input: 0, total_output: 0, last_prompt: 0, last_completion: 0, history_tokens: 0 },
    });
    if (ws) ws.send(JSON.stringify({ type: 'clear_history', session_id: sessionId }));
  },

  compact: (preserve?: string) => {
    const { ws, sessionId } = get();
    if (!ws) return;
    const payload: Record<string, any> = { type: 'compact', session_id: sessionId };
    if (preserve && preserve.trim()) payload.preserve = preserve.trim();
    ws.send(JSON.stringify(payload));
  },

  setMode: (mode) => {
    const { ws } = get();
    set({ mode });
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'mode_change', mode }));
    }
  },

  setProfile: (profile) => {
    const { ws } = get();
    set({ profile });
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'profile_change', profile }));
    }
  },

  respondToPermission: (requestId, granted) => {
    const { ws } = get();
    if (!ws) return;
    ws.send(JSON.stringify({
      type: 'permission_response', request_id: requestId, granted,
    }));
    set({ pendingPermission: null });
  },

  respondToQuestion: (requestId, answers) => {
    const { ws } = get();
    if (!ws) return;
    ws.send(JSON.stringify({
      type: 'question_response', request_id: requestId, answers,
    }));
    set({ pendingQuestion: null });
  },

  killBash: async (toolCallId) => {
    const { sessionId } = get();
    try {
      const res = await fetch(`${API_BASE}/api/bash/kill`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: sessionId,
          tool_call_id: toolCallId ?? null,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        const killed: string[] = data.killed || [];
        get().pushToast(
          'info',
          killed.length ? `Stopping shell (${killed.length})…` : 'No matching running shell.',
        );
      } else {
        get().pushToast('error', 'Could not stop shell');
      }
    } catch {
      get().pushToast('error', 'Could not stop shell');
    }
  },

  ingestEvent: (event) => {
    const { turns, tokenUsage } = get();
    const lastIdx = turns.length - 1;
    const lastTurn = turns[lastIdx];

    const patchLast = (mut: (t: ChatTurn) => ChatTurn) => {
      if (!lastTurn || lastTurn.role !== 'assistant') return;
      const updated = mut(lastTurn);
      set({ turns: [...turns.slice(0, -1), updated] });
    };

    switch (event.type) {
      case 'turn_start':
        set({ busy: true });
        break;

      case 'content_delta':
        patchLast(t => ({ ...t, content: t.content + (event.content || '') }));
        break;

      case 'thinking_delta':
        patchLast(t => ({ ...t, thinking: t.thinking + (event.content || '') }));
        break;

      case 'tool_start':
        patchLast(t => ({
          ...t,
          tool_activities: [
            ...t.tool_activities,
            {
              tool_call_id: event.tool_call_id,
              tool_name:    event.tool_name,
              tool_input:   event.tool_input || {},
              status:       'running',
              stream_lines: [],
              started_at:   event.timestamp * 1000,
            },
          ],
        }));
        break;

      case 'tool_stream':
        patchLast(t => ({
          ...t,
          tool_activities: t.tool_activities.map(a =>
            a.tool_call_id === event.tool_call_id
              ? { ...a, stream_lines: [...a.stream_lines, { stream: event.stream, line: event.line }].slice(-200) }
              : a
          ),
        }));
        break;

      case 'tool_result': {
        patchLast(t => ({
          ...t,
          tool_activities: t.tool_activities.map(a =>
            a.tool_call_id === event.tool_call_id
              ? {
                  ...a,
                  status:       event.is_error ? 'error' : 'completed',
                  content:      event.content,
                  metadata:     event.metadata,
                  finished_at:  event.timestamp * 1000,
                }
              : a
          ),
        }));
        const tn = event.tool_name as string | undefined;
        if (!event.is_error && tn && WORKSPACE_FILE_TOOLS.has(tn)) {
          set(s => ({ fileTreeEpoch: s.fileTreeEpoch + 1 }));
        }
        break;
      }

      case 'permission_request':
        set({ pendingPermission: {
          request_id:   event.request_id,
          tool_call_id: event.tool_call_id,
          tool_name:    event.tool_name,
          tool_input:   event.tool_input || {},
        }});
        break;

      case 'permission_denied':
        set({ pendingPermission: null });
        patchLast(t => ({
          ...t,
          tool_activities: t.tool_activities.map(a =>
            a.tool_call_id === event.tool_call_id ? { ...a, status: 'denied' } : a
          ),
        }));
        break;

      case 'permission_granted':
        set({ pendingPermission: null });
        break;

      case 'question_request':
        set({ pendingQuestion: {
          request_id:   event.request_id,
          tool_call_id: event.tool_call_id || '',
          questions:    Array.isArray(event.questions) ? event.questions : [],
        }});
        break;

      case 'question_answered':
        // Dismiss the card if the backend tells us the answer was accepted
        // (e.g. a second client responded, or a cancel flushed the futures).
        if (get().pendingQuestion?.request_id === event.request_id) {
          set({ pendingQuestion: null });
        }
        break;

      case 'token_usage':
        set({ tokenUsage: {
          total_input:    event.total_input    ?? tokenUsage.total_input,
          total_output:   event.total_output   ?? tokenUsage.total_output,
          last_prompt:    event.input_tokens   ?? tokenUsage.last_prompt,
          last_completion:event.output_tokens  ?? tokenUsage.last_completion,
          history_tokens: event.history_tokens ?? tokenUsage.history_tokens,
          system_tokens:           event.system_tokens           ?? tokenUsage.system_tokens,
          rag_tokens:              event.rag_tokens              ?? tokenUsage.rag_tokens,
          history_only_tokens:     event.history_only_tokens     ?? tokenUsage.history_only_tokens,
          tool_result_tokens:      event.tool_result_tokens      ?? tokenUsage.tool_result_tokens,
          estimated_prompt_tokens: event.estimated_prompt_tokens ?? tokenUsage.estimated_prompt_tokens,
          chars_per_token:         event.chars_per_token         ?? tokenUsage.chars_per_token,
        }});
        break;

      case 'summarizing':
        set({ summarizing: {
          active: !event.done,
          progress: event.progress || '',
        }});
        break;

      case 'todos_update':
        set({ todos: event.todos || [] });
        break;

      case 'mode_change':
        set({ mode: event.mode });
        break;

      case 'session_state':
        set({
          mode:    event.mode    ?? get().mode,
          profile: event.profile ?? get().profile,
          todos:   event.todos   ?? get().todos,
          tokenUsage: {
            ...tokenUsage,
            total_input:  event.total_input  ?? tokenUsage.total_input,
            total_output: event.total_output ?? tokenUsage.total_output,
          },
        });
        break;

      case 'turn_complete':
        set({ busy: false });
        break;

      case 'error':
        set({ busy: false });
        patchLast(t => ({
          ...t,
          error: event.error || 'unknown error',
          error_raw_excerpt: event.raw_excerpt || undefined,
          error_kind: event.kind || undefined,
        }));
        get().pushToast('error', event.error || 'unknown error');
        break;

      // --- Sub-agent lifecycle (nested under the owning sub_agent pill) ---
      case 'sub_agent_turn_start':
      case 'sub_agent_tool_start':
      case 'sub_agent_token_usage':
      case 'sub_agent_complete': {
        const parentId = event.parent_tool_call_id || '';
        if (!parentId) break;
        patchLast(t => ({
          ...t,
          tool_activities: t.tool_activities.map(a => {
            if (a.tool_call_id !== parentId) return a;
            const cur = a.sub_agent || {
              child_session_id: event.child_session_id || '',
              turns: 0, tools: [],
              input_tokens: 0, output_tokens: 0,
              completed: false,
            };
            let nxt = { ...cur };
            if (event.type === 'sub_agent_turn_start') {
              nxt.turns = event.turn_index ?? (cur.turns + 1);
              nxt.child_session_id = event.child_session_id || cur.child_session_id;
            } else if (event.type === 'sub_agent_tool_start') {
              nxt.tools = [...cur.tools, {
                tool_name: event.tool_name || '',
                tool_input: event.tool_input || {},
              }].slice(-12);
            } else if (event.type === 'sub_agent_token_usage') {
              nxt.input_tokens = (event.input_tokens ?? cur.input_tokens) || cur.input_tokens;
              nxt.output_tokens = (event.output_tokens ?? cur.output_tokens) || cur.output_tokens;
            } else if (event.type === 'sub_agent_complete') {
              nxt.completed = true;
              nxt.elapsed_ms = event.elapsed_ms ?? cur.elapsed_ms;
              nxt.summary_length = event.summary_length ?? cur.summary_length;
            }
            return { ...a, sub_agent: nxt };
          }),
        }));
        if (event.type === 'sub_agent_complete') {
          set(s => ({ fileTreeEpoch: s.fileTreeEpoch + 1 }));
        }
        break;
      }

      // --- Model supervisor state ------------------------------------
      // Backend flattens event data onto the top-level JSON, so we read
      // model_path / load_time_ms / n_ctx / rc / attempt / delay_s straight
      // off `event` here.
      case 'model_loading':
        set({
          modelState: 'loading',
          modelInfo: {
            model_path: event.model_path,
          },
        });
        break;
      case 'model_ready': {
        set({
          modelState: 'ready',
          modelInfo: {
            load_time_ms: event.load_time_ms,
            n_ctx:        event.n_ctx,
            n_gpu_layers: event.n_gpu_layers,
          },
        });
        const pending = get().pendingSend;
        if (pending) {
          set({ pendingSend: null });
          setTimeout(() => get().sendMessage(pending), 50);
        }
        break;
      }
      case 'model_crashed':
        set({
          modelState: 'crashed',
          modelInfo: { rc: event.rc, error: event.error },
          busy: false,
        });
        get().pushToast('error',
          `model crashed${event.rc !== undefined ? ` (rc=${event.rc})` : ''}`);
        break;
      case 'model_respawning':
        set({
          modelState: 'respawning',
          modelInfo: {
            attempt: event.attempt,
            delay_s: event.delay_s,
            prev_rc: event.prev_rc,
          },
        });
        break;
    }
  },

  revertPatch: async (patchId) => {
    await fetch(`${API_BASE}/api/patches/revert`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ patch_id: patchId }),
    });
    get().bumpFileTreeEpoch();
  },

  // ---------- UI bits ----------
  setRightTab: (tab) => set({ rightTab: tab }),
  openCommandPalette: () => set({ commandPaletteOpen: true }),
  closeCommandPalette: () => set({ commandPaletteOpen: false }),
  openSettings: () => set({ settingsOpen: true }),
  closeSettings: () => set({ settingsOpen: false }),
  pushToast: (kind, text) => {
    const t: Toast = { id: uuid(), kind, text };
    set({ toasts: [...get().toasts, t] });
    setTimeout(() => get().dismissToast(t.id), 5000);
  },
  dismissToast: (id) => set({ toasts: get().toasts.filter(t => t.id !== id) }),

  // ---------- side-panel fetchers ----------
  refreshSkills: async () => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    try {
      const res = await fetch(`${API_BASE}/api/skills/list?root=${encodeURIComponent(projectRoot)}`);
      set({ skills: await res.json() });
    } catch {}
  },

  refreshRules: async () => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    try {
      const res = await fetch(`${API_BASE}/api/rules/list?root=${encodeURIComponent(projectRoot)}`);
      set({ rules: await res.json() });
    } catch {}
  },

  refreshMcp: async () => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    try {
      const res = await fetch(`${API_BASE}/api/mcp/list?root=${encodeURIComponent(projectRoot)}`);
      set({ mcpServers: await res.json() });
    } catch {}
  },

  refreshSettings: async () => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    try {
      const res = await fetch(`${API_BASE}/api/settings/get?root=${encodeURIComponent(projectRoot)}`);
      const settings = await res.json();
      set({ settings, mode: settings.mode, profile: settings.profile });
    } catch {}
  },

  toggleSkill: async (name, enabled) => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/skills/toggle`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, name, enabled }),
    });
    await get().refreshSkills();
  },

  toggleRule: async (path, enabled) => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/rules/toggle`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, path, enabled }),
    });
    await get().refreshRules();
  },

  saveMcpServer: async (s) => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/mcp/upsert`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        root:    projectRoot,
        name:    s.name,
        command: s.command || '',
        args:    s.args || [],
        env:     {},
        enabled: s.enabled ?? true,
      }),
    });
    await get().refreshMcp();
  },

  removeMcpServer: async (name) => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/mcp/remove`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, name }),
    });
    await get().refreshMcp();
  },

  restartMcpServer: async (name) => {
    const { projectRoot } = get();
    if (!projectRoot) return;
    await fetch(`${API_BASE}/api/mcp/restart`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: projectRoot, name }),
    });
    await get().refreshMcp();
  },
}));

export { API_BASE, WS_BASE };
