/* Choosing the cases of a test run by ticking them (docs/specs/30b §12.2): which cases a node of
 * the tree holds, its three-state tick, the time the choice is estimated to take. No imports that
 * need a browser: tests/testpick.test.mjs reads it. */

export interface PickCase {
  id: number;
  suite_id: number;
  section_id?: number | null;
  estimate_s?: number | null;
}

export interface PickSection {
  id: number;
  parent_id: number | null;
}

/** A node of the tree: a suite, or one of its sections (with those below). */
export interface PickNode {
  suite: number;
  section?: number | null;
}

/** `id` and every section below it. */
export function sectionsUnder(sections: PickSection[], id: number): Set<number> {
  const out = new Set<number>([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const s of sections) {
      if (s.parent_id !== null && out.has(s.parent_id) && !out.has(s.id)) {
        out.add(s.id);
        grew = true;
      }
    }
  }
  return out;
}

/** The cases a node holds, in the order given. */
export function casesOf<T extends PickCase>(cases: T[], node: PickNode | null, sections: PickSection[]): T[] {
  if (!node) return cases;
  const inSuite = cases.filter((c) => c.suite_id === node.suite);
  if (node.section == null) return inSuite;
  const under = sectionsUnder(sections, node.section);
  return inSuite.filter((c) => c.section_id != null && under.has(c.section_id));
}

export type Tick = "all" | "some" | "none";

export function tick(ids: number[], picked: ReadonlySet<number>): Tick {
  if (!ids.length) return "none";
  const n = ids.reduce((sum, id) => sum + (picked.has(id) ? 1 : 0), 0);
  return n === 0 ? "none" : n === ids.length ? "all" : "some";
}

/** Tick (or untick) every one of `ids`; the rest of the choice stays. */
export function setAll(picked: ReadonlySet<number>, ids: number[], on: boolean): Set<number> {
  const out = new Set(picked);
  for (const id of ids) {
    if (on) out.add(id);
    else out.delete(id);
  }
  return out;
}

/** Seconds the chosen cases are estimated to take, and how many of them have no estimate. */
export function estimateOf(cases: PickCase[], picked: ReadonlySet<number>): { seconds: number; unknown: number } {
  let seconds = 0;
  let unknown = 0;
  for (const c of cases) {
    if (!picked.has(c.id)) continue;
    if (c.estimate_s) seconds += c.estimate_s;
    else unknown += 1;
  }
  return { seconds, unknown };
}

/** Tests by status, with `total`. */
export type Tally = { total: number; untested?: number; retest?: number } & Record<string, number | undefined>;

/* ---- docs/specs/30b §12: progress and pass rate apart, the ring, running on ---- */

/** "Tiến độ": tests run to an end (not Untested, not Retest) of all the tests. */
export function progressPct(c: Tally | null | undefined): number {
  if (!c || !c.total) return 0;
  const waiting = (c.untested ?? 0) + (c.retest ?? 0);
  return Math.round(((c.total - waiting) / c.total) * 100);
}

export interface Arc {
  key: string;
  n: number;
  /** Share of the whole, 0..1, and where it starts. */
  share: number;
  from: number;
}

/** The ring's parts in `keys` order (then any other key the counts carry); empty ones left out. */
export function arcs(counts: Tally | null | undefined, keys: string[]): Arc[] {
  const total = counts?.total ?? 0;
  if (!counts || !total) return [];
  const all = [...keys, ...Object.keys(counts).filter((k) => k !== "total" && !keys.includes(k))];
  const out: Arc[] = [];
  let from = 0;
  for (const key of all) {
    const n = Number(counts[key] ?? 0);
    if (!n) continue;
    out.push({ key, n, share: n / total, from });
    from += n / total;
  }
  return out;
}

/** The test to run after `after`, in the order shown: the next one Untested or Retest, looking
 *  on from `after` and then from the top; null when none is left. */
