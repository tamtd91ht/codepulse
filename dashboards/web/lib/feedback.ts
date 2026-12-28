import { api } from "./api";

export { linkProblem, linkProblems, questionsOf, splitLinks } from "./feedbackText";

/* Phản ánh & Đề xuất (docs/specs/32): shapes of app/api/routers/feedback.py and small helpers. */

export type FeedbackKind = "bug" | "feature" | "improvement" | "question";
export type FeedbackStatus = "new" | "accepted" | "planned" | "done" | "rejected";
export type FeedbackPriority = "p1" | "p2" | "p3";
export type AnalysisStatus = "queued" | "analyzing" | "ready" | "failed";

export interface FeedbackPerson {
  id: number;
  name: string;
  avatar_url: string | null;
  teams: string[];
}

export interface FeedbackOption {
  key: string;
  label: string;
}

export interface FeedbackMeta {
  areas: FeedbackOption[];
  kinds: FeedbackOption[];
  statuses: FeedbackOption[];
  priorities: FeedbackOption[];
  suggested_area: string;
  can_manage: boolean;
  per_day: number;
  title_max: number;
  body_max: number;
  /** Attached files (docs/specs/32 §11): how many per report, how big, which extensions. */
  links_max: number;
  files_max: number;
  file_max_mb: number;
  file_types: string[];
}

export interface FeedbackFile {
  id: number;
  name: string;
  size: number;
  content_type: string;
  /** A picture: shown in the page with ?inline=1. */
  image: boolean;
  url: string;
  can_delete: boolean;
}

export interface FeedbackRow {
  id: number;
  title: string;
  kind: FeedbackKind;
  area: string;
  feature: string;
  priority: FeedbackPriority | null;
  status: FeedbackStatus;
  analysis_status: AnalysisStatus;
  summary: string | null;
  duplicates: number[];
  author: FeedbackPerson | null;
  created_at: string;
  exported: number;
  path: string;
  /** Queued or running and not given up as stale (the lists poll on it). */
  analysing: boolean;
  /** How many documents / pictures are attached. */
  files: number;
}

export interface FeedbackResult {
  problem?: string;
  proposal?: string;
  acceptance?: string[];
  tags?: string[];
  duplicates?: number[];
  questions?: string[];
}

export interface FeedbackAnswer {
  question: string;
  answer: string;
  by: string | null;
  at: string;
}

export type RelationKind = "related" | "duplicate" | "from";

export interface FeedbackRelation {
  id: number;
  kind: RelationKind;
  /** The other report is the one that says it. */
  reverse: boolean;
  other: number;
  title: string;
  status: FeedbackStatus;
}

export const RELATION_LABEL: Record<RelationKind, string> = {
  related: "Liên quan",
  duplicate: "Trùng với",
  from: "Phát sinh từ",
};

export function relationText(r: Pick<FeedbackRelation, "kind" | "reverse">): string {
  if (!r.reverse || r.kind === "related") return RELATION_LABEL[r.kind];
  return r.kind === "duplicate" ? "Được báo trùng bởi" : "Sinh ra";
}

export interface FeedbackDetail extends FeedbackRow {
  raw_title: string;
  /** The analysed title, or the one a manager gave; null: the author's own shows. */
  ai_title: string | null;
  body: string;
  page_url: string | null;
  author_kind: FeedbackKind;
  author_area: string;
  analysis_md: string | null;
  result: FeedbackResult | null;
  triage_note: string | null;
  error: string | null;

  can_edit: boolean;
  /** The author while new, or feedback.delete. */
  can_delete: boolean;
  can_manage: boolean;
  /** The author, while new and under the cap. */
  can_attach: boolean;
  attachments: FeedbackFile[];
  can_answer: boolean;
  /** A finished report: its author or a manager may open it again. */
  can_reopen: boolean;
  links: string[];
  answers: FeedbackAnswer[];
  done_version: string | null;
  accepted_by: string | null;
  /** Managers only. */
  relations: FeedbackRelation[];
  triaged_by: FeedbackPerson | null;
  triaged_at: string | null;
  exported_at: string | null;
}

export interface FeedbackTreeFeature {
  name: string;
  count: number;
  open: number;
}

