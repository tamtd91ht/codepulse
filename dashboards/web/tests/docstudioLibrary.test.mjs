import assert from "node:assert/strict";
import { test } from "node:test";

import { covers, guessKind, proposed, titleOf, unplaced, wholeKnowledge } from "../lib/docstudioLibrary.ts";

test("the kind is guessed from the name", () => {
  assert.equal(guessKind("BRD đăng nhập v2.docx"), "brd");
  assert.equal(guessKind("SRS_Thanh toan.docx"), "srs");
  assert.equal(guessKind("Đặc tả API.docx"), "srs");
  assert.equal(guessKind("Testcase đơn hàng.xlsx"), "testcases");
  assert.equal(guessKind("Biên bản nghiệm thu T12.pdf"), "acceptance");
  assert.equal(guessKind("Quy định chung.docx"), "brd");
});

test("an uploaded document without a place covers nothing", () => {
  const generated = { imported: false, scope: [] };
  const loose = { imported: true, scope: [] };
  assert.ok(wholeKnowledge(generated) && covers(generated, "a/b"));
  assert.ok(!wholeKnowledge(loose) && !covers(loose, "a/b") && unplaced(loose, []));
  const placed = { imported: true, scope: ["a"] };
  assert.ok(covers(placed, "a") && !covers(placed, "ab/c") && !unplaced(placed, ["a"]));
});

test("an uploaded document at a module does not stand for the functions under it", () => {
  assert.ok(!covers({ imported: true, scope: ["a"] }, "a/b"));
  assert.ok(covers({ imported: true, scope: ["a/b"] }, "a/b"));
  assert.ok(covers({ imported: false, scope: ["a"] }, "a/b")); // one generated from the module does
});

test("adding many sources starts from the kind each name suggests", () => {
  const rows = proposed([{ id: 1, name: "BRD-QuanLyTaiKhoan.docx" }, { id: 2, name: "SRS thanh toán.pdf" }, { id: 3, name: "BRD_Admin.docx" }, { id: 4, name: "Ghi chú họp.docx" }]);
  assert.deepEqual(rows.map((r) => [r.id, r.kind]), [[1, "brd"], [2, "srs"], [3, "brd"], [4, ""]]); // a name that says nothing is left out
});

test("the title is the name without its extension", () => {
  assert.equal(titleOf("BRD v1.2.docx"), "BRD v1.2");
  assert.equal(titleOf(".md"), ".md");
});
