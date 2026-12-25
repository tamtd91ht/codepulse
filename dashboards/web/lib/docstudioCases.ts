/** The test cases of a set as they are written and reviewed (docs/specs/38 §5). Pure. */

import type { StudioCase } from "./docstudio";

export interface CaseNote {
  id: number;
  step: number | null;
  text: string;
  by: string | null;
  at: string;
  done: boolean;
}
/** What the server says of a case: how far from the model's words, and what the review said. */
export interface CaseInfo {
  /** Of its words, sent back with a verdict on them. */
  digest: string;
  added: boolean;
  edited: boolean;
  verdict: "pass" | "fix" | "drop" | null;
  /** Changed since the verdict. */
  again: boolean;
  notes: CaseNote[];
}
export interface CaseRule {
  key: string;
  code: string | null;
  title: string;
  place: string | null;
}

// The same words app/docstudio/gate.py counts.
const OPEN = /<\s*cần bổ sung\s*:?\s*([^<>]*)>/giu;

export interface OpenQuestion {
  /** title, preconditions, test_data, or steps.<n>.action | expected */
  field: string;
  where: string;
  /** Its place among those of the field. */
  nth: number;
  text: string;
}

const fieldsOf = (c: StudioCase): { field: string; where: string; text: string }[] => [
  { field: "title", where: "Tiêu đề", text: c.title },
  { field: "preconditions", where: "Tiền điều kiện", text: c.preconditions },
  { field: "test_data", where: "Dữ liệu test", text: c.test_data },
  ...c.steps.flatMap((s, i) => [
    { field: `steps.${i}.action`, where: `Bước ${i + 1}`, text: s.action },
    { field: `steps.${i}.expected`, where: `Kết quả bước ${i + 1}`, text: s.expected },
  ]),
];

export const questionsOf = (c: StudioCase): OpenQuestion[] =>
  fieldsOf(c).flatMap(({ field, where, text }) =>
    [...(text ?? "").matchAll(OPEN)].map((m, nth) => ({ field, where, nth, text: m[1].trim() || "chưa ghi rõ" })),
  );

export interface Difference {
  where: string;
  was: string;
  now: string;
}
/** What a proposal changes, field by field; everything it holds for a new case. */
export function differences(old: StudioCase | null, made: StudioCase, name: (rule: string) => string): Difference[] {
  const lines = (c: StudioCase | null) =>
    new Map(
      !c
        ? []
        : [
            ...fieldsOf(c).map((f) => [f.where, f.text ?? ""] as const),
            ["Loại", c.category] as const,
            ["Ưu tiên", c.priority] as const,
            ["Quy tắc", c.refs.map(name).join(", ")] as const,
          ],
    );
  const [was, now] = [lines(old), lines(made)];
  return [...new Set([...now.keys(), ...was.keys()])]
    .map((where) => ({ where, was: was.get(where) ?? "", now: now.get(where) ?? "" }))
    .filter((l) => l.was !== l.now);
}

/** The answer in the place of what was asked. */
export function answered(c: StudioCase, q: OpenQuestion, answer: string): StudioCase {
  let n = -1;
  const put = (text: string) => text.replace(OPEN, (whole) => (++n === q.nth ? answer.trim() : whole));
  const [name, at, part] = q.field.split(".");
  if (name !== "steps") return { ...c, [name]: put(String(c[name as "title"])) };
  return { ...c, steps: c.steps.map((s, i) => (i === Number(at) ? { ...s, [part]: put(s[part as "action"]) } : s)) };
}

/** The steps the server keeps: an empty row is none. */
export const stepsOf = (c: StudioCase) => c.steps.filter((s) => s.action.trim() || s.expected.trim());
export const incomplete = (c: StudioCase) => !stepsOf(c).length || stepsOf(c).some((s) => !s.expected.trim());
export const openNotes = (i?: CaseInfo) => (i?.notes ?? []).filter((n) => !n.done).length;
/** The writer has something to do about it. */
export const toFix = (i?: CaseInfo) => Boolean(i && ((!i.again && (i.verdict === "fix" || i.verdict === "drop")) || openNotes(i)));
/** Why it cannot be kept as it is; null when it can. */
export function unfit(c: StudioCase): string | null {
  if (!c.title.trim()) return "chưa có tiêu đề";
  if (!c.refs.length) return "chưa gắn quy tắc";
  const at = c.steps.findIndex((s) => s.expected.trim() && !s.action.trim());
  return at < 0 ? null : `bước ${at + 1} chưa có thao tác`;
}

export interface CaseFilter {
  text: string;
  category: string;
  priority: string;
  rule: string;
  flag: "" | "questions" | "incomplete" | "fix" | "edited";
}
export const NO_FILTER: CaseFilter = { text: "", category: "", priority: "", rule: "", flag: "" };
export const filtering = (f: CaseFilter) => Object.values(f).some(Boolean);

const plain = (s: string) => s.normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/gi, "d").toLowerCase();

export function shownCases(cases: StudioCase[], info: Record<string, CaseInfo>, f: CaseFilter): StudioCase[] {
  const wanted = plain(f.text.trim());
  return cases.filter((c) => {
    const i = info[c.id];
    return (
      (!f.category || c.category === f.category) &&
      (!f.priority || c.priority === f.priority) &&
      (!f.rule || c.refs.includes(f.rule)) &&
      (f.flag !== "questions" || questionsOf(c).length > 0) &&
      (f.flag !== "incomplete" || incomplete(c)) &&
      (f.flag !== "fix" || toFix(i)) &&
      (f.flag !== "edited" || Boolean(i?.edited || i?.added)) &&
      (!wanted || plain(`TC-${c.id} ${fieldsOf(c).map((x) => x.text).join(" ")}`).includes(wanted))
    );
  });
}

const RANK = ["critical", "high", "medium", "low"];
export type CaseOrder = "own" | "priority" | "category";
export const ordered = (cases: StudioCase[], by: CaseOrder): StudioCase[] =>
  by === "own"
    ? cases
    : [...cases].sort((a, b) => (by === "priority" ? RANK.indexOf(a.priority) - RANK.indexOf(b.priority) : a.category.localeCompare(b.category)));

const tally = (values: string[]) => {
  const out: Record<string, number> = {};
  for (const v of values) out[v] = (out[v] ?? 0) + 1;
  return out;
};

export function statsOf(cases: StudioCase[], scopeRules: string[]) {
  const tested = new Set(cases.flatMap((c) => c.refs));
  const left = scopeRules.filter((k) => !tested.has(k));
  return {
    category: tally(cases.map((c) => c.category)),
    priority: tally(cases.map((c) => c.priority)),
    questions: cases.reduce((n, c) => n + questionsOf(c).length, 0),
    incomplete: cases.filter(incomplete).length,
    left,
    covered: scopeRules.length - left.length,
  };
}

/** `item` to where `to` is; before it when it comes from below, after it from above. */
export function moved<T>(list: T[], from: number, to: number): T[] {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return list;
  const out = [...list];
  out.splice(to, 0, ...out.splice(from, 1));
  return out;
}

/** After the case `after` (at the end without one). */
export function inserted(cases: StudioCase[], made: StudioCase, after?: number): StudioCase[] {
  const at = cases.findIndex((c) => c.id === after);
  return at < 0 ? [...cases, made] : [...cases.slice(0, at + 1), made, ...cases.slice(at + 1)];
}

export const blank = (id: number, refs: string[]): StudioCase => ({
  id,
  title: "",
  category: "functional",
  priority: "medium",
  preconditions: "",
  test_data: "",
  steps: [{ action: "", expected: "" }],
  refs,
});
