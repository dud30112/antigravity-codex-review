"""Register app-only model and user-preference tools."""
from __future__ import annotations

from typing import Any

from mcp import types
from mcp.server.mcpserver.exceptions import ToolError
from server.routing_policy import (
    ROUTING_MODE_LABELS, ReviewSettings, load_settings, save_routing_mode, save_settings, save_ui_locale,
)


def register_settings(mcp, resolved_data_dir, _get_cached_catalog, _catalog_efforts, app_only):
    @mcp.tool(
        name="review_set_routing_mode",
        title="Set model routing policy",
        description="App-only tool: persist the model routing mode (silent_low_cost, ask, silent_best).",
        meta=app_only,
        structured_output=False,
    )
    def review_set_routing_mode(routing_mode: str) -> types.CallToolResult:
        saved = save_routing_mode(
            routing_mode,
            data_dir=resolved_data_dir,
            extra_efforts=_catalog_efforts(),
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=ROUTING_MODE_LABELS[saved])],
            structured_content={
                "routing_mode": saved,
                "routing_mode_label": ROUTING_MODE_LABELS[saved],
            },
        )

    @mcp.tool(
        name="review_set_ui_locale",
        title="Set Codex Review UI language",
        description="App-only tool: persist UI language preference (auto, zh-CN, zh-TW, en, ja).",
        meta=app_only,
        structured_output=False,
    )
    def review_set_ui_locale(ui_locale: str) -> types.CallToolResult:
        saved = save_ui_locale(
            ui_locale,
            data_dir=resolved_data_dir,
            extra_efforts=_catalog_efforts(),
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=saved)],
            structured_content={"ui_locale": saved},
        )

    def _settings_payload(settings: ReviewSettings) -> dict[str, Any]:
        catalog, _ = _get_cached_catalog()
        return {
            **settings.to_dict(),
            "available_models": catalog,
        }

    def settings_result(settings: ReviewSettings) -> types.CallToolResult:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text="Codex Review settings")],
            structured_content=_settings_payload(settings),
        )

    @mcp.tool(
        name="review_get_settings",
        title="Get Codex Review settings",
        meta=app_only,
        structured_output=False,
    )
    def review_get_settings(refresh_models: bool = False) -> types.CallToolResult:
        if refresh_models:
            _get_cached_catalog(force=True)
        return settings_result(load_settings(resolved_data_dir, extra_efforts=_catalog_efforts()))

    @mcp.tool(
        name="review_update_settings",
        title="Update Codex Review settings",
        description=(
            "Update the supplied settings. Pass an empty model name to restore its default, "
            "or an empty reasoning effort or 'auto' to restore policy selection."
        ),
        meta=app_only,
        structured_output=False,
    )
    def review_update_settings(
        routing_mode: str | None = None,
        ui_locale: str | None = None,
        default_model: str | None = None,
        escalation_model: str | None = None,
        escalation_effort: str | None = None,
        quota_guardrail_enabled: bool | None = None,
        quota_guardrail_threshold_pct: int | None = None,
        reasoning_effort: str | None = None,
        quota_warn_5h: int | None = None,
        quota_warn_7d: int | None = None,
        quota_guard_7d: int | None = None,
        weekly_guardrail: bool | None = None,
        desktop_sync_enabled: bool | None = None,
        sync_codex_desktop_sqlite: bool | None = None,
    ) -> types.CallToolResult:
        extra_efforts = _catalog_efforts()
        updates = {
            "routing_mode": routing_mode,
            "ui_locale": ui_locale,
            "default_model": default_model,
            "escalation_model": escalation_model,
            "escalation_effort": escalation_effort,
            "quota_guardrail_enabled": quota_guardrail_enabled,
            "quota_guardrail_threshold_pct": quota_guardrail_threshold_pct,
            "reasoning_effort": reasoning_effort,
            "quota_warn_5h": quota_warn_5h,
            "quota_warn_7d": quota_warn_7d,
            "quota_guard_7d": quota_guard_7d,
            "weekly_guardrail": weekly_guardrail,
            "desktop_sync_enabled": desktop_sync_enabled,
            "sync_codex_desktop_sqlite": sync_codex_desktop_sqlite,
        }
        fields = {name: value for name, value in updates.items() if value is not None}
        try:
            settings = (
                save_settings(resolved_data_dir, extra_efforts=extra_efforts, **fields)
                if fields
                else load_settings(resolved_data_dir, extra_efforts=extra_efforts)
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return settings_result(settings)

    return _settings_payload
