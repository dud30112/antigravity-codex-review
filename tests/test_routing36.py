"""Regression scenarios for routing and dispatch in Review 0.3.6."""
import pytest

from server import codex_desktop as desktop, delegate_cli as cli


@pytest.mark.parametrize("recover", [False, True])
def test_switch_plan_reconnect_once(tmp_path, monkeypatch, recover):
    sessions = []

    class RPC:
        def __init__(self, *args, **kwargs):
            sessions.append(self)

        def __enter__(self):
            return self

        def call(self, method, params):
            if method == "account/read":
                return {"userId": "A", "account": {"planType": "plus"}}
            if recover and len(sessions) == 2:
                return {"rateLimits": {"planType": "plus", "secondary": {"usedPercent": 35, "windowDurationMins": 10080}}}
            return {"rateLimits": {"planType": "pro", "primary": {"usedPercent": 99}}}

        def close(self):
            pass

    monkeypatch.setattr(desktop, "_AppServerSession", RPC)
    monkeypatch.setattr(desktop, "locate_codex_binary", lambda _: tmp_path)
    reader = desktop.QuotaConnection()
    try:
        result = desktop.query_codex_quota(connection=reader, data_dir=tmp_path)
        assert len(sessions) == 2
        assert result["codex"]["available"] is recover
        assert cli._remaining_5h(result) is None
        assert cli._remaining_5h(result, 10080) == (65 if recover else None)
        assert bool(list((tmp_path / "quota").glob("*.json"))) is recover
    finally:
        reader.close()


def test_empty_and_bucket_only(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "locate_codex_binary", lambda _: tmp_path)
    raw = {"rateLimits": {"planType": "pro"}, "rateLimitsByLimitId": {"other": {"primary": {"usedPercent": 99}}}}
    monkeypatch.setattr(desktop, "_call_app_server_rpc", lambda *args, **kwargs: raw)
    assert not desktop.query_codex_quota(codex_home=tmp_path)["codex"]["available"]
    raw["rateLimitsByLimitId"]["codex"] = {"primary": {"windowDurationMins": 300, "usedPercent": 5}}
    assert cli._remaining_5h(desktop.query_codex_quota(codex_home=tmp_path)) == 95
    assert cli._remaining_5h({"codex": {"available": False, "primary": {"remaining_percent": 1}}}) is None


@pytest.mark.parametrize("inherited,expected", [(True, "high"), (False, "low")])
def test_inherited_model_guard_respects_manual_depth(inherited, expected):
    settings = cli.ReviewSettings()
    quota = {"codex": {"primary": {"window_minutes": 300, "remaining_percent": 5}}}
    route = cli._resolve_settings_route(settings, "ask", "standard", "workspace-write", 5, "low")
    choice = cli.final_selection(
        settings, route, settings.escalation_model, "low", "workspace-write", [], [],
        previous=True, quota=quota, inherited_effort=inherited,
    )
    assert choice.guardrail_triggered and "5-hour" in choice.guardrail_note
    assert choice.effort == expected and choice.model == settings.default_model
    manual = cli.final_selection(settings, route, settings.escalation_model, "low", "workspace-write", [], [], quota=quota)
    assert manual.model == settings.escalation_model and manual.effort == "low"
    assert not manual.guardrail_triggered and manual.guardrail_note is None


def test_guarded_inherited_model_reconciles_depth_if_unsupported():
    settings = cli.ReviewSettings(weekly_guardrail=True)
    route = cli._resolve_settings_route(settings, "ask", "standard", "read-only", None, "low", weekly=1)
    choice = cli.final_selection(
        settings, route, settings.escalation_model, "low", "read-only",
        [{"slug": settings.default_model, "efforts": ["medium"]}], [],
        previous=True, quota={"codex": {"secondary": {"remaining_percent": 1}}},
    )
    assert choice.guardrail_triggered and "7-day" in choice.guardrail_note
    assert choice.effort == "medium" and "adjusted" in choice.warning


def test_change_attribution_separates_prior_unattributed_and_confirmed(tmp_path):
    from server.workspace_changes import GitSnapshot, classify
    cwd = tmp_path / "project"
    same = (" M", 100, 123)
    before = GitSnapshot(tmp_path, {"project/old": same, "project/edited": same, "project/proven": same})
    after = GitSnapshot(tmp_path, {
        "project/old": same, "project/edited": (" M", 100, 124), "project/new": same,
        "project/proven": same, "project/absolute": same,
    })
    events = {"proven", str(cwd / "absolute")}
    assert classify(cwd, events, before, after) == (["edited", "new"], ["old"])
    assert classify(cwd, events, None, after) == ([], [])


def test_only_successful_file_events_are_attributed():
    state = {"changed_files": set(), "session_id": "test", "turn_id": "1"}
    for status in ["completed", "failed", "declined", "cancelled"]:
        cli._parse_json_event(
            {"type": "item.completed", "item": {"type": "file_change", "status": status, "changes": [{"path": status}]}},
            state=state, store=None, run_id="test",
        )
    assert state["changed_files"] == {"completed"}
