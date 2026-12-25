import assert from "node:assert/strict";
import test from "node:test";

import { confirmed, impactText, isLarge } from "../lib/docstudio.ts";

const none = { modules: 0, functions: 0, rules: 0, names: [], docs: [], cases: 0, restored: 0, version: 1 };

test("the counts are said by kind", () => {
  assert.equal(impactText({ modules: 1, functions: 2, rules: 18 }), "1 module, 2 chức năng, 18 quy tắc");
  assert.equal(impactText({ modules: 0, functions: 0, rules: 1 }), "1 quy tắc");
});

test("much at once, a place with things inside or an approved document asks for the word", () => {
  assert.equal(isLarge({ ...none, rules: 9 }), false);
  assert.equal(isLarge({ ...none, rules: 10 }), true);
  assert.equal(isLarge({ ...none, modules: 1 }), false);
  assert.equal(isLarge({ ...none, functions: 1, rules: 1 }), true);
  const doc = { id: 1, kind: "brd", title: "BRD", cases: 0 };
  assert.equal(isLarge({ ...none, rules: 1, docs: [{ ...doc, status: "draft" }] }), false);
  assert.equal(isLarge({ ...none, rules: 1, docs: [{ ...doc, status: "approved" }] }), true);
});

test("a confirmed deletion says so, after what the address asks already", () => {
  assert.equal(confirmed("/a"), "/a?confirm=true");
  assert.equal(confirmed("/a?items=true"), "/a?items=true&confirm=true");
});
