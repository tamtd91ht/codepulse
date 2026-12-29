import assert from "node:assert/strict";
import { test } from "node:test";

import { actionText, applyMappingFile, assign, locked, parseMappingFile, reportCsv, shapeOf, tally, toMappingFile, unmatched } from "../lib/testimport.ts";

const row = (n, action, more = {}) => ({ row: n, title: `Ca ${n}`, section: "A", action, errors: [], key: null, steps: 1, type: null, priority: null, ...more });

test("a column takes one field and a field one column", () => {
  const mapping = { title: 0, steps: 1 };
  assert.deepEqual(assign(mapping, 2, "expected"), { title: 0, steps: 1, expected: 2 });
  assert.deepEqual(assign(mapping, 1, "title"), { title: 1 });
  assert.deepEqual(assign(mapping, 0, ""), { steps: 1 });
  assert.equal(shapeOf({ title: 0, step_content: 3 }), "steps");
  assert.equal(shapeOf({ title: 0, steps: 3 }), "text");
});

test("a column neither matched nor knowingly left out shows as not matched", () => {
  const header = ["ID", "Title", "Created By", "Cột lạ", ""];
  assert.deepEqual(unmatched(header, { case_id: 0, title: 1 }, [2]), [3]);
});

test("a saved mapping comes back by the names of the columns, not their places", () => {
  const header = ["Mã", "Tên ca", "Bước", "Mong đợi"];
  const saved = toMappingFile(header, { code: 0, title: 1, steps: 2, expected: 3 }, { shape: "text", duplicates: "skip", target: "", words: { priority: { gấp: "high" } } });
  const read = parseMappingFile(JSON.stringify(saved));
  assert.deepEqual(read, saved);
  // The same columns elsewhere, one missing: it keeps what was found for this file.
  const moved = ["Mong đợi", "TÊN CA", "Mã", "Các bước thực hiện"];
  const found = { title: 1, steps: 3 };
  assert.deepEqual(applyMappingFile(read, moved, found, ["code", "title", "steps", "expected"]), { title: 1, steps: 3, expected: 0, code: 2 });
  assert.equal(parseMappingFile("{}"), null);
  assert.equal(parseMappingFile("không phải json"), null);
});

test("Import stays locked while a ticked case is in error, and opens once it is unticked", () => {
  const rows = [row(2, "new"), row(3, "error", { errors: ["thiếu tiêu đề"] }), row(4, "update", { key: "C7" })];
  assert.match(locked(rows, new Set()), /1 ca lỗi/);
  assert.equal(locked(rows, new Set([3])), null);
  assert.match(locked(rows, new Set([2, 3, 4])), /Chưa có ca hợp lệ/);
  assert.match(locked([row(2, "skip", { key: "C1" })], new Set()), /Chưa có ca hợp lệ/);
  assert.deepEqual(tally(rows, new Set([3])), { new: 1, update: 1, same: 0, skip: 0, error: 0 });
});

test("a row says what becomes of it, and the report never holds a formula", () => {
  assert.equal(actionText(row(2, "new")), "Mới");
  assert.equal(actionText(row(2, "new", { key: "C9" })), "Mới (dù trùng C9)");
  assert.equal(actionText(row(2, "update", { key: "C9" })), "Trùng C9 – cập nhật");
  assert.equal(actionText(row(2, "error", { errors: ["thiếu các bước", "thiếu kết quả mong đợi"] })), "thiếu các bước; thiếu kết quả mong đợi");
  const csv = reportCsv([row(2, "new", { title: '=1+1, "x"' }), row(3, "error", { errors: ["thiếu tiêu đề"] })], new Set([3]));
  assert.ok(csv.startsWith("\ufeff"));
  assert.match(csv, /"'=1\+1, ""x"""/);
  assert.match(csv, /Không import \(bỏ chọn\)/);
});
