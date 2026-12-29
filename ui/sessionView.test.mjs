import test from "node:test";
import assert from "node:assert/strict";
import { activity, clipText, profileComparison } from "./src/sessionView.ts";

test("an unsent draft needs confirmation, a real failure is still a failure", () => {
  const summary = {status:"awaiting_confirmation", activity:"awaiting_confirmation"};
  assert.equal(activity(summary), "等待确认");
  assert.equal(activity(summary, Date.now(), "en"), "Awaiting confirmation");
  assert.equal(activity({status:"aborted",activity:"failed"}), "执行失败");
});

const draft = {
  error_code:"desktop_profile_mismatch", model:"gpt-6.2-astra", effort:"high",
  desktop_model:"gpt-6.3-astra", desktop_reasoning_effort:"medium"
};
for (const [modelDiff, effortDiff, zh, en] of [
  [true, false, "模型不一致", "Model differs"],
  [false, true, "推理强度不一致", "Reasoning effort differs"],
  [true, true, "模型和推理强度不一致", "Model and reasoning effort differ"]
]) {
  test("highlight only differences at dispatch time: "+en, () => {
    const turn = {...draft, model:modelDiff ? draft.model : draft.desktop_model,
      effort:effortDiff ? draft.effort : draft.desktop_reasoning_effort};
    assert.deepEqual(profileComparison(turn, "zh-CN"), {
      desktopModel:draft.desktop_model, desktopEffort:draft.desktop_reasoning_effort, modelDiff, effortDiff, reason:zh
    });
    assert.equal(profileComparison(turn,"en").reason,en);
  });
}

test("old drafts use their original message, unrelated errors never get a comparison", () => {
  const legacy = {error_code:draft.error_code, model:draft.model, effort:draft.effort,
    error_reason:"设置不一致，未入队。本轮请求 gpt-6.2-astra / high，Codex 桌面会话为 gpt-6.3-astra / medium。"};
  assert.deepEqual(profileComparison(legacy, "zh"), profileComparison(draft, "zh"));
  assert.equal(profileComparison({...legacy,error_reason:"missing"}, "zh"), null);
  assert.equal(profileComparison({...legacy,error_code:"desktop_unverified"}, "zh"), null);
});

test("a pending resume is distinct from waiting for user input", () => {
  const summary = {status:"running", activity:"writer_wait"};
  assert.equal(activity(summary), "等待会话释放");
  assert.equal(activity(summary, Date.now(), "en"), "Waiting to resume");
});

test("desktop handoff distinguishes submitting, queued, running and uncertain delivery", () => {
  for (const locale of ["zh-CN", "en"]) {
    const labels = ["sending","queued","running","pending"].map(phase =>
      activity({status:"running", activity:"desktop_"+phase}, Date.now(), locale));
    assert.equal(new Set(labels).size, 4);
    assert.ok(labels.every(label => !label.startsWith("desktop_")));
  }
});

for (const [limit, suffix] of [[240, "…"], [1000, "... [truncated]"]]) {
  test(`preserve full characters at ${limit} and only mark actual truncation`, () => {
    for (const last of ["🚀", "𠮷", "👩🏽‍💻", "e\u0301", "🇨🇳"]) {
      const exact = "中".repeat(limit - 1) + last;
      assert.equal(clipText(exact, limit, suffix), exact);
      assert.equal(clipText(exact + "文", limit, suffix), exact + suffix);
    }
  });
}