export interface FeedbackTreeArea {
  key: string;
  label: string;
  count: number;
  open: number;
  features: FeedbackTreeFeature[];
}

export interface FeedbackBoard {
  items: FeedbackRow[];
  tree: FeedbackTreeArea[];
  truncated: boolean;
}

export interface FeedbackExportRow {
  id: number;
  title: string;
  note: string | null;
  items: number;
  item_ids: number[];
  created_by: FeedbackPerson | null;
  created_at: string;
  /** Attachments that go along: the download is a .zip then. */
  files: number;
}

export interface FeedbackStatusResult {
  changed: number[];
  unchanged: number[];
}

/** Key of the export history: the board's list and a report's "đã export" pill share it. */
export const EXPORTS_KEY = "/feedback/exports";
export const STATUS_MAX = 500; // app/api/routers/feedback.py STATUS_MAX

/** Move one or many reports to a status (feedback.manage). */
export const setFeedbackStatus = (ids: number[], status: FeedbackStatus, note?: string, done?: { version: string; acceptedBy: string }) =>
  api.post<FeedbackStatusResult>("/feedback/status", {
    item_ids: ids,
    status,
    note: note?.trim() || null,
    ...(done ? { done_version: done.version.trim(), accepted_by: done.acceptedBy.trim() } : {}),
  });

/** Revalidate the open report views (keys `/feedback/<id>`), e.g. after an export or a bulk move. */
export const isItemKey = (key: unknown) => typeof key === "string" && /^\/feedback\/\d+$/.test(key);

export const KIND_LABEL: Record<FeedbackKind, string> = {
  bug: "Lỗi",
  feature: "Đề xuất tính năng",
  improvement: "Cải tiến",
  question: "Câu hỏi",
};

export const KIND_ICON: Record<FeedbackKind, "alertCircle" | "sparkle" | "trendUp" | "info"> = {
  bug: "alertCircle",
  feature: "sparkle",
  improvement: "trendUp",
  question: "info",
};

export const STATUS_LABEL: Record<FeedbackStatus, string> = {
  new: "Mới",
  accepted: "Đã nhận",
  planned: "Đã lên kế hoạch",
  done: "Đã xong",
  rejected: "Từ chối",
};

export const STATUS_TONE: Record<FeedbackStatus, "info" | "primary" | "warn" | "good" | "bad" | undefined> = {
  new: undefined,
  accepted: "info",
  planned: "primary",
  done: "good",
  rejected: "bad",
};

export const PRIORITY_TONE: Record<FeedbackPriority, "bad" | "warn" | undefined> = {
  p1: "bad",
  p2: "warn",
  p3: undefined,
};

export const OPEN_STATUSES: FeedbackStatus[] = ["new", "accepted", "planned"];

export const isAnalysing = (row: { analysing: boolean }) => row.analysing;

/** A tree node: an area, or one feature of it. */
export type TreeNode = { area: string; feature?: string } | null;

export function inNode(row: FeedbackRow, node: TreeNode): boolean {
  if (!node) return true;
  return row.area === node.area && (node.feature === undefined || row.feature === node.feature);
}

export const exportUrl = (id: number) => `/api/v1/feedback/exports/${id}/download`;
export const itemMdUrl = (id: number) => `/api/v1/feedback/${id}/markdown`;

/** Start the download of a same-origin file (the session cookie goes with it). */
export function download(url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Why this file cannot be attached (kind or size), or null. The server checks the content too. */
export function fileProblem(meta: FeedbackMeta, file: { name: string; size: number }): string | null {
  const dot = file.name.lastIndexOf(".");
  const ext = dot < 0 ? "" : file.name.slice(dot).toLowerCase();
  if (!meta.file_types.includes(ext)) return `${file.name}: chỉ nhận ${meta.file_types.join(", ")}`;
  if (file.size > meta.file_max_mb * 1024 * 1024) return `${file.name}: lớn hơn ${meta.file_max_mb} MB`;
  if (file.size === 0) return `${file.name}: file rỗng`;
  return null;
}

export const uploadFeedbackFile = (itemId: number, file: File, name = file.name) =>
  api.postRaw<FeedbackFile>(`/feedback/${itemId}/attachments?filename=${encodeURIComponent(name)}`, file);

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
