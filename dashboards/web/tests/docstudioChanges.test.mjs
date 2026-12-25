import assert from "node:assert/strict";
import { test } from "node:test";

import { filterRows, rangeOf, reordered, rowsOf, searchText, toggleRows, topmost } from "../lib/docstudioChanges.ts";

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

test("the team's order wins over the code, and a row moves among its own", () => {
  const rows = rowsOf([{ ...item("a"), order: ["y", "x"] }, item("a/x"), item("a/x/r-1"), item("a/y"), { ...item("b"), pos: 0 }], []);
  assert.deepEqual(rows.map((r) => r.item.key), ["b", "a", "a/y", "a/x", "a/x/r-1"]);
  assert.deepEqual(reordered(rows, "a/x", { by: -1 }), ["a/x", "a/y"]);
  assert.deepEqual(reordered(rows, "a", { at: "b" }), ["a", "b"]);
  assert.equal(reordered(rows, "a/x", { by: 1 }), null);
  assert.equal(reordered(rows, "a/x", { at: "b" }), null);
});

test("only the rules asked for, and acceptance criteria by their code", () => {
  const rows = rowsOf([item("a"), { ...item("a/x"), kind: "rule", code: "AC-1" }, { ...item("a/y"), kind: "rule", code: "R1" }], []);
  const texts = rows.map(searchText);
  const none = { q: "", kind: "", source: "", changed: false };
  assert.deepEqual(filterRows(rows, texts, { ...none, kind: "ac" }).map((r) => r.item.key), ["a/x"]);
  assert.deepEqual(filterRows(rows, texts, none, new Set(["a/y"])).map((r) => r.item.key), ["a/y"]);
});

test("a place only the screen shows is not put in an order", () => {
  const row = (key, stub) => ({ item: { key, parent: null, kind: "module" }, mark: "", stub });
  assert.deepEqual(reordered([row("a"), row("chung-toan-du-an", true), row("b")], "a", { by: 1 }), ["b", "a"]);
});
