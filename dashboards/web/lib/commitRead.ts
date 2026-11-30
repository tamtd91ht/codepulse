/**
 * Reading every commit a filter matches, one bounded request after another: the part of the
 * commit search that needs no React and no browser (lib/commitSearch.ts is the hook around it).
 * Type imports only, so `node --test` runs this file as it is (tests/commitRead.test.mjs).
 */
import type { CommitList, CommitRow, CommitState } from "./types";

/** What the requests so far add up to. `next`: the `skip` of the next request, null at the end. */
export interface Found {
  ref: string;
  commits: CommitRow[];
  seen: Set<string>;
  hidden: number;
  reviewedHidden: number;
  scanned: number;
  readTo: string | null;
  batchMax: number;
  next: number | null;
}

export const nothing = (): Found => ({
  ref: "",
  commits: [],
  seen: new Set(),
  hidden: 0,
  reviewedHidden: 0,
  scanned: 0,
  readTo: null,
  batchMax: 50,
  next: 0,
});

export const listOf = (found: Found): CommitList => ({
  ref: found.ref,
  commits: found.commits,
  hidden: found.hidden,
  truncated: found.next !== null,
  batch_max: found.batchMax,
  reviewed_hidden: found.reviewedHidden,
  scanned: found.scanned,
  read_to: found.readTo,
});

/** GET a list page; rejects with an error that carries `status` when the server answered one. */
export type GetPage = (path: string, signal: AbortSignal) => Promise<CommitList>;
const sleep = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

/** A long search is dozens of requests: one that fails on the network, a 5xx or a 429 is
 * tried twice more before the search gives up; other answers (403, 404, 422) are final. */
export const RETRY_AFTER_MS = [1500, 5000];
export async function patiently<T>(ask: () => Promise<T>, signal: AbortSignal, pause = sleep): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await ask();
    } catch (e) {
      const status = (e as { status?: unknown } | null)?.status;
      const passing = typeof status !== "number" || status >= 500 || status === 429;
      if (signal.aborted || !passing || attempt >= RETRY_AFTER_MS.length) throw e;
      await pause(RETRY_AFTER_MS[attempt]);
      if (signal.aborted) throw e;
    }
  }
}

/**
 * Reads on from `found.next` until the server says nothing lies behind, one bounded request at
 * a time (each stops at the list size or its scan budget and answers `next_skip`). A commit
 * pushed meanwhile shifts the offsets, so a sha seen twice is kept once. A read that is cut
 * (an abort, an error) leaves `found` at the last whole page: calling again goes on from there.
 */
export async function readOn(
  get: GetPage,
  path: string,
  found: Found,
  signal: AbortSignal,
  onPage?: () => void,
  pause = sleep,
): Promise<void> {
  while (found.next !== null) {
    const skip = found.next;
    const page = await patiently(() => get(`${path}${path.includes("?") ? "&" : "?"}skip=${skip}`, signal), signal, pause);
    if (signal.aborted) throw new DOMException("stopped", "AbortError"); // answered as it was stopped
    for (const c of page.commits)
      if (!found.seen.has(c.sha)) {
        found.seen.add(c.sha);
        found.commits.push(c);
      }
    found.ref = page.ref;
    found.hidden += page.hidden;
    found.reviewedHidden += page.reviewed_hidden ?? 0;
    found.readTo = page.read_to ?? found.readTo;
    found.batchMax = page.batch_max;
    const next = page.truncated ? (page.next_skip ?? null) : null;
    // More lies behind, and the server did not say where (or said the same place again): the
    // list is not whole, so this is no end. `found.next` stays, to try again from here.
    if (page.truncated && (next === null || next <= skip)) throw new Error("máy chủ không cho biết đọc tiếp từ đâu");
    found.next = next;
    // `next_skip` is how many were read so far (a full list counts its last commit twice).
    found.scanned = found.next ?? skip + (page.scanned ?? 0);
    onPage?.();
  }
}

/** The list with the states a commit-states read answered put in: rows keep their place, and
 * a merge commit its state (the answer does not know it is one). */
export function withStates(commits: CommitRow[], states: Iterable<CommitState>): CommitRow[] {
  const got = new Map<string, CommitState>();
  for (const state of states) got.set(state.sha, state);
  return commits.map((c) => {
    const state = got.get(c.sha);
    return state && !c.is_merge ? { ...c, ...state } : c;
  });
}
