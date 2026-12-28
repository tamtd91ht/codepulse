/** DocStudio (docs/specs/35): the shapes the API returns and the labels shown for them. */

import type { CaseInfo, CaseRule } from "./docstudioCases";

export type ItemKind = "module" | "function" | "rule";
export type Label = "new" | "changed" | "duplicate" | "conflict" | "gone";
export type Resolution = "keep_old" | "take_new" | "edited";
export type DocKind = "brd" | "srs" | "testcases" | "automation" | "acceptance";

/** docs/specs/35 §12.12: the version of a source an item is word for word. */
export interface Original {
  version: number;
  kind: "text" | "image";
  /** The item's `body` is all of it; else only its beginning. */
  whole: boolean;
  /** docs/specs/38 §6: the lines of the source it is, first and last; all of it when absent. */
  lines?: [number, number];
}

export interface ItemSource {
  name: string;
  where: string;
  version?: number;
  line?: number;
}

export type Priority = "high" | "medium" | "low";
export const RULE_PRIORITY: Record<Priority, string> = { high: "Cao", medium: "Trung bình", low: "Thấp" };

export interface KbItem {
  key: string;
  kind: ItemKind;
  parent: string | null;
  code: string | null;
  title: string;
  body: string;
  source: ItemSource;
  hash: string;
  original?: Original | null;
  /** What the team says of it (docs/specs/38 §9). */
  priority?: Priority;
  order?: string[];
  pos?: number;
}

export interface StudioProject {
  id: number;
  name: string;
  can_use: boolean;
  can_approve: boolean;
  /** docs/specs/21 §18: every DocStudio right held over this dự án (docstudio.generate…). */
  rights?: string[];
  version: number | null;
  item_count: number;
}

/** docs/specs/21 §18: the right each split one was part of, for a server without `rights`. */
const SPLIT_FROM: Record<string, "can_use" | "can_approve"> = {
  "docstudio.generate": "can_use",
  "docstudio.generate_tests": "can_use",
  "docstudio.draft": "can_use",
  "docstudio.doc_delete": "can_use",
  "docstudio.node_add": "can_use",
  "docstudio.node_edit": "can_use",
  "docstudio.node_delete": "can_use",
  "docstudio.source_add": "can_use",
  "docstudio.source_edit": "can_use",
  "docstudio.source_delete": "can_use",
  "docstudio.import_delete": "can_use",
  "docstudio.kb_add": "can_approve",
  "docstudio.kb_edit": "can_approve",
  "docstudio.kb_delete": "can_approve",
  "docstudio.comment_moderate": "can_approve",
  "docstudio.doc_approve": "can_approve",
  "docstudio.rollback": "can_approve",
  "docstudio.push_tests": "can_approve",
  "docstudio.mr": "can_approve",
};

/** Holds the DocStudio right `key` over the dự án: a button shows only then (§18.4). */
export function studioHolds(p: StudioProject, key: string): boolean {
  if (p.rights) return p.rights.includes(key);
  if (key === "docstudio.use") return p.can_use;
  if (key === "docstudio.approve") return p.can_approve;
  const parent = SPLIT_FROM[key];
  return parent ? p[parent] : false;
}

/** The right that writes a document of this kind. */
export const generateRight = (kind: DocKind): string => (kind === "brd" || kind === "srs" || kind === "acceptance" ? "docstudio.generate" : "docstudio.generate_tests");

/** Where the shared rules live in the knowledge (app/docstudio/kb.py COMMON_KEY). */
export const COMMON_KEY = "chung-toan-du-an";

/** What the knowledge holds at a place: its own item when that says something, and all inside. */
export const itemsAt = (items: KbItem[], key: string): KbItem[] =>
  items.filter((i) => i.key.startsWith(`${key}/`) || (i.key === key && Boolean(i.body)));

export interface StudioProjects {
  projects: StudioProject[];
  can_config: boolean;
}

