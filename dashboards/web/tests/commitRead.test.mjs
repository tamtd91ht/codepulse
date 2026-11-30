// The commit search's read loop (lib/commitRead.ts), run by `npm test` (node --test, types stripped).
import assert from "node:assert/strict";
import { test } from "node:test";

import { RETRY_AFTER_MS, listOf, nothing, patiently, readOn, withStates } from "../lib/commitRead.ts";

const row = (sha, extra = {}) => ({ sha, is_merge: false, review_status: null, reviewable: true, ...extra });
const noPause = async () => {};
const failure = (status) => Object.assign(new Error(`HTTP ${status}`), { status });

/** A server holding `shas`, answering `size` a request the way GET /repos/{id}/commits does. */
function server(shas, size) {
  const asked = [];
  const get = async (path) => {
    const skip = Number(new URL(path, "http://x").searchParams.get("skip"));
    asked.push(skip);
    const part = shas.slice(skip, skip + size);
    const more = skip + size < shas.length;
    return {
      ref: "main",
      commits: part.map((sha) => row(sha)),
      hidden: 1,
      truncated: more,
      batch_max: 50,
      reviewed_hidden: 2,
      scanned: part.length + (more ? 1 : 0), // a full list counts the one it stopped at
      read_to: `2026-11-${String(30 - Math.floor(skip / size)).padStart(2, "0")}T00:00:00Z`,
      next_skip: more ? skip + size : null,
    };
  };
  return { get, asked };
}

test("reads on from next_skip until nothing lies behind, each commit once", async () => {
  const shas = Array.from({ length: 25 }, (_, i) => `c${i}`);
  const { get, asked } = server(shas, 10);
  const found = nothing();
  let pages = 0;
  await readOn(get, "/repos/1/commits?ref=main", found, new AbortController().signal, () => pages++, noPause);
  assert.deepEqual(asked, [0, 10, 20]);
  assert.deepEqual(found.commits.map((c) => c.sha), shas);
  assert.equal(found.next, null);
  assert.equal(pages, 3);
  const list = listOf(found);
  assert.equal(list.truncated, false);
  assert.equal(list.scanned, 25); // not 27: the commit a full list stopped at is counted once
  assert.deepEqual([list.hidden, list.reviewed_hidden, list.read_to], [3, 6, "2026-11-28T00:00:00Z"]);
});

test("a commit met again (one was pushed meanwhile) is kept once", async () => {
  const pages = [
    { commits: [row("a"), row("b")], truncated: true, next_skip: 2 },
    { commits: [row("b"), row("c")], truncated: false, next_skip: null },
  ];
  const get = async () => ({ ref: "main", hidden: 0, batch_max: 50, scanned: 2, ...pages.shift() });
  const found = nothing();
  await readOn(get, "/x", found, new AbortController().signal, undefined, noPause);
  assert.deepEqual(found.commits.map((c) => c.sha), ["a", "b", "c"]);
});

test("a stopped read keeps what it found and goes on from there", async () => {
  const shas = Array.from({ length: 30 }, (_, i) => `c${i}`);
  const { get, asked } = server(shas, 10);
  const found = nothing();
  const control = new AbortController();
  // "Dừng tìm" after the first page is in.
  await assert.rejects(readOn(get, "/x", found, control.signal, () => control.abort(), noPause));
  assert.equal(found.commits.length, 10);
  assert.equal(found.next, 10);
  assert.equal(listOf(found).truncated, true);
  await readOn(get, "/x", found, new AbortController().signal, undefined, noPause); // "Tìm tiếp"
  assert.deepEqual(asked, [0, 10, 10, 20]);
  assert.deepEqual(found.commits.map((c) => c.sha), shas);
});

test("more behind without a place to read on is an error, not an end", async () => {
  for (const next_skip of [null, undefined, 0]) {
    const get = async () => ({ ref: "main", commits: [row("a")], hidden: 0, truncated: true, batch_max: 50, next_skip });
    const found = nothing();
    await assert.rejects(readOn(get, "/x", found, new AbortController().signal, undefined, noPause), /đọc tiếp/);
    assert.equal(found.next, 0); // the same place is tried again
  }
});

test("a passing failure is tried again, a final one is not", async () => {
  const signal = new AbortController().signal;
  const waits = [];
  const pause = async (ms) => void waits.push(ms);
  let calls = 0;
  const flaky = async () => {
    calls++;
    if (calls === 1) throw new TypeError("network");
    if (calls === 2) throw failure(502);
    return "ok";
  };
  assert.equal(await patiently(flaky, signal, pause), "ok");
  assert.deepEqual(waits, RETRY_AFTER_MS);

  for (const status of [403, 404, 422]) {
    let tried = 0;
    await assert.rejects(patiently(async () => {
      tried++;
      throw failure(status);
    }, signal, pause));
    assert.equal(tried, 1);
  }
  let down = 0;
  await assert.rejects(patiently(async () => {
    down++;
    throw failure(429);
  }, signal, pause));
  assert.equal(down, 1 + RETRY_AFTER_MS.length); // gives up after the retries
});

test("a stopped read is not tried again", async () => {
  const control = new AbortController();
  let tried = 0;
  await assert.rejects(patiently(async () => {
    tried++;
    control.abort();
    throw new DOMException("stopped", "AbortError");
  }, control.signal, noPause));
  assert.equal(tried, 1);
});

test("states go into the rows they are for; a merge commit keeps its own", () => {
  const rows = [row("a"), row("m", { is_merge: true, reviewable: false, reason: "merge commit" }), row("z")];
  const out = withStates(rows, [
    { sha: "a", review_status: "queued", reviewable: false, reason: "đang trong hàng đợi", review_id: 7 },
    { sha: "m", review_status: null, reviewable: true, reason: null },
    { sha: "unknown", review_status: "done", reviewable: false },
  ]);
  assert.deepEqual(out.map((c) => c.sha), ["a", "m", "z"]);
  assert.deepEqual([out[0].review_status, out[0].reviewable, out[0].review_id], ["queued", false, 7]);
  assert.deepEqual([out[1].reviewable, out[1].reason], [false, "merge commit"]);
  assert.equal(out[2], rows[2]); // a row nothing was answered for is the same object
});
