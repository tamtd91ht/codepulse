import assert from "node:assert/strict";
import { test } from "node:test";

import { NO_FIND, estimate, found, readCaseTemplate } from "../lib/docstudioMake.ts";

const rule = (key, code, body = "Khoá tài khoản sau 5 lần nhập sai") => ({ key, code, kind: "rule", title: key, body });
const items = [
  { key: "m", kind: "module", title: "M", body: "", code: null },
  { key: "m/f", kind: "function", title: "F", body: "", code: null },
  rule("m/f/r1", "R1"),
  rule("m/f/r2", "R2", "  "),
  rule("m/f/ac1", "AC-1"),
  rule("m/fx/r3", "R3"),
];

test("an estimate counts rules and criteria once, and names what says too little", () => {
  const one = estimate(items, [["m/f"]]);
  assert.deepEqual([one.rules, one.criteria, one.widest], [2, 1, 3]); // m/fx is not under m/f
  assert.deepEqual(one.thin.map((i) => i.code), ["R2"]);
  const split = estimate(items, [["m/f"], ["m/fx"]]);
  assert.deepEqual([split.rules, split.criteria, split.widest], [3, 1, 3]);
  assert.equal(estimate(items, [["m", "m/f"]]).rules, 3);
  assert.equal(estimate([{ ...rule("a", "R9", ""), original: {} }], [["a"]]).thin.length, 0);
  assert.equal(estimate(items, []).widest, 0);
});

test("a document is found by its name without marks, its number, place, person and state", () => {
  const d = { id: 7, title: "BRD - Đăng nhập", kind: "brd", scope: ["m/f"], requested_by: "An", stale: false };
  const by = (f) => found(d, { ...NO_FIND, ...f });
  assert.ok(by({}) && by({ text: "dang nhap" }) && by({ text: "#7" }) && by({ text: "7" }));
  assert.ok(!by({ text: "#8" }) && !by({ kind: "srs" }) && !by({ person: "Bình" }) && !by({ stale: true }));
  assert.ok(by({ place: "m" }) && by({ place: "m/f/r1" }) && !by({ place: "m/fx" }));
  assert.ok(found({ ...d, scope: [] }, { ...NO_FIND, place: "m/fx" })); // of the whole knowledge
  assert.ok(!found({ ...d, scope: [], imported: true }, { ...NO_FIND, place: "m/fx" })); // an upload without a place
});

test("a template that is not one is not read", () => {
  assert.equal(readCaseTemplate("## BRD"), null);
  assert.equal(readCaseTemplate("{}"), null);
  assert.equal(readCaseTemplate('{"prefix":"TC","categories":[],"columns":[],"priorities":[],"guide":""}').prefix, "TC");
});
