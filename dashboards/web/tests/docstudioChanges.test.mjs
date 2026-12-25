import assert from "node:assert/strict";
import { test } from "node:test";

import { filterRows, rangeOf, rowsOf, searchText, toggleRows, topmost } from "../lib/docstudioChanges.ts";

const item = (key, body = "") => ({
  key, body, kind: ["module", "function", "rule"][key.split("/").length - 1], parent: key.includes("/") ? key.slice(0, key.lastIndexOf("/")) : null,
  code: null, title: key, source: { name: "", where: "" }, hash: key + body,
});
const items = [item("a"), item("a/x"), item("a/x/r-1"), item("a/x/r-2"), item("b")];

test("changes are seen in the tree, what goes stays marked", () => {
  const rows = rowsOf(items, [
    { before: null, after: item("a/x/r-3") },
    { before: items[2], after: item("a/x/r-1", "mới") },
    { before: items[3], after: null },
    { before: items[1], after: { ...item("b/x"), parent: "b" } },
  ]);
  assert.deepEqual(rows.map((r) => [r.item.key, r.mark]), [
    ["a", undefined], ["a/x", "added"], ["a/x/r-1", "changed"], ["a/x/r-2", "removed"], ["a/x/r-3", "added"], ["b", undefined], ["b/x", "moved"],
  ]);
});

test("a place is ticked with what is inside, and let go with any of it", () => {
  const all = items.map((i) => i.key);
  const on = toggleRows(new Set(), ["a"], true, all);
  assert.deepEqual([...on], ["a", "a/x", "a/x/r-1", "a/x/r-2"]);
  assert.deepEqual(topmost(on), ["a"]);
  assert.deepEqual([...toggleRows(on, ["a/x/r-1"], false, all)], ["a/x/r-2"]);
});

test("Shift takes the rows between, either way", () => {
  const all = items.map((i) => i.key);
  assert.deepEqual(rangeOf(all, "a/x/r-2", "a/x"), ["a/x", "a/x/r-1", "a/x/r-2"]);
  assert.deepEqual(rangeOf(all, null, "b"), ["b"]);
});

test("search does not mind the marks", () => {
  const f = { q: "khoa tai", kind: "", source: "", changed: false };
  const rows = [{ item: { ...items[2], title: "Khoá tài khoản" } }, { item: items[3] }];
  const texts = rows.map(searchText);
  assert.deepEqual(filterRows(rows, texts, f), [rows[0]]);
  assert.deepEqual(filterRows(rows, texts, { ...f, q: "", changed: true }), []);
});

test("a rule for the whole dự án stands under its own place, not another module", () => {
  const rows = rowsOf(items, [{ before: null, after: item("chung-toan-du-an/chung/r-1") }]);
  assert.deepEqual(rows.slice(-3).map((r) => [r.item.title, Boolean(r.stub)]), [
    ["Chung toàn dự án", true], ["Chung", true], ["chung-toan-du-an/chung/r-1", false],
  ]);
});

test("codes are in the order people count", () => {
  const rows = rowsOf(["a/x/r-r10", "a/x/r-r2", "a/x", "a"].map((k) => item(k)), []);
  assert.deepEqual(rows.map((r) => r.item.key), ["a", "a/x", "a/x/r-r2", "a/x/r-r10"]);
});
