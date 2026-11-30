"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "./api";
import type { CommitList, CommitRow, CommitState } from "./types";

const STATES_AT_ONCE = 500; // shas one commit-states request takes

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
  /** A background read that failed: the list shown is the earlier one. */
  refreshError: Error | null;
  refreshing: boolean;
  stop: () => void;
  /** Take a stopped or failed search up where it ended. */
  resume: () => void;
  /** Read the review state of these listed commits again, from the database (GitLab is not
   * asked): rows keep their place, only their state changes. Works in any phase. */
  check: (shas: string[]) => void;
  /** Shas a state read was not answered for (stored under another repo, or not stored): asking
   * again changes nothing, so a poll leaves them out. */
  unanswered: ReadonlySet<string>;
  /** Search again from the start without clearing what is shown (an author was linked, so
   * who wrote what changed). Only after a search that ran to the end. */
  reload: () => void;
}

/**
 * Every commit a filter matches in one repo: `path` is the list request without `skip`, fixed
 * for the life of the component, `statesPath` the repo's commit-states. The search starts once
 * `enabled` and runs to the end of the window unless stopped.
 */
export function useCommitSearch(path: string, statesPath: string, enabled: boolean): CommitSearch {
  const [phase, setPhase] = useState<SearchPhase>("waiting");
  const [list, setList] = useState<CommitList | undefined>(undefined);
  const [error, setError] = useState<Error | null>(null);
  const [refreshError, setRefreshError] = useState<Error | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const checking = useRef(0); // the newest state read; an older one's answer is dropped
  const [unanswered, setUnanswered] = useState<ReadonlySet<string>>(new Set());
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
    setError(null);
    to("searching");
    try {
      await readOn(path, acc, control.signal, () => {
        if (run.current === mine) setList(listOf(acc));
      });
      if (run.current !== mine) return;
      setList(listOf(acc));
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
      checking.current++;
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

  const check = useCallback(
    (shas: string[]) => {
      if (shas.length === 0) return;
      const mine = ++checking.current;
      setRefreshing(true);
      (async () => {
        const got = new Map<string, CommitState>();
        for (let i = 0; i < shas.length; i += STATES_AT_ONCE) {
          const part = await api.post<CommitState[]>(statesPath, { shas: shas.slice(i, i + STATES_AT_ONCE) });
          for (const state of part) got.set(state.sha, state);
        }
        return got;
      })()
        .then((got) => {
          if (checking.current !== mine) return;
          // The list of now (a search may have added rows meanwhile); a merge commit keeps
          // its state, the answer does not know it is one.
          const acc = found.current;
          acc.commits = acc.commits.map((c) => {
            const state = got.get(c.sha);
            return state && !c.is_merge ? { ...c, ...state } : c;
          });
          setList(listOf(acc));
          const silent = shas.filter((sha) => !got.has(sha));
          if (silent.length) setUnanswered((prev) => new Set([...prev, ...silent]));
          setRefreshError(null);
          setRefreshing(false);
        })
        .catch((e: unknown) => {
          if (checking.current !== mine) return;
          setRefreshError(e instanceof Error ? e : new Error(String(e)));
          setRefreshing(false);
        });
    },
    [statesPath],
  );

  const reload = useCallback(() => {
    if (phaseNow.current !== "done") return;
    checking.current++; // a state read under way would patch the list this replaces
    const mine = ++run.current;
    abort.current?.abort();
    const control = new AbortController();
    abort.current = control;
    const fresh = nothing();
    setRefreshing(true);
    readOn(path, fresh, control.signal)
      .then(() => {
        if (run.current !== mine) return;
        found.current = fresh;
        setList(listOf(fresh));
        setRefreshError(null);
        setRefreshing(false);
      })
      .catch((e: unknown) => {
        if (run.current !== mine || control.signal.aborted) return;
        setRefreshError(e instanceof Error ? e : new Error(String(e)));
        setRefreshing(false);
      });
  }, [path]);

  return { phase, list, error, refreshError, refreshing, stop, resume, check, unanswered, reload };
}
