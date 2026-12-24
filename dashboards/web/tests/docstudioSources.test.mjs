import assert from "node:assert/strict";
import { test } from "node:test";

import { acceptBody, fits, pickedTotals, placeName, rereadable, standingPicks, statusText, suggestionText, togglePicked, unsettled } from "../lib/docstudioSources.ts";
import { itemsAt } from "../lib/docstudio.ts";

const counts = { total: 0, pending: 0, ready: 0, working: 0, review: 0 };
const nodes = [
  { id: 1, parent_id: null, kind: "module", name: "Tài khoản", key: "tai-khoan", in_kb: true, counts },
  { id: 2, parent_id: 1, kind: "function", name: "Đăng nhập", key: "tai-khoan/dang-nhap", in_kb: true, counts },
];

test("places are named by their chain", () => {
  assert.equal(placeName("node", 2, nodes), "Tài khoản › Đăng nhập");
  assert.equal(placeName("node", 1, nodes), "Tài khoản");
  assert.equal(placeName("common", null, nodes), "Chung toàn dự án");
  assert.equal(placeName("node", 9, nodes), "—");
});

test("a suggestion is shown and taken as it is", () => {
  const known = { status: "ready", place: "node", node_id: 2 };
  assert.equal(suggestionText(known, nodes), "Tài khoản › Đăng nhập");
  assert.deepEqual(acceptBody(known), { place: "node", node_id: 2 });
  const fresh = { status: "ready", place: "node", node_id: null, module: "Đơn hàng", function: "Huỷ" };
  assert.equal(suggestionText(fresh, nodes), "Đơn hàng › Huỷ (tạo mới)");
  assert.deepEqual(acceptBody(fresh), { place: "node", module: "Đơn hàng", function: "Huỷ" });
  assert.equal(suggestionText({ status: "ready", place: "node", node_id: 9 }, nodes), null);
  assert.equal(suggestionText({ status: "queued" }, nodes), null);
});

test("status, polling and what can be read again", () => {
  assert.equal(statusText({ status: "in_kb", kb_version: 3 }), "Đã vào kho (v3)");
  assert.equal(unsettled([{ status: "new", suggestion: { status: "queued" } }]), true);
  assert.equal(unsettled([{ status: "review", suggestion: null }]), false);
  assert.equal(rereadable({ type: "mockup", meta: { file: "a.html" } }), false);
  assert.equal(rereadable({ type: "web", meta: { url: "https://x" } }), true);
});

test("files go only where they belong", () => {
  const png = { name: "a.png", type: "image/png" };
  assert.equal(fits("ui", png), true);
  assert.equal(fits("doc", png), false);
  assert.equal(fits("mockup", { name: "a.HTML", type: "text/html" }), true);
  assert.equal(fits("code", { name: "a.py", type: "" }), false);
});

test("a module is ticked with its functions, what the knowledge holds is not", () => {
  const c = (total, review = 0) => ({ ...counts, total, review });
  const tree = [
    ...nodes,
    { id: 3, parent_id: null, kind: "module", name: "Đơn hàng", key: "don-hang", in_kb: false, counts: c(3, 1) },
    { id: 4, parent_id: 3, kind: "function", name: "Huỷ", key: "don-hang/huy", in_kb: false, counts: c(2, 1) },
    { id: 5, parent_id: 1, kind: "function", name: "Quên", key: "tai-khoan/quen", in_kb: false, counts: c(1) },
  ];
  const by = (id) => tree.find((n) => n.id === id);
  const all = togglePicked(tree, new Set(), by(3));
  assert.deepEqual([...all].sort(), [3, 4]);
  assert.deepEqual([...togglePicked(tree, all, by(4))], []); // the function stays, so does its module
  assert.deepEqual([...togglePicked(tree, new Set(), by(1))], []);
  assert.deepEqual([...standingPicks(tree, new Set([1, 3, 4, 9]))].sort(), [3, 4]); // gone or in the knowledge
  const grown = [...tree, { id: 6, parent_id: 3, kind: "function", name: "Mới", key: "don-hang/moi", in_kb: false, counts: c(0) }];
  assert.deepEqual([...standingPicks(grown, all)], [4]);
  const both = togglePicked(tree, all, by(5));
  const got = pickedTotals(tree, both);
  assert.deepEqual([got.nodes.length, got.sources, got.held], [3, 4, 1]); // the module's count holds its function's
});

test("what the knowledge holds at a place", () => {
  const item = (key, body = "x") => ({ key, body });
  const items = [item("a", ""), item("a/f", "mô tả"), item("a/f/r-1"), item("a/f2/r-1"), item("ab/f/r-1")];
  const keys = (key) => itemsAt(items, key).map((i) => i.key);
  assert.deepEqual(keys("a"), ["a/f", "a/f/r-1", "a/f2/r-1"]);
  assert.deepEqual(keys("a/f"), ["a/f", "a/f/r-1"]);
  assert.deepEqual(keys("b"), []);
});
