export type Mode = 'agent' | 'plan' | 'ask';

export type EventType =
  | 'content_delta'
  | 'thinking_delta'
  | 'tool_start'
  | 'tool_stream'
  | 'tool_result'
  | 'permission_request'
  | 'permission_granted'
  | 'permission_denied'
  | 'question_request'
  | 'question_answered'
  | 'turn_complete'
  | 'turn_start'
  | 'summarizing'
  | 'error'
  | 'token_usage'
  | 'todos_update'
  | 'mode_change'
  | 'session_state'
  // Sub-agent lifecycle bubbled up from child AgentLoop
  | 'sub_agent_turn_start'
  | 'sub_agent_tool_start'
  | 'sub_agent_token_usage'
  | 'sub_agent_complete'
  // Model worker supervisor lifecycle
  | 'model_loading'
  | 'model_ready'
  | 'model_crashed'
  | 'model_respawning';

export type ModelState = 'unknown' | 'loading' | 'ready' | 'crashed' | 'respawning';

export interface SubAgentActivity {
  child_session_id: string;
  turns: number;
  tools: { tool_name: string; tool_input: Record<string, any> }[];
  input_tokens: number;
  output_tokens: number;
  completed: boolean;
  elapsed_ms?: number;
  summary_length?: number;
}

export interface AgentEvent {
  type: EventType;
  session_id: string;
  timestamp: number;
  [key: string]: any;
}

export interface ToolActivity {
  tool_call_id: string;
  tool_name: string;
  tool_input: Record<string, any>;
  status: 'running' | 'completed' | 'error' | 'denied';
  content?: string;
  stream_lines: { stream: string; line: string }[];
  metadata?: Record<string, any>;
  started_at: number;
  finished_at?: number;
  // For sub_agent tool calls, the child AgentLoop bubbles up selected
  // events that we render as a nested activity strip underneath.
  sub_agent?: SubAgentActivity;
}

export interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  thinking: string;
  tool_activities: ToolActivity[];
  timestamp: number;
  error?: string;
  // When the backend flagged a tool-call parse failure, it sends an excerpt
  // of the raw model output so the user (and we) can see *why* no tool ran.
  error_raw_excerpt?: string;
  error_kind?: string;
}

export interface PermissionRequest {
  request_id: string;
  tool_call_id: string;
  tool_name: string;
  tool_input: Record<string, any>;
}

export interface QuestionOption {
  id: string;
  label: string;
}

export interface AskQuestion {
  id: string;
  prompt: string;
  options: QuestionOption[];
  allow_multiple?: boolean;
}

export interface PendingQuestion {
  request_id: string;
  tool_call_id: string;
  questions: AskQuestion[];
}

export interface Patch {
  patch_id: string;
  path: string;
  old_preview: string;
  new_preview: string;
  created_at: number;
}

export interface TokenUsage {
  total_input: number;
  total_output: number;
  last_prompt: number;
  last_completion: number;
  history_tokens: number;
  // Optional per-component breakdown emitted by the backend (Phase A metering).
  // Any of these may be 0 if the server hasn't produced a turn yet.
  system_tokens?: number;
  rag_tokens?: number;
  history_only_tokens?: number;
  tool_result_tokens?: number;
  estimated_prompt_tokens?: number;
  chars_per_token?: number;
}

export interface TodoItem {
  id: string;
  content: string;
  status: 'pending' | 'in_progress' | 'completed' | 'cancelled';
}

export interface Skill {
  name: string;
  description: string;
  path: string;
  root_dir: string;
  source: string;
  enabled: boolean;
}

export interface Rule {
  name: string;
  path: string;
  source: string;
  content: string;
  enabled: boolean;
}

export interface McpTool {
  name: string;
  description: string;
}

export interface McpServer {
  name: string;
  enabled: boolean;
  command: string;
  args: string[];
  running: boolean;
  tools: McpTool[];
  stderr: string[];
}

export interface InferenceProfileInfo {
  name: string;
  description: string;
}

export interface ForgeSettings {
  mode: string;
  profile: string;
  skill_toggles: Record<string, boolean>;
  rule_toggles: Record<string, boolean>;
  extra_skill_roots: string[];
  // Context engineering knobs (Phase B-D of the agent-context-control plan).
  retrieval_mode?: 'off' | 'minimal' | 'balanced' | 'full';
  chunk_budget_tokens?: number;
  repo_map_tokens?: number;
  tool_result_max_chars?: number;
  protect_last_k?: number;
  auto_compact?: boolean;
  honor_gitignore?: boolean;
}

export interface EnvInfo {
  model_path: string;
  python_exe: string;
  backend_root: string;
  n_ctx: number;
  host: string;
  port: number;
}
