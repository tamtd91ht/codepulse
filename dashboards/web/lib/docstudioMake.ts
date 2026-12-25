/** What "Sinh tài liệu" asks for, what it will cover, and finding a document again
 * (docs/specs/38 §10). Pure: no request here. */

import type { DocBrief, KbItem } from "./docstudio";

export type Technique = "equivalence" | "boundary" | "decision" | "state";
export type CaseType = "functional" | "negative" | "boundary" | "uiux" | "security" | "performance";
export interface CaseOptions {
  techniques: Technique[];
  types: CaseType[];
  per_rule: number;
  language: "vi" | "en";
}
export const TECHNIQUES: { value: Technique; label: string }[] = [
  { value: "equivalence", label: "Phân vùng tương đương" },
  { value: "boundary", label: "Giá trị biên" },
  { value: "decision", label: "Bảng quyết định" },
  { value: "state", label: "Chuyển trạng thái" },
];
export const CASE_TYPES: { value: CaseType; label: string }[] = [
  { value: "functional", label: "Functional" },
  { value: "negative", label: "Negative" },
  { value: "boundary", label: "Boundary" },
  { value: "uiux", label: "UI/UX" },
  { value: "security", label: "Security" },
  { value: "performance", label: "Performance" },
];
/** Of one set (app/docstudio/ai.py MAX_CASES). */
export const CASES_MAX = 80;
/** A rule with less text than this says too little to write a test case from. */
const THIN = 15;

/** The test case template of a dự án (app/docstudio/templates.py CASE_DEFAULT). */
export interface CaseTemplate {
  prefix: string;
  categories: CaseType[];
  priorities: string[];
  columns: string[];
  guide: string;
}
export const CASE_COLUMNS: { value: string; label: string }[] = [
  { value: "id", label: "Mã" },
  { value: "title", label: "Tiêu đề" },
  { value: "category", label: "Loại" },
  { value: "priority", label: "Ưu tiên" },
  { value: "preconditions", label: "Tiền điều kiện" },
  { value: "test_data", label: "Dữ liệu test" },
  { value: "steps", label: "Bước" },
  { value: "expected", label: "Kết quả mong đợi" },
  { value: "refs", label: "Rx / AC" },
];
export function readCaseTemplate(body: string): CaseTemplate | null {
  try {
    const raw = JSON.parse(body) as CaseTemplate;
    return Array.isArray(raw.categories) && Array.isArray(raw.columns) && Array.isArray(raw.priorities) ? raw : null;
  } catch {
    return null;
  }
}

/** Two places of the tree of which one holds the other. */
const meets = (a: string, b: string) => a === b || a.startsWith(`${b}/`) || b.startsWith(`${a}/`);

export interface Estimate {
  rules: number;
  criteria: number;
  thin: KbItem[];
  /** The most rules one document has to cover: a set holds CASES_MAX. */
  widest: number;
}
/** The rules a choice covers. `scopes`: the keys of each document to be made. */
export function estimate(items: KbItem[], scopes: string[][]): Estimate {
  const under = (keys: string[]) => items.filter((i) => i.kind === "rule" && keys.some((k) => i.key === k || i.key.startsWith(`${k}/`)));
  const all = under(scopes.flat());
  const criteria = all.filter((i) => /^AC/i.test(i.code ?? "")).length;
  return {
    rules: all.length - criteria,
    criteria,
    thin: all.filter((i) => !i.original && i.body.trim().length < THIN),
    widest: Math.max(0, ...scopes.map((s) => under(s).length)),
  };
}

export interface DocFind {
  text: string;
  kind: string;
  place: string;
  person: string;
  stale: boolean;
}
export const NO_FIND: DocFind = { text: "", kind: "", place: "", person: "", stale: false };
const plain = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/gi, "d").toLowerCase();

/** A document without a scope is of the whole knowledge: it is found at every place. */
export function found(d: DocBrief, by: DocFind): boolean {
  const text = plain(by.text.trim());
  return (
    (!text || plain(d.title).includes(text) || `#${d.id}` === text || String(d.id) === text) &&
    (!by.kind || d.kind === by.kind) &&
    (!by.place || (d.scope.length === 0 && !d.imported) || d.scope.some((s) => meets(s, by.place))) &&
    (!by.person || d.requested_by === by.person) &&
    (!by.stale || d.stale)
  );
}