export function nextPending(order: { id: number; status: string }[], after: number, was?: number): number | null {
  // `was`: where `after` stood before it left the list (a status filter): on from there.
  const found = order.findIndex((t) => t.id === after);
  const at = found >= 0 ? found : Math.min(Math.max((was ?? 0) - 1, -1), order.length - 1);
  const waiting = (t: { id: number; status: string }) => t.id !== after && (t.status === "untested" || t.status === "retest");
  return (order.slice(at + 1).find(waiting) ?? order.slice(0, at + 1).find(waiting))?.id ?? null;
}

export interface Load {
  id: number | null;
  name: string;
  total: number;
  /** Run to an end (as progressPct counts). */
  done: number;
}

/** Tests by who they are given to, the busiest first; "Chưa giao" last. */
export function workload(tests: { status: string; assigned_to?: { id: number; name: string } | null }[]): Load[] {
  const by = new Map<number | null, Load>();
  for (const t of tests) {
    const id = t.assigned_to?.id ?? null;
    const row = by.get(id) ?? { id, name: t.assigned_to?.name ?? "Chưa giao", total: 0, done: 0 };
    row.total += 1;
    if (t.status !== "untested" && t.status !== "retest") row.done += 1;
    by.set(id, row);
  }
  return [...by.values()].sort((a, b) => Number(a.id === null) - Number(b.id === null) || b.total - a.total || a.name.localeCompare(b.name));
}

/** Failed and Blocked say why (30b §12.3). */
export function needsComment(status: string | null | undefined): boolean {
  return status === "failed" || status === "blocked";
}

/** What a key does in the drawer of a test (30b §12.3). `null`: not ours. A key held down
 *  records nothing more (one press, one result); J / K may repeat. */
export type RunKey = { kind: "next" } | { kind: "prev" } | { kind: "help" } | { kind: "status"; status: string };

export function runKey(
  e: { key: string; repeat?: boolean; altKey?: boolean; ctrlKey?: boolean; metaKey?: boolean },
  can: { record: boolean; typing: boolean },
  statusKeys: Record<string, string>,
): RunKey | null {
  if (e.altKey || e.ctrlKey || e.metaKey || can.typing) return null;
  const key = e.key.toLowerCase();
  if (key === "arrowright" || key === "j") return { kind: "next" };
  if (key === "arrowleft" || key === "k") return { kind: "prev" };
  if (e.key === "?") return { kind: "help" };
  const status = Object.entries(statusKeys).find(([, k]) => k.toLowerCase() === key)?.[0];
  if (!status || !can.record || e.repeat) return null;
  return { kind: "status", status };
}

/** The statuses "chỉ test chưa đạt" takes when a run is run again: Failed, Blocked, Retest and
 *  the dự án's own red / amber ones (as the server picks them). */
export function rerunStatuses(defs: { key: string; color: string; builtin: boolean }[] | null | undefined): string[] {
  return ["failed", "blocked", "retest", ...(defs ?? []).filter((d) => !d.builtin && (d.color === "bad" || d.color === "warn")).map((d) => d.key)];
}

/** An exploratory session as the screens read it: every field there. */
export interface LiveSession {
  started_at: string | null;
  elapsed_s: number;
  running: boolean;
  notes: { at: string | null; offset_s: number | null; kind: string; text: string; user_id: number | null; user_name?: string | null }[];
  /** How many of the notes an earlier result already took. */
  taken: number;
}

/**
 * The session of a test as the server sent it, or null when there is none. The server may send
 * null, nothing, or (older builds) a bare `{}`; a session with a field missing is filled in, so
 * no reader has to guard each field.
 */
export function liveSession(raw: unknown): LiveSession | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const s = raw as Record<string, unknown>;
  const notes = Array.isArray(s.notes) ? (s.notes.filter((n) => n && typeof n === "object") as LiveSession["notes"]) : [];
  const started_at = typeof s.started_at === "string" && s.started_at ? s.started_at : null;
  const elapsed_s = typeof s.elapsed_s === "number" && Number.isFinite(s.elapsed_s) ? Math.max(0, s.elapsed_s) : 0;
  if (!started_at && !elapsed_s && !notes.length) return null;
  const taken = typeof s.taken === "number" && s.taken > 0 ? Math.min(Math.floor(s.taken), notes.length) : 0;
  return { started_at, elapsed_s, running: s.running === true && !!started_at, notes, taken };
}
