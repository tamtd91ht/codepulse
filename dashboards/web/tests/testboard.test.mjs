import assert from "node:assert/strict";
import { test } from "node:test";

import {
  NO_WHERE,
  activeFilters,
  barParts,
  clearFilters,
  fitColumns,
  listQuery,
  neighbour,
  orderedColumns,
  rates,
  readColumns,
  readWhere,
  tallyOf,
  writeWhere,
} from "../lib/testboard.ts";

test("a progress bar goes from passed to untested, and leaves empty parts out", () => {
  const parts = barParts({ untested: 2, failed: 1, passed: 4, retest: 1, blocked: 0, "can-xem": 2 });
  assert.deepEqual(parts.map((p) => p.key), ["passed", "retest", "failed", "can-xem", "untested"]);
  assert.equal(parts[0].pct, 40);
  assert.deepEqual(barParts({}), []);
  assert.deepEqual(barParts(null), []);
});

test("the tally of the cases shown: no result is untested, but in a run it is not counted", () => {
  const cases = [{ result: { status: "passed" } }, { result: null }, { result: { status: "passed" } }, {}];
  assert.deepEqual(tallyOf(cases, false), { passed: 2, untested: 2 });
  assert.deepEqual(tallyOf(cases, true), { passed: 2 });
});

test("progress and pass rate are two numbers, and retest is not run", () => {
  // 7 tests: 4 passed, 1 failed, 2 untested (BRD 7.8 AC1): 57% passed, 71% run.
  assert.deepEqual(rates({ passed: 4, failed: 1, untested: 2 }), { total: 7, done: 71, passed: 57 });
  assert.deepEqual(rates({ passed: 1, retest: 1 }), { total: 2, done: 50, passed: 50 });
  assert.deepEqual(rates({}), { total: 0, done: 0, passed: 0 });
});

test("the next case follows the order shown, and the last one stays", () => {
  assert.equal(neighbour([5, 9, 2], 5, 1), 9);
  assert.equal(neighbour([5, 9, 2], 2, 1), 2);
  assert.equal(neighbour([5, 9, 2], 5, -1), 5);
  assert.equal(neighbour([5, 9, 2], null, 1), 5);
  assert.equal(neighbour([5, 9, 2], 77, 1), 5);
  assert.equal(neighbour([], 1, 1), null);
});

test("the columns kept are read back in their order, and unknown ones are dropped", () => {
  assert.deepEqual(readColumns(null), ["result", "labels", "type", "priority"]);
  assert.deepEqual(readColumns("priority, result,nope,priority"), ["priority", "result"]);
  assert.deepEqual(readColumns(""), []);
  assert.deepEqual(orderedColumns(["priority", "result"]).slice(0, 3).map((c) => c.key), ["priority", "result", "labels"]);
  // With little room the result stays longest.
  assert.deepEqual(fitColumns(["labels", "type", "priority", "result"], 2), ["labels", "result"]);
  assert.deepEqual(fitColumns(["type", "result"], 5), ["type", "result"]);
});

test("the view goes into the URL and comes back, next to the page's own params", () => {
  const where = { ...NO_WHERE, section: 12, open: 345, run: 5, sort: "priority", q: " đăng nhập ", result: "failed", problem: true };
  const search = writeWhere("project=3&suite=8&tab=cases", where);
  const p = new URLSearchParams(search);
  assert.equal(p.get("project"), "3");
  assert.equal(p.get("case"), "345");
  assert.equal(p.get("ctx"), "5");
  assert.equal(p.get("f_q"), "đăng nhập");
  const back = readWhere(search);
  assert.deepEqual(back, { ...where, q: "đăng nhập" });
  // Defaults leave nothing behind, and what is not a number is not a place.
  assert.equal(writeWhere(search, NO_WHERE), "project=3&suite=8&tab=cases");
  assert.equal(readWhere("section=abc&case=-1&sort=name").section, null);
  assert.equal(readWhere("section=abc&case=-1&sort=name").sort, "section");
});

test("filters: which are on, clearing them, and the list query", () => {
  const where = { ...NO_WHERE, section: 4, run: 9, origin: "import", problem: true, archived: true };
  assert.deepEqual(activeFilters(where), [["origin", "import"], ["problem", "1"]]);
  const cleared = clearFilters(where);
  assert.deepEqual(activeFilters(cleared), []);
  assert.equal(cleared.section, 4);
  assert.equal(cleared.run, 9);
  const q = new URLSearchParams(listQuery(3, 8, where, 200));
  assert.equal(q.get("suite_id"), "8");
  assert.equal(q.get("section_id"), "4");
  assert.equal(q.get("origin"), "import");
  assert.equal(q.get("run_id"), "9");
  assert.equal(q.get("archived"), "true");
  assert.equal(q.get("sort"), "section");
  // A section means nothing without its suite.
  assert.equal(new URLSearchParams(listQuery(3, null, where, 200)).get("section_id"), null);
});
