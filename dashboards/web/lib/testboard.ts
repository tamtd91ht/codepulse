/* The three-pane Testcase tab (docs/specs/30b): the tree of a dự án, the result of a case read
 * from its tests, where a case came from, the order and the columns of the list, and what of the
 * view is kept in the URL. No imports that need a browser: tests/testboard.test.mjs reads it. */

/** The result of a case: that of a test of a run (30b §5). */
export interface CaseResultRef {
  status: string;
  test_id: number;
  test_key: string | null;
  run_id: number;
  run_key: string | null;
  run_name: string;
  tested_at: string | null;
}

export interface TreeSection {
  id: number;
  parent_id: number | null;
  name: string;
  depth: number;
  path: string;
  /** Cases directly inside. */
  cases: number;
  /** With every section below. */
  total: number;
  /** {result: cases}, with those below. */
  tally: Record<string, number>;
}

export interface TreeSuite {
  id: number;
  name: string;
  home: boolean;
  archived: boolean;
  total: number;
  /** Cases in no section. */
  loose: number;
  tally: Record<string, number>;
  sections: TreeSection[];
}

export interface TcTree {
  suites: TreeSuite[];
  total: number;
  tally: Record<string, number>;
  /** Archived cases of the dự án. */
  archived: number;
  docstudio: number;
  run_id: number | null;
  can_edit: boolean;
}

export type CaseOrigin = "docstudio" | "import" | "ai" | "manual";
export const ORIGINS: CaseOrigin[] = ["docstudio", "import", "ai", "manual"];
export const ORIGIN_LABEL: Record<CaseOrigin, string> = { docstudio: "DocStudio", import: "Import", ai: "AI", manual: "Tạo tay" };

export type CaseSort = "section" | "priority" | "code";
export const SORTS: CaseSort[] = ["section", "priority", "code"];
export const SORT_LABEL: Record<CaseSort, string> = { section: "Section", priority: "Ưu tiên", code: "Mã" };

/** The order of a progress bar (BRD R13): what passed first, what was not run last. */
export const BAR_ORDER = ["passed", "retest", "blocked", "failed", "skipped"];

export interface Part {
  key: string;
  n: number;
  pct: number;
}

/** The parts of a progress bar from a tally: the built-in results in BAR_ORDER, then the custom
 *  ones, then "untested". Empty parts are left out; percentages are of the whole. */
export function barParts(tally: Record<string, number> | null | undefined): Part[] {
  const all = Object.entries(tally ?? {}).filter(([, n]) => n > 0);
  const total = all.reduce((sum, [, n]) => sum + n, 0);
  if (!total) return [];
  const rank = (key: string) => (key === "untested" ? 1_000 : BAR_ORDER.includes(key) ? BAR_ORDER.indexOf(key) : 100);
  return all
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([key, n]) => ({ key, n, pct: (n / total) * 100 }));
}

/** {result: cases} of the cases shown. In one run, a case with no test in it is in no tally. */
export function tallyOf(cases: { result?: { status: string } | null }[], inRun: boolean): Record<string, number> {
  const out: Record<string, number> = {};
  for (const c of cases) {
    const key = c.result?.status ?? (inRun ? null : "untested");
    if (key) out[key] = (out[key] ?? 0) + 1;
  }
  return out;
}

/** "Tiến độ" and "Tỉ lệ đạt" are two numbers (30b): what was run of the whole, and what passed of
 *  the whole. `done`: the results that count as run (Retest and Untested do not). */
export function rates(tally: Record<string, number> | null | undefined, done: (key: string) => boolean = (k) => k !== "untested" && k !== "retest") {
  const all = Object.entries(tally ?? {});
  const total = all.reduce((sum, [, n]) => sum + n, 0);
  if (!total) return { total: 0, done: 0, passed: 0 };
  const ran = all.filter(([k]) => done(k)).reduce((sum, [, n]) => sum + n, 0);
  return { total, done: Math.round((ran / total) * 100), passed: Math.round(((tally?.passed ?? 0) / total) * 100) };
}

/** The case after (or before) `current` in the order shown; the last one stays (BRD R11). */
export function neighbour(ids: number[], current: number | null, step: 1 | -1): number | null {
  if (!ids.length) return null;
  const at = current === null ? -1 : ids.indexOf(current);
  if (at < 0) return ids[0];
  const next = at + step;
  return next < 0 || next >= ids.length ? ids[at] : ids[next];
}

/* ---- columns ---- */

export type ColumnKey = "result" | "labels" | "type" | "priority" | "assignee" | "status" | "estimate" | "refs" | "jira" | "kind" | "updated";

export interface ColumnDef {
  key: ColumnKey;
  label: string;
  /** Shown until the user says otherwise. */
  on: boolean;
  /** Hidden first when the detail pane leaves little room: a higher number goes first. */
  drop: number;
}

/** Mã and Tiêu đề are always there; these can be shown, hidden and put in another order. */
export const COLUMNS: ColumnDef[] = [
  { key: "result", label: "Kết quả", on: true, drop: 0 },
  { key: "labels", label: "Nhãn", on: true, drop: 3 },
  { key: "type", label: "Type", on: true, drop: 5 },
  { key: "priority", label: "Ưu tiên", on: true, drop: 4 },
  { key: "assignee", label: "Người được giao", on: false, drop: 6 },
  { key: "status", label: "Trạng thái", on: false, drop: 7 },
  { key: "estimate", label: "Ước tính", on: false, drop: 9 },
  { key: "refs", label: "Tham chiếu", on: false, drop: 8 },
  { key: "jira", label: "Jira", on: false, drop: 10 },
  { key: "kind", label: "Cách chạy", on: false, drop: 11 },
  { key: "updated", label: "Cập nhật", on: false, drop: 12 },
];

