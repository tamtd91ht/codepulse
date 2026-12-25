import assert from "node:assert/strict";
import { test } from "node:test";

import { NO_TRACE_FILTER, makeFrom, share, traceQuery, traceRows } from "../lib/docstudioTrace.ts";

const row = (key, kind, more = {}) => ({
  key, kind, code: null, title: key, brd: [], srs: [], testcases: [], automation: [], cases: 0, rules: 0, covered: 0,
  ac: 0, ac_covered: 0, linked: 0, results: {}, bugs: [], ...more,
});
const rows = [
  row("a", "module"),
  row("a/b", "function", { brd: [{ id: 1, stale: true }] }),
  row("a/b/r-r1", "rule", { code: "R1", covered: 1, results: { failed: 1 } }),
  row("a/b/r-ac-1", "rule", { code: "AC-1" }),
  row("ab", "module"),
];
const keys = (part) => traceRows(rows, { ...NO_TRACE_FILTER, ...part }).map((r) => r.key);

test("the filters of the matrix", () => {
  assert.equal(keys({}).length, 5);
  assert.deepEqual(keys({ show: "gaps" }), ["a/b/r-ac-1"]);
  assert.deepEqual(keys({ show: "no_srs" }), ["a/b"]);
  assert.deepEqual(keys({ show: "no_brd" }), []);
  assert.deepEqual(keys({ show: "stale" }), ["a/b"]);
  assert.deepEqual(keys({ show: "bugs" }), ["a/b/r-r1"]);
  assert.deepEqual(keys({ module: "a", kind: "module" }), ["a"]); // not "ab"
  assert.deepEqual(keys({ q: "ac-1" }), ["a/b/r-ac-1"]);
});

test("the file has the filters of the screen", () => {
  assert.equal(traceQuery(NO_TRACE_FILTER, "csv"), "format=csv");
  assert.equal(traceQuery({ show: "gaps", module: "a", kind: "", q: "x y" }, "xlsx"), "format=xlsx&show=gaps&module=a&q=x+y");
});

test("a rule is written about in its function; a share never rounds up", () => {
  assert.equal(makeFrom(rows[2]), "a/b");
  assert.equal(makeFrom(rows[0]), "a");
  assert.equal(share(199, 200), 99);
  assert.equal(share(0, 0), null);
});