export interface Kb {
  version: number | null;
  created_at: string | null;
  created_by: string | null;
  note: string | null;
  current: number | null;
  items: KbItem[];
}

export interface KbVersion {
  number: number;
  item_count: number;
  note: string | null;
  import_id: number | null;
  rollback_of: number | null;
  created_by: string | null;
  created_at: string;
}

export interface Compare {
  a: number;
  b: number;
  added: number;
  removed: number;
  changed: number;
  changes: { key: string; change: "added" | "removed" | "changed"; before: KbItem | null; after: KbItem | null }[];
}

export interface Proposal extends KbItem {
  id: number;
  label: Label;
  matches: string | null;
  reason: string;
  decision: "approve" | "skip" | null;
  resolution: Resolution | null;
  edited_body: string | null;
  existing: { title: string; body: string; hash: string; original?: Original | null } | null;
  /** docs/specs/38 §6: where it stands in the source, and why it cannot go in as it is. */
  at?: { version: number; lines: [number, number] } | null;
  held?: "whole" | "long" | null;
  /** An item of one line: the pieces it can be cut at. */
  units?: string[] | null;
  /** docs/specs/35 §12.5: its module's package is in the knowledge, or was sent back. */
  stage?: "applied" | "returned" | null;
}

export interface ImportBrief {
  id: number;
  status: string;
  /** Read by a model, or each source put in whole (docs/specs/35 §12). */
  ai: boolean;
  /** Where it was pushed from; absent on an import made before the source library. */
  place: "inbox" | "common" | "node" | null;
  node_id: number | null;
  /** docs/specs/35 §12.5: the modules it holds, and how many are settled. */
  packages: { total: number; applied: number; returned: number };
  summary: string | null;
  sources: { url: string | null; name: string | null; title: string | null; chars: number; error: string | null }[];
  counts: Record<string, number>;
  base_version: number | null;
  applied_version: number | null;
  error: string | null;
  requested_by: string | null;
  requested_at: string;
  submitted_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  running: boolean;
  can_discard: boolean;
}

export interface ImportDetail extends ImportBrief {
  items: Proposal[];
  warnings: string[];
  current_version: number | null;
  can_edit: boolean;
  can_decide: boolean;
  model: string | null;
  cost_usd: number | null;
  /** docs/specs/38 §12: its uploaded documents, each with the documents it is in the library. */
  documents: { source_id: number; name: string; key: string | null; current: boolean; standing: number | null; documents: { id: number; kind: DocKind; title: string; status: string }[] }[];
}

export interface DocComment {
  id: number;
  user: string | null;
  body: string;
  created_at: string;
  edited_at: string | null;
  can_edit: boolean;
  can_delete: boolean;
}

export interface TestStep {
  action: string;
  expected: string;
}

export interface StudioCase {
  id: number;
  title: string;
  category: string;
  priority: string;
  preconditions: string;
  test_data: string;
  steps: TestStep[];
  refs: string[];
}

export interface StudioFile {
  path: string;
  content: string;
  size: number;
}

export interface Target {
  id: number;
  business_project_id: number;
  project_id: number;
  repo: string | null;
  name: string;
  framework: string;
  framework_label: string;
  command: string;
  command_source: "repo" | "shared";
  target_branch: string;
  folder: string;
  usable: boolean;
  blocked: string | null;
}

export interface DocBrief {
  id: number;
  kind: DocKind;
  title: string;
  status: string;
  /** Written by a model, or the template filled from the knowledge. */
  by_ai: boolean;
  /** Of a test case set: one text of steps, or a row a step (docs/specs/35 §12.7). */
  case_form: "text" | "steps" | null;
  scope: string[];
  parent_id: number | null;
  base_version: number | null;
  stale: boolean;
  stale_keys: string[];
  cases: number | null;
  files: number | null;
  error: string | null;
  requested_by: string | null;
  requested_at: string;
  approved_by: string | null;
  approved_at: string | null;
  mr_url: string | null;
  suite_id: number | null;
  running: boolean;
  /** docs/specs/38 §5: the approved document this one is to replace; the one approved in its place. */
  revision_of: number | null;
  replaced_by: number | null;
  /** docs/specs/38 §11: uploaded, not written here. */
  imported: boolean;
}