/** The columns shown, in order, from what was kept ("result,labels,…"); unknown keys are dropped
 *  and nothing kept means the defaults. */
export function readColumns(raw: string | null | undefined): ColumnKey[] {
  if (raw === null || raw === undefined) return COLUMNS.filter((c) => c.on).map((c) => c.key);
  const known = new Set(COLUMNS.map((c) => c.key));
  const out: ColumnKey[] = [];
  for (const part of raw.split(",")) {
    const key = part.trim() as ColumnKey;
    if (known.has(key) && !out.includes(key)) out.push(key);
  }
  return out;
}

/** Every column for the chooser: the shown ones in their order, then the rest. */
export function orderedColumns(shown: ColumnKey[]): ColumnDef[] {
  const by = new Map(COLUMNS.map((c) => [c.key, c]));
  return [...shown.map((k) => by.get(k)).filter((c): c is ColumnDef => !!c), ...COLUMNS.filter((c) => !shown.includes(c.key))];
}

/** The columns that fit: with the detail pane open, those dropped first go until `room` remain. */
export function fitColumns(shown: ColumnKey[], room: number): ColumnKey[] {
  if (shown.length <= room) return shown;
  const by = new Map(COLUMNS.map((c) => [c.key, c.drop]));
  const keep = new Set([...shown].sort((a, b) => (by.get(a) ?? 0) - (by.get(b) ?? 0)).slice(0, Math.max(room, 0)));
  return shown.filter((k) => keep.has(k));
}

/* ---- what of the view is in the URL ---- */

export interface BoardWhere {
  section: number | null;
  /** The case whose detail is open. */
  open: number | null;
  /** The run the results are read from; null: the result each case last had. */
  run: number | null;
  sort: CaseSort;
  archived: boolean;
  q: string;
  type: string;
  priority: string;
  status: string;
  kind: string;
  milestone_id: string;
  tag: string;
  origin: string;
  result: string;
  assigned_to: string;
  problem: boolean;
}

export const NO_WHERE: BoardWhere = {
  section: null,
  open: null,
  run: null,
  sort: "section",
  archived: false,
  q: "",
  type: "",
  priority: "",
  status: "",
  kind: "",
  milestone_id: "",
  tag: "",
  origin: "",
  result: "",
  assigned_to: "",
  problem: false,
};

const TEXT_KEYS = ["q", "type", "priority", "status", "kind", "milestone_id", "tag", "origin", "result", "assigned_to"] as const;
export type FilterKey = (typeof TEXT_KEYS)[number] | "problem";
/** URL names: short, and none of them the page's own (project, suite, tab, run, plan). */
const NAMES: Record<string, string> = { section: "section", open: "case", run: "ctx", sort: "sort", archived: "archived", problem: "problem" };

const whole = (raw: string | null): number | null => (raw && /^[1-9]\d{0,11}$/.test(raw) ? Number(raw) : null);

export function readWhere(search: string): BoardWhere {
  const p = new URLSearchParams(search);
  const out: BoardWhere = { ...NO_WHERE };
  out.section = whole(p.get(NAMES.section));
  out.open = whole(p.get(NAMES.open));
  out.run = whole(p.get(NAMES.run));
  const sort = p.get(NAMES.sort);
  if (sort && (SORTS as string[]).includes(sort)) out.sort = sort as CaseSort;
  out.archived = p.get(NAMES.archived) === "1";
  out.problem = p.get(NAMES.problem) === "1";
  for (const key of TEXT_KEYS) out[key] = (p.get(`f_${key}`) ?? "").slice(0, 200);
  return out;
}

/** `search` with the view written into it: what is at its default is left out, and the params
 *  of the page itself are kept as they are. */
export function writeWhere(search: string, where: BoardWhere): string {
  const p = new URLSearchParams(search);
  const put = (name: string, value: string | null) => {
    if (value) p.set(name, value);
    else p.delete(name);
  };
  put(NAMES.section, where.section ? String(where.section) : null);
  put(NAMES.open, where.open ? String(where.open) : null);
  put(NAMES.run, where.run ? String(where.run) : null);
  put(NAMES.sort, where.sort === "section" ? null : where.sort);
  put(NAMES.archived, where.archived ? "1" : null);
  put(NAMES.problem, where.problem ? "1" : null);
  for (const key of TEXT_KEYS) put(`f_${key}`, where[key].trim() || null);
  return p.toString();
}

/** The filters that are on, for the chips: [key, value]. */
export function activeFilters(where: BoardWhere): [FilterKey, string][] {
  const out: [FilterKey, string][] = [];
  for (const key of TEXT_KEYS) if (where[key].trim()) out.push([key, where[key]]);
  if (where.problem) out.push(["problem", "1"]);
  return out;
}

export function clearFilters(where: BoardWhere): BoardWhere {
  const out = { ...where, problem: false };
  for (const key of TEXT_KEYS) out[key] = "";
  return out;
}

/** The query of GET /testcases for this view. */
export function listQuery(projectId: number, suiteId: number | null, where: BoardWhere, limit: number): string {
  const p = new URLSearchParams({ business_project_id: String(projectId), limit: String(limit) });
  if (suiteId) p.set("suite_id", String(suiteId));
  if (suiteId && where.section) p.set("section_id", String(where.section));
  for (const key of TEXT_KEYS) if (where[key].trim()) p.set(key, where[key].trim());
  if (where.problem) p.set("problem", "true");
  if (where.archived) p.set("archived", "true");
  if (where.run) p.set("run_id", String(where.run));
  p.set("sort", where.sort);
  return p.toString();
}
