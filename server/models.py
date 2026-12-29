"""Typed data models for Codex Review session monitoring and delegation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SessionStatus = Literal["running", "completed", "aborted", "idle", "awaiting_confirmation"]
TurnStatus = SessionStatus
IsolationMode = Literal["read-only", "worktree", "workspace-write"]
DelegationStatus = Literal[
    "running", "completed", "failed", "cancelled", "cancelling", "stop_failed",
    "desktop_pending", "awaiting_confirmation",
]
BUSY_STATES = frozenset({"running", "cancelling", "stop_failed", "desktop_pending"})


class CommandRecord(BaseModel):
    id: str
    command: str
    cwd: str | None = None
    status: str = "completed"
    exit_code: int | None = None
    duration_ms: int | None = None
    output_preview: str = ""
    output_truncated: bool = False
    started_at_ms: int | None = None
    completed_at_ms: int | None = None


class FileChangeRecord(BaseModel):
    path: str
    change_type: str = "update"
    move_path: str | None = None


class AssistantBlock(BaseModel):
    id: str
    phase: str = "final"
    text: str
    timestamp: str | None = None


class TokenUsageSummary(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    total_tokens: int = 0


class DesktopReceipt(BaseModel):
    client_id: str
    offset: int
    submission_id: str | None = None
    requested_model: str
    requested_effort: str


class DelegationRoundRecord(BaseModel):
    round_index: int
    run_id: str
    source_model: str = "Gemini"
    title: str | None = None
    prompt: str = ""
    isolation_mode: IsolationMode = "workspace-write"
    workspace_dir: str = ""
    worktree_path: str | None = None
    worktree_branch: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    status: DelegationStatus = "running"
    waiting_for_writer: bool = False
    desktop: DesktopReceipt | None = None
    desktop_model: str | None = None
    desktop_reasoning_effort: str | None = None
    desktop_warning: str | None = None
    pid: int | None = None
    child_pid: int | None = None
    pid_identity: str | None = None
    child_identity: str | None = None
    stderr_log_path: str | None = None
    full_output_path: str | None = None
    started_at: str
    ended_at: str | None = None
    duration_ms: int | None = None
    exit_code: int | None = None
    turn_id: str | None = None
    command_count: int = 0
    workspace_changes: list[str] = Field(default_factory=list)
    preexisting_changes: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    final_message: str = ""
    error_summary: str | None = None
    error_code: str | None = None

    @property
    def result_status(self) -> DelegationStatus:
        # Older preflight refusals were stored as failures. Interpret them
        # consistently in receipts and the panel without rewriting history.
        if self.status == "failed" and self.error_code == "desktop_profile_mismatch" and not self.desktop:
            return "awaiting_confirmation"
        return self.status

    def confirmation_fields(self) -> dict[str, object]:
        if self.result_status != "awaiting_confirmation":
            return {}
        return {
            "status_label": "等待确认",
            "requires_confirmation": True,
            "queued": False,
            "message": self.error_summary,
            "error_code": self.error_code,
            "requested_model": self.model,
            "requested_reasoning_effort": self.reasoning_effort,
            "desktop_model": self.desktop_model,
            "desktop_reasoning_effort": self.desktop_reasoning_effort,
        }


class DelegationSessionRecord(BaseModel):
    record_id: str
    session_id: str | None = None
    title: str | None = None
    workspace_dir: str
    worktree_path: str | None = None
    worktree_branch: str | None = None
    isolation_mode: IsolationMode = "workspace-write"
    rounds: list[DelegationRoundRecord] = Field(default_factory=list)
    updated_at: str
    archived: bool = False
    archived_at: str | None = None


class TurnDetail(BaseModel):
    deferred: bool = False
    preview_only: bool = False
    compacted: bool = False
    round_index: int
    turn_id: str
    status: TurnStatus = "completed"
    model: str | None = None
    effort: str | None = None
    is_delegated: bool = False
    source_model: str | None = None
    delegation_round: int | None = None
    isolation_mode: IsolationMode | None = None
    worktree_path: str | None = None
    prompt: str = ""
    started_at: str | None = None
    completed_at: str | None = None
    duration_ms: int | None = None
    reasoning_summaries: list[str] = Field(default_factory=list)
    assistant_messages: list[AssistantBlock] = Field(default_factory=list)
    commands: list[CommandRecord] = Field(default_factory=list)
    workspace_changes: list[str] = Field(default_factory=list)
    preexisting_changes: list[str] = Field(default_factory=list)
    changed_files: list[FileChangeRecord] = Field(default_factory=list)
    command_count: int = 0
    changed_file_count: int = 0
    error_reason: str | None = None
    desktop_model: str | None = None
    desktop_reasoning_effort: str | None = None
    desktop_warning: str | None = None
    error_code: str | None = None
    full_output_path: str | None = None
    token_usage: TokenUsageSummary | None = None


class SessionSummary(BaseModel):
    execution_dir: str | None = None
    match_round: int | None = None
    mixed: bool = False
    session_id: str
    title: str
    project_dir: str
    project_name: str
    git_branch: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    activity: str | None = None
    task_started_at: str | None = None
    indexed_title: bool = False
    originator: str | None = None
    status: SessionStatus = "completed"
    round_count: int = 0
    command_count: int = 0
    changed_file_count: int = 0
    total_tokens: int = 0
    started_at: str | None = None
    updated_at: str | None = None
    duration_ms: int | None = None
    file_size: int = 0
    is_delegated: bool = False
    source_model: str | None = None
    isolation_mode: IsolationMode | None = None
    worktree_path: str | None = None
    active_run_id: str | None = None
    archived: bool = False


class SessionDetail(BaseModel):
    rollout_path: str | None = None
    path_source: str = "delegation"
    candidate_count: int = 0
    summary: SessionSummary
    turns: list[TurnDetail] = Field(default_factory=list)
    cursor: int = 0
    file_mtime_ns: int = 0
    file_size: int = 0
    total_commands: int = 0
    total_changed_files: int = 0
    all_changed_files: list[FileChangeRecord] = Field(default_factory=list)


class SessionDelta(BaseModel):
    rollout_path: str | None = None
    path_source: str = "delegation"
    candidate_count: int = 0
    session_id: str
    changed: bool
    reset: bool = False
    cursor: int = 0
    file_size: int = 0
    summary: SessionSummary | None = None
    updated_turns: list[TurnDetail] = Field(default_factory=list)
    total_commands: int = 0
    total_changed_files: int = 0
    all_changed_files: list[FileChangeRecord] = Field(default_factory=list)
