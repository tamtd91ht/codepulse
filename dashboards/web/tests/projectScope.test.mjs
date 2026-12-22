// What the "project" scope is worth to people who manage no dự án (lib/projectScope.ts).
import assert from "node:assert/strict";
import { test } from "node:test";

import { projectScopeNotes, widest } from "../lib/projectScope.ts";

const byKey = {
  "docstudio.use": { label: "Import", scopes: ["project", "all"], project_only: true },
  "tests.edit": { label: "Sửa testcase", scopes: ["team", "project", "all"], project_only: true },
  "review.view": { label: "Xem review", scopes: ["own", "team", "project", "all"], project_only: false },
  "review.request": { label: "Yêu cầu review", scopes: ["own", "project", "all"], project_only: false },
  "dispute.decide": { label: "Duyệt khiếu nại", scopes: ["team", "project", "all"], project_only: false },
};

test("nothing to say without such a right, or without such a person", () => {
  assert.deepEqual(projectScopeNotes([], byKey, ["An"]), []);
  assert.deepEqual(projectScopeNotes(["docstudio.use"], byKey, []), []);
});

test("a right over a whole dự án does nothing; one over people's work keeps its narrower scopes", () => {
  const notes = projectScopeNotes(["docstudio.use", "review.view", "tests.edit", "review.request", "dispute.decide"], byKey, ["An"]);
  assert.equal(notes.length, 4);
  assert.match(notes[0], /^2 quyền .*với An .*, chưa có hiệu lực: Import; Sửa testcase/);
  assert.match(notes[1], /chỉ tới việc của chính họ và của người trong team họ lead: Xem review/);
  assert.match(notes[2], /chỉ tới việc của chính họ: Yêu cầu review/);
  assert.match(notes[3], /chỉ tới việc của người trong team họ lead .*: Duyệt khiếu nại/);
});

test("a long list of people is cut", () => {
  const [note] = projectScopeNotes(["docstudio.use"], byKey, ["A", "B", "C", "D", "E", "F", "G"]);
  assert.match(note, /A, B, C, D, E và 2 người khác/);
});

test("the widest scope wins across sets", () => {
  const items = [
    { permission: "docstudio.use", scope: "project" },
    { permission: "docstudio.use", scope: "all" },
    { permission: "tests.edit", scope: "project" },
    { permission: "tests.edit", scope: "" },
  ];
  assert.deepEqual(widest(items), { "docstudio.use": "all", "tests.edit": "project" });
});
