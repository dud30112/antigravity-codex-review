import assert from "node:assert/strict";
import test from "node:test";
import { QuotaPoller, quotaPeriod } from "./src/quotaPoller.ts";

test("open, idle, running, completion, focus and visibility", async (t) => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"] });
  let reads = 0;
  const poller = new QuotaPoller(async () => { reads++; });
  const tick = async (ms) => { t.mock.timers.tick(ms); await Promise.resolve(); };
  poller.setVisible(true);
  await tick(0);
  assert.equal(reads, 1);
  await tick(59_999);
  assert.equal(reads, 1);
  await tick(1);
  assert.equal(reads, 2);
  poller.activity(true, false);
  await tick(14_999);
  assert.equal(reads, 2);
  await tick(1);
  assert.equal(reads, 3);
  poller.activity(true, true); // one job finished, another still running
  await tick(0);
  assert.equal(reads, 4);
  poller.activity(false, true);
  await tick(0);
  assert.equal(reads, 5);
  await tick(4999);
  assert.equal(reads, 5);
  await tick(1);
  assert.equal(reads, 6);
  await tick(10000);
  poller.wake();
  await tick(0);
  assert.equal(reads, 7);
  poller.setVisible(false);
  await tick(90_000);
  assert.equal(reads, 7);
  poller.setVisible(true);
  poller.wake();
  assert.equal(reads, 8);
  poller.setVisible(false);
});

test("coalesce overlapping refreshes but recheck a finish during a read", async () => {
  let reads = 0;
  let release;
  const poller = new QuotaPoller(() => new Promise((resolve) => { reads++; release = resolve; }));
  poller.setVisible(true);
  void poller.refresh();
  poller.activity(false, true);
  poller.activity(false, true);
  assert.equal(reads, 1);
  release();
  await Promise.resolve();
  assert.equal(reads, 2);
  poller.setVisible(false);
  release();
});

test("label windows by duration even if the only result is weekly", () => {
  assert.equal(quotaPeriod(10080, true), "7d");
  assert.equal(quotaPeriod(300, false), "5h");
  assert.equal(quotaPeriod(90, true), "90m");
  assert.equal(quotaPeriod(null, false), "7d");
});

import { activity, orderSessions } from "./src/sessionView.ts";

test("running, waiting and quiet jobs retain their underlying status", () => {
  const row = {status: "running", updated_at: new Date(0).toISOString()};
  assert.equal(activity(row, 601000), "长时间无输出");
  assert.equal(activity({...row, activity: "waiting"}, 601000), "等待输入");
  assert.equal(activity({...row, activity: "command"}, 1000), "等待命令返回");
  assert.equal(row.status, "running");
});

test("pinned sessions come first and sorting leaves input intact", () => {
  const rows = [{session_id: "a", status: "completed"}, {session_id: "b", status: "running"}];
  assert.equal(orderSessions(rows, new Set(), "status")[0].session_id, "b");
  assert.equal(orderSessions(rows, new Set(["a"]), "status")[0].session_id, "a");
  assert.equal(rows[0].session_id, "a");
});

test("failed reads back off and manual refresh bypasses cache", async t => {
  t.mock.timers.enable({apis: ["Date","setTimeout"]});
  const calls = [];
  const poller = new QuotaPoller(async force => { calls.push(force); return force; });
  poller.setVisible(true);
  await Promise.resolve();
  for (const delay of [5000,15000,30000,60000,60000]) {
    const count = calls.length;
    t.mock.timers.tick(delay - 1);
    assert.equal(calls.length, count);
    t.mock.timers.tick(1);
    await Promise.resolve();
    assert.equal(calls.length, count+1);
  }
  assert(calls.every(x=>!x));
  await poller.refresh(true);
  assert.equal(calls.at(-1),true);
  const count = calls.length;
  t.mock.timers.tick(15000);
  assert.equal(calls.length, count);
  poller.setVisible(false);
});