export interface DocDetail extends DocBrief {
  /** The file an uploaded document is; `newer`: the source has a later one. */
  upload: { version_id: number; source_id: number; number: number; file: string | null; size: number | null; original: boolean; plain: boolean; newer: boolean } | null;
  can_place: boolean;
  body: string | null;
  result: { cases?: StudioCase[]; files?: StudioFile[] } | null;
  warnings: string[];
  refs: Record<string, string>;
  instruction: string | null;
  target: Target | null;
  command_run_id: number | null;
  mr_branch: string | null;
  content_hash: string;
  case_ids: number[];
  comments: DocComment[];
  can_comment: boolean;
  can_edit: boolean;
  can_approve: boolean;
  /** docs/specs/35 §12.3: to the approver, back from them, sent back by them, a new draft. */
  /** docs/specs/35 §12.7: the set goes over the cases it made in Testcase before. */
  can_sync: boolean;
  can_submit: boolean;
  can_withdraw: boolean;
  can_return: boolean;
  can_clone: boolean;
  /** What keeps it from being approved without a reason. */
  blockers: { code: string; text: string }[];
  /** Made, changed or sent by the viewer. */
  own: boolean;
  can_judge: boolean;
  approver: string | null;
  override_note: string | null;
  case_info: Record<string, CaseInfo>;
  rules: CaseRule[];
  scope_rules: string[];
  next_case_id: number;
  cases_max: number;
  can_generate_tests: boolean;
  submitted_by: string | null;
  submitted_at: string | null;
  returned_by: string | null;
  return_note: string | null;
  can_push: boolean;
  can_mr: boolean;
  can_regenerate: boolean;
  can_discard: boolean;
  model: string | null;
  cost_usd: number | null;
}

export interface Template {
  kind: "brd" | "srs" | "testcases" | "acceptance";
  body: string;
  source: "project" | "shared" | "default";
  can_edit: boolean;
}

export interface Repo {
  id: number;
  path: string;
  default_branch: string | null;
  llm_allowed: boolean;
}

export const KIND_LABEL: Record<ItemKind, string> = { module: "Module", function: "Chức năng", rule: "Quy tắc" };

export const LABEL: Record<Label, { text: string; tone: "good" | "info" | "warn" | "bad" }> = {
  new: { text: "Mới", tone: "good" },
  changed: { text: "Thay đổi", tone: "info" },
  duplicate: { text: "Trùng", tone: "warn" },
  conflict: { text: "Mâu thuẫn", tone: "bad" },
  gone: { text: "Bị bỏ", tone: "bad" },
};

export const HELD: Record<"whole" | "long", { pill: string; text: string }> = {
  whole: { pill: "Cả nguồn là một mục", text: "Chưa đưa vào kho được: tách thành từng quy tắc, hoặc đặt lại tên nếu nguồn này đúng là một quy tắc." },
  long: { pill: "Quá dài", text: "Dài hơn 1.500 ký tự nên chưa đưa vào kho được: tách thành nhiều mục." },
};

export const RESOLUTION: Record<Resolution, string> = {
  keep_old: "Giữ bản cũ",
  take_new: "Lấy bản mới",
  edited: "Sửa tay",
};

export const DOC_KIND: Record<DocKind, string> = {
  brd: "BRD",
  srs: "SRS",
  testcases: "Test case",
  automation: "Script automation",
  // docs/specs/35 §12.8
  acceptance: "Biên bản nghiệm thu",
};

