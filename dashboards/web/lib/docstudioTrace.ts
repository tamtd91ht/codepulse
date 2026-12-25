/** The traceability matrix and the overview (docs/specs/38 §7), counted by the server from the
 * same rows. The filters here are those of app/docstudio/trace.py SHOWS, so a file exported holds
 * the rows on screen. */

import type { DocKind, ItemKind } from "./docstudio";

export interface TraceCell {
  id: number;
  title: string;
  status: string;
  stale: boolean;
  cases: number | null;
}

export type TraceColumn = "brd" | "srs" | "testcases" | "automation";
export const TRACE_COLUMNS: TraceColumn[] = ["brd", "srs", "testcases", "automation"];

export type TraceRow = Record<TraceColumn, TraceCell[]> & {
  key: string;
  kind: ItemKind;
  code: string | null;
  title: string;
  /** Test cases of the sets on this item or anything inside it, each once. */
  cases: number;
  rules: number;
  covered: number;
  ac: number;
  ac_covered: number;
  /** Cases of the Testcase module; null when the reader may not see them. */
  linked: number | null;
  results: Record<string, number>;
  bugs: string[];
};

export interface Trace {
  rows: TraceRow[];
  rules: number;
  covered: number;
  stale_docs: number;
  /** Results the dự án added to the usual ones. */
  statuses: Record<string, string>;
}

export interface TraceItem {
  cases: { doc_id: number; doc: string; id: number; title: string; incomplete: boolean }[];
  linked:
    | { id: number; key: string; title: string; suite_id: number; suite: string; status: string; run_id: number | null; run: string | null; bugs: string[] }[]
    | null;
}

export type TraceShow = "all" | "gaps" | "gaps_ac" | "no_brd" | "no_srs" | "no_testcases" | "stale" | "bugs";
export interface TraceFilter {
  show: TraceShow;
  module: string;
  kind: ItemKind | "";
  q: string;
}
export const NO_TRACE_FILTER: TraceFilter = { show: "all", module: "", kind: "", q: "" };

const untested = (r: TraceRow) => r.kind === "rule" && !r.covered;
/** The shared rules of a module or of the dự án are in no function (app/docstudio/kb.py in_tree). */
const shared = (key: string) => key.split("/")[0] === "chung-toan-du-an" || key.split("/")[1] === "chung";
const without = (column: TraceColumn) => (r: TraceRow) => r.kind === "function" && !shared(r.key) && r[column].length === 0;
export const TRACE_SHOWS: Record<TraceShow, { text: string; fits: (r: TraceRow) => boolean }> = {
  all: { text: "Tất cả mục", fits: () => true },
  gaps: { text: "Quy tắc chưa có test case", fits: untested },
  gaps_ac: { text: "AC chưa có test case", fits: (r) => untested(r) && (r.code ?? "").toUpperCase().startsWith("AC") },
  no_brd: { text: "Chức năng chưa có BRD", fits: without("brd") },
  no_srs: { text: "Chức năng chưa có SRS", fits: without("srs") },
  no_testcases: { text: "Chức năng chưa có test case", fits: without("testcases") },
  stale: { text: "Có tài liệu cần sinh lại", fits: (r) => TRACE_COLUMNS.some((c) => r[c].some((d) => d.stale)) },
  bugs: { text: "Có test case lỗi hoặc bug đang mở", fits: (r) => r.bugs.length > 0 || Boolean(r.results.failed) },
};

export function traceRows(rows: TraceRow[], f: TraceFilter): TraceRow[] {
  const words = f.q.trim().toLowerCase();
  return rows.filter(
    (r) =>
      TRACE_SHOWS[f.show].fits(r) &&
      (!f.module || r.key === f.module || r.key.startsWith(`${f.module}/`)) &&
      (!f.kind || r.kind === f.kind) &&
      `${r.code ?? ""} ${r.title}`.toLowerCase().includes(words),
  );
}

export function traceQuery(f: TraceFilter, format: "xlsx" | "csv"): string {
  const said = new URLSearchParams({ format });
  for (const [k, v] of Object.entries(f)) if (v && v !== "all") said.set(k, v);
  return said.toString();
}

/** Where "Sinh" starts from an empty cell: a rule is written about in its function. */
export const makeFrom = (r: Pick<TraceRow, "key" | "kind">): string =>
  r.kind === "rule" && r.key.includes("/") ? r.key.slice(0, r.key.lastIndexOf("/")) : r.key;

export const share = (part: number, all: number): number | null => (all ? Math.floor((part * 100) / all) : null);

export interface Waiting {
  kind: "doc" | "import" | "changeset" | "returned" | "question";
  id: number;
  what: "doc" | "import" | "changeset";
  project_id: number;
  project: string;
  title: string;
  who: string | null;
  at: string | null;
  note: string | null;
}

export interface Overview {
  version: number | null;
  totals: Record<TraceShow | "rules" | "covered" | "ac" | "ac_covered" | "functions", number>;
  stale: number[];
  questions: number;
  question_docs: number[];
  incomplete: number;
  incomplete_docs: number[];
  modules: { key: string; title: string }[];
  people: { id: number; name: string }[];
  activity: { at: string; who: string | null; action: string; title: string; doc_id: number | null; import_id: number | null; changeset_id: number | null }[];
}

/** Where a number or a line of the overview leads. */
export type Goto =
  | { to: "doc" | "import" | "changeset"; id: number; project: number }
  | { to: "docs"; ids: number[]; label: string }
  | { to: "trace"; filter: Partial<TraceFilter> }
  | { to: "make"; kind: DocKind; key: string };
