import assert from "node:assert/strict";
import { test } from "node:test";

import { lasted, unfinished, workText } from "../lib/docstudioWork.ts";

const now = "2026-12-23T09:10:00Z";
const work = {
  kind: "import", id: 1, state: "working", ahead: null, beat_at: now, served: null, step: "ai",
  done: 1, total: 4, names: ["BRD.docx"], items: 12, since: "2026-12-23T09:08:40Z", requested_at: "2026-12-23T09:00:00Z",
};

test("durations", () => {
  assert.equal(lasted("2026-12-23T09:09:15Z", now), "45 giây");
  assert.equal(lasted("2026-12-23T09:08:40Z", now), "1 phút 20 giây");
  assert.equal(lasted("2026-12-23T07:00:00Z", now), "2 giờ 10 phút");
  assert.equal(lasted("2026-12-23T09:11:00Z", now), "0 giây"); // never negative
});

test("work going on says how far it is", () => {
  const said = workText(work, now);
  assert.equal(said.text, "AI đang phân tích (xong 1/4 phần): BRD.docx");
  assert.equal(said.detail, "đã tách 12 mục · phần đang chạy lâu nhất: 1 phút 20 giây · vẫn đang hoạt động");
  assert.match(workText({ ...work, since: work.requested_at }, now).detail, /tối đa khoảng 20 phút/);
  assert.match(workText({ ...work, state: "unknown" }, now).detail, /chưa kiểm tra được tình trạng/);
});

test("waiting, no worker and stopped are told apart", () => {
  const waiting = { ...work, state: "waiting", step: "queued", ahead: 2, served: true };
  assert.equal(workText(waiting, now).detail, "còn 2 việc phía trước · đã chờ 10 phút");
  assert.equal(workText({ ...waiting, served: false }, now).tone, "stopped");
  assert.equal(workText({ ...work, state: "lost" }, now).text, "Đã dừng giữa chừng");
  assert.ok(unfinished("writing") && !unfinished("failed") && !unfinished("review"));
});
