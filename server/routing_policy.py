"""Three-mode model routing policy persisted in `${PLUGIN_DATA}/settings.json`."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, cast

from server.delegation_store import _atomic_write_json, resolve_data_dir

RoutingMode = Literal["silent_low_cost", "ask", "silent_best"]
TaskTier = Literal["light", "standard", "complex"]
UiLocale = Literal["auto", "zh-CN", "zh-TW", "en", "ja"]
ReasoningEffortSetting = str

VALID_ROUTING_MODES: tuple[RoutingMode, ...] = ("silent_low_cost", "ask", "silent_best")
VALID_TASK_TIERS: tuple[TaskTier, ...] = ("light", "standard", "complex")
VALID_UI_LOCALES = ("auto", "zh", "en", "ja")
VALID_EFFORTS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
VALID_REASONING_EFFORT_SETTINGS: tuple[str, ...] = (
    "auto", *VALID_EFFORTS,
)
_CANONICAL_UI_LOCALES: tuple[UiLocale, ...] = ("auto", "zh-CN", "zh-TW", "en", "ja")
DEFAULT_ROUTING_MODE: RoutingMode = "ask"
DEFAULT_UI_LOCALE: UiLocale = "auto"
DEFAULT_REASONING_EFFORT: ReasoningEffortSetting = "auto"

MODEL_INHERIT = "inherit"
MODEL_SOL = "gpt-6.2-sol"
MODEL_ASTRA = "gpt-6.3-astra"
DEFAULT_QUOTA_GUARDRAIL_THRESHOLD_PCT = 15

ROUTING_MODE_LABELS: dict[RoutingMode, str] = {
    "silent_low_cost": "Eco",
    "ask": "Balanced",
    "silent_best": "Max",
}


@dataclass(frozen=True)
class ReviewSettings:
    routing_mode: RoutingMode = DEFAULT_ROUTING_MODE
    ui_locale: UiLocale = DEFAULT_UI_LOCALE
    default_model: str = MODEL_SOL
    escalation_model: str = MODEL_ASTRA
    quota_guardrail_enabled: bool = True
    quota_guardrail_threshold_pct: int = DEFAULT_QUOTA_GUARDRAIL_THRESHOLD_PCT
    reasoning_effort: ReasoningEffortSetting = DEFAULT_REASONING_EFFORT
    quota_warn_5h: int = 20
    quota_warn_7d: int = 20
    quota_guard_7d: int = 15
    weekly_guardrail: bool = False
    desktop_sync_enabled: bool = True
    sync_codex_desktop_sqlite: bool = True

    escalation_effort: ReasoningEffortSetting | None = None

    def effort_for_model(self, model: str | None) -> str:
        if model == self.escalation_model and model != self.default_model:
            return self.escalation_effort or self.reasoning_effort
        return self.reasoning_effort

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class RouteDecision:
    routing_mode: RoutingMode
    task_tier: TaskTier
    model: str
    reasoning_effort: str
    requires_confirmation: bool
    recommended_model: str | None = None
    recommended_effort: str | None = None
    fallback_model: str | None = None
    fallback_effort: str | None = None
    reason: str = ""
    guardrail_triggered: bool = False
    guardrail_note: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {"routing_mode_label": ROUTING_MODE_LABELS[self.routing_mode], **asdict(self)}


def _normalize_ui_locale(value: object) -> UiLocale | None:
    if not isinstance(value, str):
        return None
    if value in _CANONICAL_UI_LOCALES:
        return cast(UiLocale, value)
    low = value.strip().lower().replace("_", "-")
    if low == "auto":
        return "auto"
    if low == "en" or low.startswith("en-"):
        return "en"
    if low == "ja" or low.startswith("ja-"):
        return "ja"
    if low in ("zh", "zh-cn", "zh-hans", "zh-sg"):
        return "zh-CN"
    if low in ("zh-tw", "zh-hk", "zh-mo", "zh-hant"):
        return "zh-TW"
    return None


def _normalize_model(value: object, fallback: str) -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip()
    if not cleaned:
        return fallback
    if cleaned.lower() == MODEL_INHERIT:
        return MODEL_INHERIT
    return cleaned


def _allowed_effort_settings(extra_efforts: Iterable[str] | None = None) -> set[str]:
    allowed = set(VALID_REASONING_EFFORT_SETTINGS)
    if extra_efforts:
        for item in extra_efforts:
            if isinstance(item, str):
                cleaned = item.strip().lower()
                if cleaned:
                    allowed.add(cleaned)
    return allowed


def _normalize_reasoning_effort(
    value: object,
    *,
    extra_efforts: Iterable[str] | None = None,
) -> ReasoningEffortSetting | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower() or DEFAULT_REASONING_EFFORT
    if normalized in _allowed_effort_settings(extra_efforts):
        return normalized
    return None


def _normalize_quota_threshold(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return max(5, min(value, 90))
    return DEFAULT_QUOTA_GUARDRAIL_THRESHOLD_PCT


def _settings_path(data_dir: Path | str | None) -> Path:
    return resolve_data_dir(data_dir) / "settings.json"


def _read_settings(path: Path) -> dict[str, object]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _parse_settings(
    raw: dict[str, object],
    *,
    extra_efforts: Iterable[str] | None = None,
) -> ReviewSettings:
    mode = raw.get("routing_mode")
    enabled = raw.get("quota_guardrail_enabled")
    sync_sqlite = raw.get("sync_codex_desktop_sqlite")
    return ReviewSettings(
        routing_mode=cast(RoutingMode, mode) if mode in VALID_ROUTING_MODES else DEFAULT_ROUTING_MODE,
        ui_locale=_normalize_ui_locale(raw.get("ui_locale")) or DEFAULT_UI_LOCALE,
        default_model=_normalize_model(raw.get("default_model"), MODEL_SOL),
        escalation_model=_normalize_model(raw.get("escalation_model"), MODEL_ASTRA),
        quota_guardrail_enabled=enabled if isinstance(enabled, bool) else True,
        quota_guardrail_threshold_pct=_normalize_quota_threshold(raw.get("quota_guardrail_threshold_pct")),
        reasoning_effort=_normalize_reasoning_effort(
            raw.get("reasoning_effort"),
            extra_efforts=extra_efforts,
        ) or DEFAULT_REASONING_EFFORT,
        escalation_effort=_normalize_reasoning_effort(raw.get("escalation_effort"), extra_efforts=extra_efforts),
        quota_warn_5h=_normalize_quota_threshold(raw.get("quota_warn_5h", 20)),
        quota_warn_7d=_normalize_quota_threshold(raw.get("quota_warn_7d", 20)),
        quota_guard_7d=_normalize_quota_threshold(raw.get("quota_guard_7d", raw.get("quota_warn_7d", 15))),
        weekly_guardrail=raw.get("weekly_guardrail") is True,
        desktop_sync_enabled=raw.get("desktop_sync_enabled") is not False,
        sync_codex_desktop_sqlite=sync_sqlite if isinstance(sync_sqlite, bool) else True,
    )


def load_settings(
    data_dir: Path | str | None = None,
    *,
    extra_efforts: Iterable[str] | None = None,
) -> ReviewSettings:
    return _parse_settings(_read_settings(_settings_path(data_dir)), extra_efforts=extra_efforts)


class _Unset:
    pass


_UNSET = _Unset()


def save_settings(
    data_dir: Path | str | None = None,
    *,
    routing_mode: str | None = None,
    ui_locale: str | None = None,
    default_model: str | None | _Unset = _UNSET,
    escalation_model: str | None | _Unset = _UNSET,
    quota_guardrail_enabled: bool | None = None,
    quota_guardrail_threshold_pct: int | None = None,
    escalation_effort: str | None | _Unset = _UNSET,
    reasoning_effort: str | None | _Unset = _UNSET,
    quota_warn_5h: int | None = None,
    quota_warn_7d: int | None = None,
    quota_guard_7d: int | None = None,
    weekly_guardrail: bool | None = None,
    desktop_sync_enabled: bool | None = None,
    sync_codex_desktop_sqlite: bool | None = None,
    extra_efforts: Iterable[str] | None = None,
) -> ReviewSettings:
    """Persist supplied fields atomically. Blank or None resets model and effort settings."""
    path = _settings_path(data_dir)
    raw = _read_settings(path)
    if routing_mode is not None:
        if routing_mode not in VALID_ROUTING_MODES:
            raise ValueError(f"Invalid routing_mode {routing_mode!r}. Choose from {', '.join(VALID_ROUTING_MODES)}.")
        raw["routing_mode"] = routing_mode
    if ui_locale is not None:
        normalized = _normalize_ui_locale(ui_locale)
        if normalized is None:
            raise ValueError(f"Invalid ui_locale {ui_locale!r}. Choose from {', '.join(_CANONICAL_UI_LOCALES)}.")
        raw["ui_locale"] = normalized
    if default_model is not _UNSET:
        raw["default_model"] = default_model
    if escalation_model is not _UNSET:
        raw["escalation_model"] = escalation_model
    if escalation_effort is not _UNSET:
        value = _normalize_reasoning_effort(escalation_effort, extra_efforts=extra_efforts)
        if value is None and escalation_effort is not None:
            raise ValueError(f"Invalid escalation_effort {escalation_effort!r}")
        raw["escalation_effort"] = value
    if reasoning_effort is not _UNSET:
        effort = (
            DEFAULT_REASONING_EFFORT
            if reasoning_effort is None
            else _normalize_reasoning_effort(reasoning_effort, extra_efforts=extra_efforts)
        )
        if effort is None:
            allowed_list = sorted(_allowed_effort_settings(extra_efforts))
            raise ValueError(
                f"Invalid reasoning_effort {reasoning_effort!r}. "
                f"Choose from {', '.join(allowed_list)}."
            )
        raw["reasoning_effort"] = effort
    if quota_guardrail_enabled is not None:
        if not isinstance(quota_guardrail_enabled, bool):
            raise ValueError("quota_guardrail_enabled must be a boolean.")
        raw["quota_guardrail_enabled"] = quota_guardrail_enabled
    if quota_guardrail_threshold_pct is not None:
        if not isinstance(quota_guardrail_threshold_pct, int) or isinstance(quota_guardrail_threshold_pct, bool):
            raise ValueError("quota_guardrail_threshold_pct must be an integer.")
        raw["quota_guardrail_threshold_pct"] = quota_guardrail_threshold_pct
    raw.setdefault("quota_guard_7d", raw.get("quota_warn_7d", 15))
    for field, value in (("quota_warn_5h", quota_warn_5h), ("quota_warn_7d", quota_warn_7d),
                         ("quota_guard_7d", quota_guard_7d)):
        if value is not None:
            if type(value) is not int or not 5 <= value <= 90:
                raise ValueError(f"{field} must be between 5 and 90.")
            raw[field] = value
    if weekly_guardrail is not None:
        if not isinstance(weekly_guardrail, bool):
            raise ValueError("weekly_guardrail must be a boolean.")
        raw["weekly_guardrail"] = weekly_guardrail
    if desktop_sync_enabled is not None:
        if not isinstance(desktop_sync_enabled, bool):
            raise ValueError("desktop_sync_enabled must be a boolean.")
        raw["desktop_sync_enabled"] = desktop_sync_enabled
    if sync_codex_desktop_sqlite is not None:
        if not isinstance(sync_codex_desktop_sqlite, bool):
            raise ValueError("sync_codex_desktop_sqlite must be a boolean.")
        raw["sync_codex_desktop_sqlite"] = sync_codex_desktop_sqlite
    settings = _parse_settings(raw, extra_efforts=extra_efforts)
    raw.update(settings.to_dict())
    _atomic_write_json(path, raw)
    return settings


def load_routing_mode(data_dir: Path | str | None = None) -> RoutingMode:
    return load_settings(data_dir).routing_mode


def save_routing_mode(
    mode: str,
    data_dir: Path | str | None = None,
    *,
    extra_efforts: Iterable[str] | None = None,
) -> RoutingMode:
    return save_settings(data_dir, routing_mode=mode, extra_efforts=extra_efforts).routing_mode


def load_ui_locale(data_dir: Path | str | None = None) -> UiLocale:
    return load_settings(data_dir).ui_locale


def save_ui_locale(
    locale: str,
    data_dir: Path | str | None = None,
    *,
    extra_efforts: Iterable[str] | None = None,
) -> UiLocale:
    return save_settings(data_dir, ui_locale=locale, extra_efforts=extra_efforts).ui_locale


def resolve_route(
    *,
    routing_mode: RoutingMode,
    task_tier: TaskTier = "standard",
    isolation_mode: str = "workspace-write",
    default_model: str | None = None,
    escalation_model: str | None = None,
    weekly_remaining: float | None = None,
    weekly_threshold: int = 15,
    quota_remaining_5h: float | None = None,
    quota_guardrail_enabled: bool = True,
    quota_guardrail_threshold_pct: int = DEFAULT_QUOTA_GUARDRAIL_THRESHOLD_PCT,
    escalation_effort: str | None = None,
    reasoning_effort_override: str | None = None,
    extra_efforts: Iterable[str] | None = None,
) -> RouteDecision:
    """Resolve the model, reasoning effort, and confirmation for a task tier."""
    explicit_effort = None
    if reasoning_effort_override is not None:
        normalized = _normalize_reasoning_effort(reasoning_effort_override, extra_efforts=extra_efforts)
        if normalized is None:
            allowed_list = sorted(_allowed_effort_settings(extra_efforts))
            raise ValueError(
                f"Invalid reasoning_effort {reasoning_effort_override!r}. "
                f"Choose from {', '.join(allowed_list)}."
            )
        if normalized != DEFAULT_REASONING_EFFORT:
            explicit_effort = normalized
    upgrade = explicit_effort
    if escalation_effort is not None:
        upgrade = _normalize_reasoning_effort(escalation_effort, extra_efforts=extra_efforts)
        if upgrade is None:
            raise ValueError(f"Invalid escalation_effort {escalation_effort!r}")
        if upgrade == DEFAULT_REASONING_EFFORT:
            upgrade = None
    eff_default = _normalize_model(default_model, MODEL_SOL)
    eff_escalation = _normalize_model(escalation_model, MODEL_ASTRA)
    is_read_only = isolation_mode == "read-only"
    threshold = _normalize_quota_threshold(quota_guardrail_threshold_pct)
    low_quota = (
        f"Only {quota_remaining_5h:g}% of the 5-hour quota remains (threshold {threshold}%)."
        if quota_guardrail_enabled and quota_remaining_5h is not None and quota_remaining_5h <= threshold
        else None
    )

    if not low_quota and weekly_remaining is not None and weekly_remaining <= weekly_threshold:
        low_quota = f"Only {weekly_remaining:g}% of the 7-day quota remains (threshold {weekly_threshold}%)."

    if routing_mode == "silent_low_cost":
        if task_tier == "light":
            effort = "low" if is_read_only else "medium"
        elif task_tier == "standard":
            effort = "medium"
        else:
            effort = "high"
        return RouteDecision(
            routing_mode, task_tier, eff_default, explicit_effort or effort, False,
            reason=(
                "Eco uses the default model with the selected effort."
                if explicit_effort else "Eco uses the default model and sets effort by task tier."
            ),
        )

    if task_tier == "light":
        effort = explicit_effort or "medium"
        return RouteDecision(
            routing_mode, task_tier, eff_default, effort, False,
            reason=f"Light tasks use the default model at {effort} effort.",
        )

    if routing_mode == "silent_best":
        effort = explicit_effort or ("high" if task_tier == "standard" else "xhigh")
        if low_quota and eff_escalation != eff_default:
            note = (
                f"{low_quota} Falling back to local Codex config (inherit)."
                if eff_default == MODEL_INHERIT
                else f"{low_quota} Using {eff_default} to conserve quota."
            )
            return RouteDecision(
                routing_mode, task_tier, eff_default, effort, False,
                recommended_model=eff_escalation,
                reason="Max uses the default model when quota is low.",
                guardrail_triggered=True,
                guardrail_note=note,
            )
        return RouteDecision(
            routing_mode, task_tier, eff_escalation,
            upgrade or ("high" if task_tier == "standard" else "xhigh"), False,
            reason="Max uses the escalation model for standard and complex tasks.",
        )

    if task_tier == "standard":
        return RouteDecision(
            routing_mode, task_tier, eff_default, explicit_effort or ("medium" if is_read_only else "high"), False,
            reason="Balanced uses the default model for standard tasks.",
        )

    if eff_default == eff_escalation:
        return RouteDecision(
            routing_mode, task_tier, eff_default, explicit_effort or "xhigh", False,
            reason="Balanced skips confirmation when default and escalation models are identical.",
            guardrail_triggered=low_quota is not None,
            guardrail_note=low_quota,
        )

    return RouteDecision(
        routing_mode, task_tier, eff_default, explicit_effort or "xhigh", True,
        recommended_model=eff_escalation,
        recommended_effort=upgrade or ("high" if is_read_only else "xhigh"),
        fallback_model=eff_default,
        fallback_effort=explicit_effort or "xhigh",
        reason="Balanced asks before using the escalation model for complex tasks.",
        guardrail_triggered=low_quota is not None,
        guardrail_note=f"{low_quota} Consider staying on {eff_default}." if low_quota else None,
    )