export const IMPORT_STATUS: Record<string, { text: string; tone?: "good" | "info" | "warn" | "bad" }> = {
  queued: { text: "Đang chờ", tone: "info" },
  fetching: { text: "Đang đọc nguồn", tone: "info" },
  writing: { text: "AI đang tách mục", tone: "info" },
  ready: { text: "Xem trước", tone: "warn" },
  review: { text: "Chờ duyệt", tone: "warn" },
  applied: { text: "Đã vào kho", tone: "good" },
  failed: { text: "Lỗi", tone: "bad" },
  discarded: { text: "Đã huỷ" },
};

/** A document with a content to read and export, approved or not yet. */
export const DOC_WRITTEN = ["draft", "review", "returned", "approved"];

export const DOC_STATUS: Record<string, { text: string; tone?: "good" | "info" | "warn" | "bad" }> = {
  queued: { text: "Đang chờ", tone: "info" },
  writing: { text: "AI đang viết", tone: "info" },
  running: { text: "Command đang chạy", tone: "info" },
  draft: { text: "Nháp", tone: "warn" },
  review: { text: "Chờ duyệt", tone: "info" },
  returned: { text: "Trả lại", tone: "bad" },
  approved: { text: "Đã duyệt", tone: "good" },
  failed: { text: "Lỗi", tone: "bad" },
  discarded: { text: "Đã bỏ" },
};

export const CATEGORY: Record<string, string> = {
  functional: "Functional",
  negative: "Negative",
  boundary: "Boundary",
  uiux: "UI/UX",
  security: "Security",
  performance: "Performance",
};

export const PRIORITY: Record<string, string> = { critical: "Rất cao", high: "Cao", medium: "Trung bình", low: "Thấp" };

/** `folder`: where such scripts usually are. */
export const FRAMEWORKS: { value: string; label: string; folder: string }[] = [
  { value: "selenium_testng", label: "Java Selenium / TestNG", folder: "src/test/java" },
  { value: "playwright_ts", label: "Playwright TypeScript", folder: "tests/e2e" },
  { value: "appium_wdio", label: "Appium WebdriverIO", folder: "test/specs" },
];

/** Depth of an item in the tree: module 0, function 1, rule 2. */
export const depth = (key: string) => key.split("/").length - 1;

/** Depth-first order (each module, then its functions, each followed by its rules), whatever
 * order the server sent: keys are paths, so comparing them segment by segment is enough. */
export function treeOrder<T extends { key: string }>(items: T[]): T[] {
  return [...items].sort((a, b) => {
    const x = a.key.split("/");
    const y = b.key.split("/");
    for (let i = 0; i < Math.min(x.length, y.length); i++) {
      if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
    }
    return x.length - y.length;
  });
}

/* ---- docs/specs/38 §3: what goes, and what rests on it ---- */

export interface Impact {
  modules: number;
  functions: number;
  rules: number;
  names: string[];
  docs: { id: number; kind: DocKind; title: string; status: string; cases: number }[];
  cases: number;
  /** Of a rollback: items that come back. */
  restored: number;
  /** The version this was worked out on. */
  version: number | null;
}

/** "1 module, 2 chức năng, 18 quy tắc". */
export function impactText(i: Pick<Impact, "modules" | "functions" | "rules">): string {
  const parts = [
    [i.modules, "module"],
    [i.functions, "chức năng"],
    [i.rules, "quy tắc"],
  ] as const;
  return (
    parts
      .filter(([n]) => n > 0)
      .map(([n, what]) => `${n} ${what}`)
      .join(", ") || "Không mục nào"
  );
}

export const LARGE = 10;
/** A place with things inside, something approved, or many at once: typed before it goes. */
export function isLarge(i: Impact): boolean {
  const total = i.modules + i.functions + i.rules;
  return total >= LARGE || (i.modules + i.functions > 0 && total > 1) || i.docs.some((d) => d.status === "approved");
}

/** The path of a deletion the person confirmed: the server refuses one that does not say so. */
export const confirmed = (path: string) => `${path}${path.includes("?") ? "&" : "?"}confirm=true`;
