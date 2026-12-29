import assert from "node:assert/strict";
import { test } from "node:test";

import { arcs, casesOf, estimateOf, needsComment, nextPending, progressPct, rerunStatuses, runKey, sectionsUnder, setAll, tick, workload } from "../lib/testpick.ts";

const sections = [
  { id: 1, parent_id: null },
  { id: 2, parent_id: 1 },
  { id: 3, parent_id: 2 },
  { id: 4, parent_id: null },
];
const cases = [
  { id: 10, suite_id: 1, section_id: 1, estimate_s: 60 },
  { id: 11, suite_id: 1, section_id: 3, estimate_s: 120 },
  { id: 12, suite_id: 1, section_id: 4 },
  { id: 13, suite_id: 1, section_id: null },
  { id: 20, suite_id: 2, section_id: null, estimate_s: 30 },
];

test("a section holds the cases of every section below it", () => {
  assert.deepEqual([...sectionsUnder(sections, 1)].sort(), [1, 2, 3]);
  assert.deepEqual(casesOf(cases, { suite: 1, section: 1 }, sections).map((c) => c.id), [10, 11]);
  assert.deepEqual(casesOf(cases, { suite: 1 }, sections).map((c) => c.id), [10, 11, 12, 13]);
  assert.equal(casesOf(cases, null, sections).length, 5);
});

test("a node is ticked, half ticked or not; ticking it takes all of its cases", () => {
  const ids = [10, 11];
  assert.equal(tick(ids, new Set()), "none");
  assert.equal(tick(ids, new Set([10])), "some");
  assert.equal(tick(ids, new Set([10, 11, 20])), "all");
  assert.equal(tick([], new Set([10])), "none");
  assert.deepEqual([...setAll(new Set([20]), ids, true)].sort(), [10, 11, 20]);
  assert.deepEqual([...setAll(new Set([10, 11, 20]), ids, false)], [20]);
});

test("the estimate adds what is known and counts what is not", () => {
  assert.deepEqual(estimateOf(cases, new Set([10, 11, 12])), { seconds: 180, unknown: 1 });
});

test("progress leaves Retest out; the pass rate is another number", () => {
  const counts = { untested: 2, passed: 4, failed: 1, blocked: 1, retest: 2, total: 10 };
  assert.equal(progressPct(counts), 60);
  assert.equal(progressPct({ ...counts, total: 0 }), 0);
  const ring = arcs(counts, ["passed", "failed", "blocked", "retest", "untested"]);
  assert.deepEqual(ring.map((a) => [a.key, a.n]), [["passed", 4], ["failed", 1], ["blocked", 1], ["retest", 2], ["untested", 2]]);
  assert.ok(Math.abs(ring.reduce((sum, a) => sum + a.share, 0) - 1) < 1e-9);
  assert.equal(ring[1].from, 0.4);
});

test("running on goes to the next test Untested or Retest, as shown, then from the top", () => {
  const order = [
    { id: 1, status: "untested" },
    { id: 2, status: "passed" },
    { id: 3, status: "retest" },
    { id: 4, status: "failed" },
  ];
  assert.equal(nextPending(order, 2), 3);
  assert.equal(nextPending(order, 3), 1);
  assert.equal(nextPending(order, 1), 3);
  assert.equal(nextPending([{ id: 1, status: "untested" }], 1), null);
  // The test recorded left the list (a status filter): on from the top.
  assert.equal(nextPending(order, 99), 1);
  // ...or on from where it stood: it was third, so what is third now comes first.
  assert.equal(nextPending([{ id: 1, status: "untested" }, { id: 2, status: "untested" }, { id: 4, status: "untested" }], 3, 2), 4);
  assert.equal(nextPending([{ id: 1, status: "untested" }, { id: 2, status: "passed" }], 3, 2), 1);
  assert.equal(nextPending(order.map((t) => ({ ...t, status: "passed" })), 2), null);
});

test("workload by who the tests are given to; Failed and Blocked say why", () => {
  const an = { id: 1, name: "An" };
  const rows = workload([{ status: "passed", assigned_to: an }, { status: "retest", assigned_to: an }, { status: "untested" }]);
  assert.deepEqual(rows, [{ id: 1, name: "An", total: 2, done: 1 }, { id: null, name: "Chưa giao", total: 1, done: 0 }]);
  assert.deepEqual(["passed", "failed", "blocked", "retest"].map(needsComment), [false, true, true, false]);
});

test("keys of the test drawer: P records once however long it is held; typing is left alone", () => {
  const keys = { passed: "P", failed: "F", blocked: "B", retest: "R", skipped: "S" };
  const free = { record: true, typing: false };
  assert.deepEqual(runKey({ key: "p" }, free, keys), { kind: "status", status: "passed" });
  assert.deepEqual(runKey({ key: "F" }, free, keys), { kind: "status", status: "failed" });
  assert.equal(runKey({ key: "p", repeat: true }, free, keys), null);
  assert.deepEqual(runKey({ key: "j", repeat: true }, free, keys), { kind: "next" });
  assert.deepEqual(runKey({ key: "ArrowLeft" }, free, keys), { kind: "prev" });
  assert.deepEqual(runKey({ key: "?" }, free, keys), { kind: "help" });
  assert.equal(runKey({ key: "p" }, { record: true, typing: true }, keys), null);
  assert.equal(runKey({ key: "p" }, { record: false, typing: false }, keys), null);
  assert.equal(runKey({ key: "p", ctrlKey: true }, free, keys), null);
  assert.equal(runKey({ key: "x" }, free, keys), null);
});

test("a rerun of what did not pass takes the project's own red and amber statuses too", () => {
  const defs = [
    { key: "failed", color: "bad", builtin: true },
    { key: "wontfix", color: "bad", builtin: false },
    { key: "flaky", color: "warn", builtin: false },
    { key: "ok_notes", color: "good", builtin: false },
  ];
  assert.deepEqual(rerunStatuses(defs), ["failed", "blocked", "retest", "wontfix", "flaky"]);
  assert.deepEqual(rerunStatuses(null), ["failed", "blocked", "retest"]);
});
