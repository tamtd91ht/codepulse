import assert from "node:assert/strict";
import { test } from "node:test";

import { aiAtWork, confidenceLevel, editedSince, needsEvidence, noRoundsLeft, pendingText, seenNow, standingDispute } from "../lib/disputes.ts";

test("the confidence is told as a level", () => {
  assert.deepEqual([0.95, 0.8, 0.7, 0.6, 0.4].map(confidenceLevel), ["cao", "cao", "vừa", "vừa", "thấp"]);
});

test("a pending dispute always says where it stands", () => {
  assert.match(pendingText({}), /Chưa có nhận xét/);
  assert.match(pendingText({ ai_status: "running" }), /đang phân tích/);
  assert.match(pendingText({ ai_status: "done", ai_verdict: "finding_holds" }), /nhận xét của AI/);
  assert.match(pendingText({ ai_status: "done", ai_verdict: "dispute_holds" }), /có lý/);
  assert.match(pendingText({ ai_status: "failed" }), /Chưa có nhận xét/);
});

test("a finding shows its latest dispute that was not withdrawn", () => {
  const list = [
    { id: 4, finding_id: 1, decision: "withdrawn" },
    { id: 3, finding_id: 2, decision: null },
    { id: 2, finding_id: 1, decision: "rejected" },
    { id: 1, finding_id: 1, decision: "lowered" },
  ];
  assert.equal(standingDispute(list, 1)?.id, 2);
  assert.equal(standingDispute(list, 2)?.id, 3);
  assert.equal(standingDispute(list, 9), undefined);
  assert.equal(standingDispute(undefined, 1), undefined);
});

test("a rejected dispute takes evidence, or says it is over", () => {
  const rejected = { decision: "rejected", finding_status: "open" };
  assert.ok(needsEvidence({ ...rejected, can_add_evidence: true, rounds_left: 2 }));
  assert.ok(!noRoundsLeft({ ...rejected, rounds_left: 2 }));
  assert.ok(noRoundsLeft({ ...rejected, rounds_left: 0 }));
  assert.ok(!noRoundsLeft({ decision: "rejected", finding_status: "fixed", rounds_left: 0 }));
  assert.ok(!needsEvidence({ decision: null, can_add_evidence: false }));
});

test("an argument edited while the answer is written is not taken as read", () => {
  const seen = seenNow([{ id: 1 }, { id: 2, reason_edited_at: "t1" }]);
  assert.deepEqual(seen, { 1: null, 2: "t1" });
  const now = [{ id: 1, reason_edited_at: "t2" }, { id: 2, reason_edited_at: "t1" }];
  assert.deepEqual(editedSince(now, seen).map((d) => d.id), [1]);
  assert.deepEqual(editedSince(now, { ...seen, ...seenNow(now) }), []);
});

test("the list is polled only while an analysis runs", () => {
  assert.ok(aiAtWork([{ ai_status: "done" }, { ai_status: "queued" }]));
  assert.ok(!aiAtWork([{ ai_status: "done" }, {}]));
  assert.ok(!aiAtWork(undefined));
});
