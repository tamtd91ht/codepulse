/** A person's change set of the knowledge (docs/specs/38 §4) and choosing rows of its tree. */

import type { ItemKind, KbItem } from "@/lib/docstudio";

export interface Step {
  before: KbItem | null;
  after: KbItem | null;
}
export interface ChangesetBrief {
  id: number;
  status: "open" | "review" | "returned" | "applied" | "discarded";
  author: string | null;
  mine: boolean;
  rev: number;
  summary: string;
  count: number;
  removed: number;
  note: string | null;
  submitted_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  applied_version: number | null;
  can_decide: boolean;
  can_undo: boolean;
}
export interface Changeset extends ChangesetBrief {
  steps: Step[];
  conflicts: string[];
  conflict_keys: string[];
  key: string | null;
}

export type Mark = "added" | "changed" | "ordered" | "moved" | "removed";
export const MARK: Record<Mark, { text: string; tone: "good" | "info" | "bad" }> = {
  added: { text: "Mới", tone: "good" },
  changed: { text: "Đã sửa", tone: "info" },
  ordered: { text: "Đổi thứ tự", tone: "info" },
  moved: { text: "Đã chuyển", tone: "info" },
  removed: { text: "Sẽ xoá", tone: "bad" },
};

export function markOf({ before, after }: Step): Mark {
  if (!before) return "added";
  if (!after) return "removed";
  if (before.parent !== after.parent) return "moved";
  return before.hash === after.hash && before.code === after.code && before.priority === after.priority ? "ordered" : "changed";
}

export interface Row {
  item: KbItem;
  mark?: Mark;
  /** Not in the change set itself: comes with what is inside. */
  stub?: boolean;
}

export const COMMON = "chung-toan-du-an";
/** Of the whole dự án: that place and all inside it. */
export const isCommon = (key: string) => key === COMMON || key.startsWith(`${COMMON}/`);

const placeOf = (key: string): KbItem => ({
  key,
  kind: (key.includes("/") ? "function" : "module") as ItemKind,
  parent: key.includes("/") ? key.slice(0, key.lastIndexOf("/")) : null,
  code: null,
  title: key === COMMON ? "Chung toàn dự án" : key.endsWith("/chung") ? "Chung" : key.slice(key.lastIndexOf("/") + 1),
  body: "",
  source: { name: "", where: "" },
  hash: "",
});

/** The knowledge with the changes in it; what goes stays in sight, marked, until it is approved. */
export function rowsOf(items: KbItem[], steps: Step[]): Row[] {
  const rows = new Map<string, Row>(items.map((item) => [item.key, { item }]));
  for (const s of steps) {
    if (!s.before) continue;
    if (s.after) rows.delete(s.before.key);
    else rows.set(s.before.key, { item: s.before, mark: "removed" });
  }
  for (const s of steps) if (s.after) rows.set(s.after.key, { item: s.after, mark: markOf(s) });
  // A rule added where nothing was yet: its places are made when it is approved, shown already.
  for (const { item } of [...rows.values()])
    for (const key of parents(item.key)) if (!rows.has(key)) rows.set(key, { item: placeOf(key), mark: "added", stub: true });
  const first = new Map<string, number>();
  for (const { item } of rows.values()) {
    if (item.pos !== undefined) first.set(item.key, item.pos);
    item.order?.forEach((part, n) => first.set(`${item.key}/${part}`, n));
  }
  return [...rows.values()].sort((a, b) => inTree(a.item.key, b.item.key, first));
}

/** Each place followed by what is in it, as the team ordered it. */
function inTree(a: string, b: string, first: Map<string, number>): number {
  const x = a.split("/");
  const y = b.split("/");
  const n = x.findIndex((part, i) => part !== y[i]);
  if (n < 0) return x.length - y.length;
  if (n >= y.length) return 1;
  const [p, q] = [x, y].map((parts) => first.get(parts.slice(0, n + 1).join("/")) ?? Infinity);
  return p !== q ? (p < q ? -1 : 1) : x[n].localeCompare(y[n], "en", { numeric: true }); // R2 before R10
}

/** What is directly in the place of `key`, with `key` put `by` places further or right where `at`
 * is; null when that changes nothing. */
export function reordered(rows: Row[], key: string, to: { by: number } | { at: string }): string[] | null {
  const parent = rows.find((r) => r.item.key === key)?.item.parent ?? null;
  const all = rows.filter((r) => (r.item.parent ?? null) === parent && r.mark !== "removed" && !r.stub).map((r) => r.item.key);
  const from = all.indexOf(key);
  const goal = "by" in to ? from + to.by : all.indexOf(to.at);
  if (from < 0 || goal < 0 || goal >= all.length || goal === from) return null;
  all.splice(goal, 0, ...all.splice(from, 1));
  return all;
}

/** What a row and everything inside it is called by. */
export const inside = (key: string, keys: Iterable<string>): string[] => [...keys].filter((k) => k === key || k.startsWith(`${key}/`));

const parents = (key: string): string[] => {
  const parts = key.split("/");
  return parts.slice(1).map((_, n) => parts.slice(0, n + 1).join("/"));
};

/** A place is chosen with all inside it; leaving one thing out leaves its place out too. */
export function toggleRows(picked: ReadonlySet<string>, targets: string[], on: boolean, all: string[]): ReadonlySet<string> {
  const next = new Set(picked);
  for (const key of targets) {
    for (const k of inside(key, all)) {
      if (on) next.add(k);
      else next.delete(k);
    }
    if (!on) for (const p of parents(key)) next.delete(p);
  }
  return next;
}

/** From the last row ticked to this one, as Shift does. */
export function rangeOf(shown: string[], from: string | null, to: string): string[] {
  const a = from === null ? -1 : shown.indexOf(from);
  const b = shown.indexOf(to);
  if (a < 0 || b < 0) return [to];
  return shown.slice(Math.min(a, b), Math.max(a, b) + 1);
}

/** Of the chosen, those not inside another chosen one: what is sent. */
export const topmost = (picked: ReadonlySet<string>): string[] => [...picked].filter((k) => !parents(k).some((p) => picked.has(p)));

const plain = (s: string) =>
  s
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/đ/gi, "d")
    .toLowerCase();

export interface Filters {
  q: string;
  kind: "" | KbItem["kind"] | "ac";
  source: string;
  changed: boolean;
}
/** What a search looks in, folded once a row. */
export const searchText = ({ item }: Row) => plain(`${item.code ?? ""} ${item.title} ${item.body} ${item.key}`);

/** `only`: keys to stay among (rules without a test case, what the last version changed). */
export function filterRows(rows: Row[], texts: string[], f: Filters, only: ReadonlySet<string> | null = null): Row[] {
  const q = plain(f.q.trim());
  return rows.filter(
    ({ item, mark }, n) => (!f.kind || (f.kind === "ac" ? /^ac/i.test(item.code ?? "") : item.kind === f.kind)) && (!only || only.has(item.key)) && (!f.source || item.source.name === f.source) && (!f.changed || mark) && (!q || texts[n].includes(q)),
  );
}
