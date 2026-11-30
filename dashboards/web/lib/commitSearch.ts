"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "./api";
import type { CommitList, CommitRow } from "./types";

/**
 * waiting: not started (its turn has not come) · searching: reading GitLab · done: everything
 * the filter matches is listed · stopped: the reader stopped it, what was found stays ·
 * error: a request failed part-way, what was found stays and the read can be taken up again.
 */
export type SearchPhase = "waiting" | "searching" | "done" | "stopped" | "error";

/** What the requests so far add up to. `next`: the `skip` of the next request, null at the end. */
interface Found {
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

const nothing = (): Found => ({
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

const listOf = (found: Found): CommitList => ({
  ref: found.ref,
  commits: found.commits,
  hidden: found.hidden,
  truncated: found.next !== null,
  batch_max: found.batchMax,
  reviewed_hidden: found.reviewedHidden,
  scanned: found.scanned,
  read_to: found.readTo,
});

/**
 * Reads on from `found.next` until the server says nothing lies behind, one bounded request at
 * a time (each stops at the list size or its scan budget and answers `next_skip`). A commit
 * pushed meanwhile shifts the offsets, so a sha seen twice is kept once.
 */
async function readOn(path: string, found: Found, signal: AbortSignal, onPage?: () => void): Promise<void> {
  while (found.next !== null) {
    const skip = found.next;
    const page = await patiently(() =>
      api.get<CommitList>(`${path}${path.includes("?") ? "&" : "?"}skip=${skip}`, { signal }),
      signal,
    );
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

/** A long search is dozens of requests: one that fails on the network, a 5xx or a 429 is
 * tried twice more before the search gives up; other answers (403, 404, 422) are final. */
const RETRY_AFTER_MS = [1500, 5000];
async function patiently<T>(ask: () => Promise<T>, signal: AbortSignal): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    try {
      return await ask();
    } catch (e) {
      const passing = !(e instanceof ApiError) || e.status >= 500 || e.status === 429;
      if (signal.aborted || !passing || attempt >= RETRY_AFTER_MS.length) throw e;
      await new Promise((done) => setTimeout(done, RETRY_AFTER_MS[attempt]));
      if (signal.aborted) throw e;
    }
  }
}

export interface CommitSearch {
  phase: SearchPhase;
  /** What was found so far (it grows while searching); undefined before the first answer. */
  list: CommitList | undefined;
  /** Why the search stopped (phase "error"). */
  error: Error | null;
  /** A background re-read that failed: the list shown is the earlier one. */
  refreshError: Error | null;
  refreshing: boolean;
  /** How long the last complete read took, to pace re-reads. */
  tookMs: number;
  stop: () => void;
  /** Take a stopped or failed search up where it ended. */
  resume: () => void;
  /** Read everything again without clearing what is shown (review states change). */
  refresh: () => void;
}

/**
 * Every commit a filter matches in one repo: `path` is the list request without `skip`, fixed
 * for the life of the component. The search starts once `enabled` and runs to the end of the
 * window unless stopped.
 */
export function useCommitSearch(path: string, enabled: boolean): CommitSearch {
  const [phase, setPhase] = useState<SearchPhase>("waiting");
  const [list, setList] = useState<CommitList | undefined>(undefined);
  const [error, setError] = useState<Error | null>(null);
  const [refreshError, setRefreshError] = useState<Error | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [tookMs, setTookMs] = useState(0);
  const found = useRef<Found>(nothing());
  const run = useRef(0); // a newer run (or an unmount) makes an older one's answers stale
  const abort = useRef<AbortController | null>(null);
  const started = useRef(false);
  const phaseNow = useRef<SearchPhase>("waiting");
  const to = (next: SearchPhase) => {
    phaseNow.current = next;
    setPhase(next);
  };

  const search = useCallback(async () => {
    const mine = ++run.current;
    abort.current?.abort();
    const control = new AbortController();
    abort.current = control;
    const acc = found.current;
    const began = Date.now();
    setError(null);
    to("searching");
    try {
      await readOn(path, acc, control.signal, () => {
        if (run.current === mine) setList(listOf(acc));
      });
      if (run.current !== mine) return;
      setList(listOf(acc));
      setTookMs(Date.now() - began);
      to("done");
    } catch (e) {
      if (run.current !== mine || control.signal.aborted) return;
      setError(e instanceof Error ? e : new Error(String(e)));
      to("error");
    }
  }, [path]);

  useEffect(() => {
    if (!enabled || started.current) return;
    started.current = true;
    void search();
  }, [enabled, search]);
  useEffect(
    () => () => {
      run.current++;
      abort.current?.abort();
      started.current = false;
    },
    [],
  );

  const stop = useCallback(() => {
    if (phaseNow.current !== "searching" && phaseNow.current !== "waiting") return;
    run.current++;
    abort.current?.abort();
    started.current = true; // a waiting one does not start by itself any more
    setRefreshing(false);
    to("stopped");
  }, []);

  const resume = useCallback(() => {
    if (phaseNow.current !== "stopped" && phaseNow.current !== "error") return;
    void search();
  }, [search]);

  const refresh = useCallback(() => {
    if (phaseNow.current !== "done") return;
    const mine = ++run.current;
    abort.current?.abort();
    const control = new AbortController();
    abort.current = control;
    const fresh = nothing();
    const began = Date.now();
    setRefreshing(true);
    readOn(path, fresh, control.signal)
      .then(() => {
        if (run.current !== mine) return;
        found.current = fresh;
        setList(listOf(fresh));
        setTookMs(Date.now() - began);
        setRefreshError(null);
        setRefreshing(false);
      })
      .catch((e: unknown) => {
        if (run.current !== mine || control.signal.aborted) return;
        setRefreshError(e instanceof Error ? e : new Error(String(e)));
        setRefreshing(false);
      });
  }, [path]);

  return { phase, list, error, refreshError, refreshing, tookMs, stop, resume, refresh };
}
