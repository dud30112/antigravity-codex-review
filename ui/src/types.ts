export type SessionStatus = 'running' | 'completed' | 'aborted' | 'idle' | 'awaiting_confirmation';
export type IsolationMode = 'read-only' | 'worktree' | 'workspace-write';

export interface CommandRecord {
  id: string;
  command: string;
  cwd?: string | null;
  status: string;
  exit_code?: number | null;
  duration_ms?: number | null;
  output_preview: string;
  output_truncated: boolean;
}

export interface FileChangeRecord {
  path: string;
  change_type: string;
  move_path?: string | null;
}

export interface AssistantBlock {
  id: string;
  phase: string;
  text: string;
  timestamp?: string | null;
}

export interface TokenUsageSummary {
  input_tokens: number;
  cached_input_tokens: number;
  output_tokens: number;
  reasoning_output_tokens: number;
  total_tokens: number;
}

export interface TurnDetail {
  compacted?: boolean;
  deferred?:boolean;
  preview_only?:boolean;
  round_index: number;
  turn_id: string;
  status: SessionStatus;
  model?: string | null;
  effort?: string | null;
  is_delegated: boolean;
  source_model?: string | null;
  delegation_round?: number | null;
  isolation_mode?: IsolationMode | null;
  worktree_path?: string | null;
  prompt: string;
  started_at?: string | null;
  completed_at?: string | null;
  duration_ms?: number | null;
  reasoning_summaries: string[];
  assistant_messages: AssistantBlock[];
  commands: CommandRecord[];
  workspace_changes?:string[];
  preexisting_changes?:string[];
  changed_files: FileChangeRecord[];
  command_count: number;
  changed_file_count: number;
  error_reason?: string | null;
  desktop_model?: string | null;
  desktop_reasoning_effort?: string | null;
  desktop_warning?: string | null;
  error_code?: string | null;
  token_usage?: TokenUsageSummary | null;
}

export interface SessionSummary {
  execution_dir?:string | null;
  match_round?:number | null;
  mixed?:boolean;
  activity?: string | null;
  task_started_at?: string | null;
  session_id: string;
  title: string;
  project_dir: string;
  project_name: string;
  git_branch?: string | null;
  model?: string | null;
  reasoning_effort?: string | null;
  originator?: string | null;
  status: SessionStatus;
  round_count: number;
  command_count: number;
  changed_file_count: number;
  total_tokens: number;
  started_at?: string | null;
  updated_at?: string | null;
  duration_ms?: number | null;
  file_size: number;
  is_delegated: boolean;
  source_model?: string | null;
  isolation_mode?: IsolationMode | null;
  worktree_path?: string | null;
  active_run_id?: string | null;
  archived: boolean;
}

interface RolloutInfo {
  rollout_path?: string | null;
  path_source?: 'sqlite' | 'stale_index' | 'scan' | 'delegation';
  candidate_count?: number;
}

export interface SessionDetail extends RolloutInfo {
  summary: SessionSummary;
  turns: TurnDetail[];
  cursor: number;
  file_mtime_ns: number;
  file_size: number;
  total_commands: number;
  total_changed_files: number;
  all_changed_files: FileChangeRecord[];
}

export interface SessionDelta extends RolloutInfo {
  session_id: string;
  changed: boolean;
  reset: boolean;
  cursor: number;
  file_size: number;
  summary?: SessionSummary | null;
  updated_turns: TurnDetail[];
  total_commands: number;
  total_changed_files: number;
  all_changed_files: FileChangeRecord[];
}

export interface ProjectEntry {
  project_dir: string;
  project_name: string;
  created_at: string;
}

export interface ModelCatalogEntry {
  slug: string;
  display_name?: string;
  efforts?: string[];
  default_effort?: string;
}

export interface ReviewSettings {
  routing_mode: string;
  ui_locale: string;
  default_model: string;
  escalation_model: string;
  escalation_effort?: string | null;
  quota_guardrail_enabled: boolean;
  quota_guardrail_threshold_pct: number;
  reasoning_effort: string;
  quota_warn_5h: number;
  quota_warn_7d: number;
  quota_guard_7d?: number;
  weekly_guardrail: boolean;
  desktop_sync_enabled: boolean;
  sync_codex_desktop_sqlite: boolean;
  available_models?: ModelCatalogEntry[];
}

