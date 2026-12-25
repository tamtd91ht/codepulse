import assert from "node:assert/strict";
import { test } from "node:test";

import { confidenceLevel, pendingText } from "../lib/disputes.ts";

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
