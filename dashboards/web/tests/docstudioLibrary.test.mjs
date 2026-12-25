import assert from "node:assert/strict";
import { test } from "node:test";

import { covers, guessKind, titleOf, unplaced, wholeKnowledge } from "../lib/docstudioLibrary.ts";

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
  assert.ok(covers(placed, "a/b") && !covers(placed, "ab/c") && !unplaced(placed, ["a"]));
});

test("the title is the name without its extension", () => {
  assert.equal(titleOf("BRD v1.2.docx"), "BRD v1.2");
  assert.equal(titleOf(".md"), ".md");
});