export interface QuotaWindow {
  remaining_percent?: number | null;
  used_percent?: number | null;
  remaining_pct?: number | null;
  used_pct?: number | null;
  reset_at?: string | null;
  resets_at_local?: string;
  resets_in?: string;
  resets_at?: number | null;
  reset_in_text?: string | null;
  window_minutes?: number | null;
}

export interface CodexQuotaBlock {
  warning?: string;
  sampled_at?: string;
  available?: boolean;
  plan_type?: string | null;
  source?: string | null;
  primary?: QuotaWindow | null;
  secondary?: QuotaWindow | null;
  error?: string | null;
}

export interface QuotaPayload {
  available?: boolean;
  plan?: string | null;
  codex?: CodexQuotaBlock | null;
  primary?: QuotaWindow | null;
  secondary?: QuotaWindow | null;
  five_hour?: QuotaWindow | null;
  seven_day?: QuotaWindow | null;
  fetched_at?: string | null;
  updated_at?: string | null;
  error?: string | null;
  [key: string]: unknown;
}

export interface BootstrapPayload {
  pinned_sessions?: SessionSummary[];
  sessions: SessionSummary[];
  offset: number;
  limit: number;
  has_more: boolean;
  projects: ProjectEntry[];
  archived: boolean;
  archived_count: number;
  running_ids?: string[];
  sessions_dir: string;
  sessions_dir_exists: boolean;
  settings?: ReviewSettings;
  quota?: QuotaPayload | null;
  quota_stale?: boolean;
}

export interface OpenToolResult {
  initial_session_id?: string | null;
  initial_query?: string | null;
  focus_running?: boolean;
  preferred_workspace?: string | null;
  sessions_dir?: string;
  initial_payload?: BootstrapPayload;
}

export interface WorktreeDiffPayload {
  shared?: boolean;
  available: boolean;
  worktree_path?: string;
  branch?: string;
  status_lines?: string[];
  status_short?: string;
  unmerged_commits?: number;
  diff?: string;
  truncated?: boolean;
  error?: string;
}

export interface DoctorCheck {
  id: string;
  status: 'ok' | 'warning' | 'error';
  summary: string;
  detail: string;
}

export interface DoctorReport {
  ok?: boolean;
  checks: DoctorCheck[];
}

export interface InvalidSessionCandidate {
  session_id: string;
  title: string;
  reason?: string;
  updated_at?: string;
  project_name?: string;
}

export interface CleanupPayload {
  action: 'preview' | 'archive' | 'delete';
  count: number;
  sessions: InvalidSessionCandidate[];
  processed: string[];
  skipped: string[];
  errors: string[];
}

export interface HeatmapDay {
  date: string;
  tokens: number;
  sessions: number;
  rounds: number;
  agy_tokens: number;
  agy_sessions: number;
  agy_rounds: number;
  direct_tokens?: number;
  direct_sessions?: number;
}

export interface OverviewPayload {
  project_filter: string;
  today: string;
  projects: Array<{
    project_dir: string;
    project_name: string;
    session_count: number;
    running_count: number;
    agy_count: number;
  }>;
  kpis: {
    total_tokens: number;
    agy_tokens: number;
    direct_tokens: number;
    peak_day_tokens: number;
    peak_day_sessions: number;
    longest_duration_ms: number;
    longest_streak_days: number;
    current_streak_days: number;
    total_sessions: number;
    agy_sessions: number;
    direct_sessions: number;
    agy_share_pct: number;
    active_sessions: number;
    total_projects: number;
    total_commands: number;
  };
  heatmap_days: HeatmapDay[];
  insights: {
    top_model?: { name: string; count: number; share_pct: number } | null;
    model_breakdown: Array<{ name: string; count: number; share_pct: number; tokens: number }>;
    top_effort?: { name: string; count: number; share_pct: number } | null;
    routing_mode: string;
    active_projects: number;
    total_commands: number;
    unique_changed_files: number;
    worktree_count: number;
  };
  recent_sessions: Array<{
    session_id: string;
    title: string;
    project_name: string;
    origin: string;
    status: string;
    total_tokens: number;
    updated_at?: string;
  }>;
  hot_files: Array<{
    path: string;
    short_name: string;
    session_count: number;
  }>;
}

export interface Assignment {
  id: string;
  title: string;
  folder: string;
  cwd: string | null;
  project: string | null;
  section: string | null;
  source: string | null;
  matched: boolean;
  problems: string[];
  choices: Record<string, string>;
}
