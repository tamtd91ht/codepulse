import assert from "node:assert/strict";
import test from "node:test";

import { linkProblem, linkProblems, questionsOf, splitLinks } from "../lib/feedbackText.ts";

test("links are split by line or space, without repeats", () => {
  assert.deepEqual(splitLinks(" https://a.vn/x\nhttps://b.vn  https://a.vn/x\n"), ["https://a.vn/x", "https://b.vn"]);
  assert.deepEqual(splitLinks("  \n"), []);
});

test("only a web address with a domain is accepted", () => {
  for (const ok of ["https://a.vn/x?y=1#z", "http://10.0.0.1:8080/a", "http://localhost:3000"]) assert.equal(linkProblem(ok), null, ok);
  for (const bad of ["a.vn/x", "javascript:alert(1)", "ftp://a.vn", "https://me:pw@a.vn", "https://intranet/x"]) assert.ok(linkProblem(bad), bad);
});

test("answers stay with their question, also when it is no longer asked", () => {
  const old = { question: "Cũ?", answer: "có" };
  const got = questionsOf(["Ai  dùng?", "Khi nào?"], [old, { question: "Ai dùng?", answer: "QC" }]);
  assert.deepEqual(got.map((g) => [g.question, g.answer?.answer ?? null]), [["Ai dùng?", "QC"], ["Khi nào?", null], ["Cũ?", "có"]]);
});

test("a line that is no link is said by its number, and every such line", () => {
  const found = linkProblems("https://a.vn/x\njavascript:alert(1)\n\nkhông phải link\ndata:text/html,x file:///etc/passwd");
  assert.equal(found.length, 6);
  assert.ok(found[0].startsWith("Dòng 2: ") && found[0].includes("javascript:alert(1)"));
  assert.ok(found.slice(1, 4).every((m) => m.startsWith("Dòng 4: ")));
  assert.ok(found.slice(4).every((m) => m.startsWith("Dòng 5: ")));
  assert.deepEqual(linkProblems("https://a.vn\nhttp://b.vn/c?d=1"), []);
});
