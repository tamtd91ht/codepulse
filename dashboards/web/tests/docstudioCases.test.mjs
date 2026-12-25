import assert from "node:assert/strict";
import { test } from "node:test";

import { NO_FILTER, answered, blank, differences, inserted, moved, ordered, questionsOf, shownCases, statsOf, toFix, unfit } from "../lib/docstudioCases.ts";

const made = (id, over = {}) => ({ ...blank(id, ["a/r-1"]), title: `Ca ${id}`, steps: [{ action: "Mở", expected: "Thấy" }], ...over });
const info = (over = {}) => ({ added: false, edited: false, verdict: null, again: false, notes: [], ...over });

test("an open question is found where it is and answered in its place", () => {
  const c = made(1, { test_data: "SĐT <cần bổ sung: đầu số> và <cần bổ sung: mạng>", steps: [{ action: "Gọi", expected: "<Cần bổ sung>" }] });
  const asks = questionsOf(c);
  assert.deepEqual(asks.map((q) => [q.where, q.text]), [["Dữ liệu test", "đầu số"], ["Dữ liệu test", "mạng"], ["Kết quả bước 1", "chưa ghi rõ"]]);
  assert.equal(answered(c, asks[1], "Viettel").test_data, "SĐT <cần bổ sung: đầu số> và Viettel");
  assert.equal(answered(c, asks[2], "Báo $& lỗi").steps[0].expected, "Báo $& lỗi");
});

test("filters narrow together", () => {
  const cases = [made(1, { priority: "high" }), made(2, { priority: "high", steps: [] }), made(3, { title: "Khoá tài khoản" })];
  const by = (f, i = {}) => shownCases(cases, i, { ...NO_FILTER, ...f }).map((c) => c.id);
  assert.deepEqual(by({ priority: "high", flag: "incomplete" }), [2]);
  assert.deepEqual(by({ text: "khoa tai" }), [3]);
  assert.deepEqual(by({ flag: "fix" }, { 1: info({ verdict: "fix" }), 2: info({ verdict: "fix", again: true }) }), [1]);
});

test("a remark is work until it is settled, a verdict until the case changes", () => {
  const note = { id: 1, step: null, text: "x", by: null, at: "", done: false };
  assert.equal(toFix(info({ verdict: "fix", again: true, notes: [note] })), true);
  assert.equal(toFix(info({ verdict: "pass", notes: [{ ...note, done: true }] })), false);
  assert.equal(toFix(undefined), false);
});

test("the set is counted against the rules of its scope", () => {
  const s = statsOf([made(1), made(2, { refs: ["shared/r-9"], steps: [{ action: "a", expected: " " }] })], ["a/r-1", "a/r-2"]);
  assert.deepEqual([s.covered, s.left, s.incomplete, s.category.functional], [1, ["a/r-2"], 1, 2]);
});

test("cases are placed and moved without losing one", () => {
  const list = [made(1), made(2), made(3)];
  const ids = (l) => l.map((c) => c.id);
  assert.deepEqual(ids(moved(list, 0, 2)), [2, 3, 1]);
  assert.deepEqual(ids(moved(list, 2, 0)), [3, 1, 2]);
  assert.equal(moved(list, 0, 3), list);
  assert.deepEqual(ids(inserted(list, made(4), 1)), [1, 4, 2, 3]);
  assert.deepEqual(ids(inserted(list, made(4))), [1, 2, 3, 4]);
  assert.deepEqual(ids(ordered([made(1, { priority: "low" }), made(2, { priority: "critical" })], "priority")), [2, 1]);
});

test("a case without a title or a rule waits", () => {
  assert.deepEqual([unfit(blank(1, ["a"])), unfit(made(1, { refs: [] })), unfit(made(1))], ["chưa có tiêu đề", "chưa gắn quy tắc", null]);
});

test("a proposal is shown by what it changes", () => {
  const old = { ...blank(1, ["a"]), title: "Cũ", steps: [{ action: "Mở", expected: "Thấy" }] };
  const made = { ...old, title: "Mới", steps: [], refs: ["a", "b"] };
  const said = differences(old, made, (k) => k.toUpperCase());
  assert.deepEqual(
    said.map((l) => [l.where, l.was, l.now]),
    [
      ["Tiêu đề", "Cũ", "Mới"],
      ["Quy tắc", "A", "A, B"],
      ["Bước 1", "Mở", ""],
      ["Kết quả bước 1", "Thấy", ""],
    ],
  );
  assert.ok(differences(null, made, String).every((l) => l.was === "" && l.now !== ""));
});
