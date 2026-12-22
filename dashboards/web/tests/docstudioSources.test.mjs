import assert from "node:assert/strict";
import { test } from "node:test";

import { acceptBody, fits, placeName, rereadable, statusText, suggestionText, unsettled } from "../lib/docstudioSources.ts";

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
