import assert from "node:assert/strict";
import { test } from "node:test";

import { blank, unfit } from "../lib/docstudioCases.ts";
import { CaseQueue } from "../lib/docstudioSave.ts";

const made = (id, title = `Ca ${id}`) => ({ ...blank(id, ["a/r-1"]), title, steps: [{ action: "Mở", expected: "Thấy" }] });
const titles = (l) => l.map((c) => c.title);

/** A server that refuses a save not made on what it holds, and answers when told to. */
function server(cases) {
  const s = { hash: "h0", cases, saves: [], hold: [], fail: null, states: [] };
  s.send = async (next, base) => {
    await new Promise((r) => (s.slow ? s.hold.push(r) : r()));
    if (s.fail) throw s.fail;
    if (base !== s.hash) throw { status: 409 };
    s.cases = next;
    s.saves.push(titles(next));
    s.hash = `h${s.saves.length}`;
    return { hash: s.hash, status: "draft" };
  };
  s.queue = new CaseQueue({ hash: "h0", status: "draft", cases }, s.send, (x) => s.states.push(x), (e) => e.status === 409, unfit);
  return s;
}
const tick = () => new Promise((r) => setTimeout(r, 5));

test("two waiting on a slow save do not refuse each other", async () => {
  const s = server([made(1)]);
  s.slow = true;
  s.queue.show([made(1, "a")]);
  const first = s.queue.flush();
  s.queue.show([made(1, "ab")]);
  const others = [s.queue.flush(), s.queue.flush()];
  while (s.saves.length < 2) {
    await tick();
    s.hold.splice(0).forEach((go) => go());
  }
  assert.deepEqual(await Promise.all([first, ...others]), [true, true, true]);
  assert.deepEqual(s.saves, [["a"], ["ab"]]);
  assert.ok(!s.states.includes("refused"));
});

test("a case not finished does not hold back the others, and is not said to be saved", async () => {
  const kept = [made(1), made(2)];
  const s = server(kept);
  s.queue.show([{ ...kept[0], title: "" }, made(2, "đổi"), blank(3, ["a/r-1"])]);
  assert.equal(await s.queue.flush(), false);
  assert.deepEqual(s.saves, [["Ca 1", "đổi"]]);
  assert.equal(s.states.at(-1), "partial");
  assert.equal(await s.queue.flush(), false);
  assert.equal(s.saves.length, 1); // nothing new: nothing sent
  s.queue.show([made(1, "xong"), s.queue.cases[1]]);
  assert.equal(await s.queue.flush(), true);
});

test("an expected result without its step waits", async () => {
  const s = server([made(1)]);
  s.queue.show([{ ...made(1), steps: [{ action: "", expected: "Thấy" }] }]);
  assert.equal(await s.queue.flush(), false);
  assert.equal(s.saves.length, 0);
});

test("saved by somebody else: refused once, the text stays", async () => {
  const s = server([made(1)]);
  s.hash = "other";
  s.queue.show([made(1, "của tôi")]);
  assert.equal(await s.queue.flush(), false);
  assert.equal(s.states.at(-1), "refused");
  assert.equal(s.queue.accept({ hash: "other", status: "draft", cases: [made(1, "của họ")] }), false);
  assert.deepEqual(titles(s.queue.cases), ["của tôi"]);
});

test("an answer that comes late does not bring old cases back; a newer one does", async () => {
  const s = server([made(1)]);
  s.queue.show([made(1, "mới")]);
  await s.queue.flush();
  assert.equal(s.queue.accept({ hash: "h0", status: "draft", cases: [made(1)] }), false);
  assert.deepEqual(titles(s.queue.cases), ["mới"]);
  assert.equal(s.queue.accept({ hash: "theirs", status: "draft", cases: [made(1, "của họ")] }), true);
  assert.deepEqual(titles(s.queue.cases), ["của họ"]);
});

test("a failed save is tried again; one given up is not", async () => {
  const s = server([made(1)]);
  s.fail = new Error("mạng");
  s.queue.show([made(1, "x")]);
  assert.equal(await s.queue.flush(), false);
  s.fail = null;
  assert.equal(await s.queue.flush(), true);
  s.queue.show([made(1, "y")]);
  s.queue.discard();
  assert.equal(await s.queue.flush(), false);
  assert.deepEqual(s.saves, [["x"]]);
});
