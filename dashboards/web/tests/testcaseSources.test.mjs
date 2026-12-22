import assert from "node:assert/strict";
import { test } from "node:test";

import { coveredByParent, fold, picksCount, scopeChars, toggleScope } from "../lib/testcaseSources.ts";

test("a module takes the place of its functions", () => {
  let scope = toggleScope([], "tai-khoan/dang-nhap", true);
  scope = toggleScope(scope, "tai-khoan-khac/x", true);
  scope = toggleScope(scope, "tai-khoan", true);
  assert.deepEqual(scope, ["tai-khoan-khac/x", "tai-khoan"]);
  assert.equal(coveredByParent("tai-khoan/dang-nhap", scope), true);
  assert.equal(coveredByParent("tai-khoan-khac", scope), false);
  assert.deepEqual(toggleScope(scope, "tai-khoan", false), ["tai-khoan-khac/x"]);
});

test("the knowledge is one source, each document one", () => {
  assert.equal(picksCount({ docs: { 1: [], 2: ["A"] }, scope: ["a", "b"] }), 3);
  assert.equal(picksCount({ docs: {}, scope: [] }), 0);
});

test("the size counts what is chosen; search drops accents", () => {
  const items = [
    { key: "a", kind: "module", title: "A", chars: 10 },
    { key: "a/b", kind: "function", title: "B", chars: 4 },
  ];
  assert.equal(scopeChars(items, ["a/b"]), 4);
  assert.equal(fold("Đăng Nhập"), "dang nhap");
});
