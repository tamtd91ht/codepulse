/** DocStudio's source library (docs/specs/35 §10): shapes of the API, labels, small rules. */

export type SourceType = "doc" | "mockup" | "ui" | "code" | "web" | "image";
export type SourceStatus = "new" | "working" | "review" | "in_kb" | "unreadable";
export type Place = "inbox" | "common" | "node";

export interface Counts {
  total: number;
  pending: number;
  /** Of those pending, what "Đưa vào kho" would send (unreadable ones are not). */
  ready: number;
  working: number;
  review: number;
}

export interface TreeNode {
  id: number;
  parent_id: number | null;
  kind: "module" | "function";
  name: string;
  key: string;
  in_kb: boolean;
  counts: Counts;
}

export interface SourceTree {
  inbox: Counts;
  common: Counts;
  nodes: TreeNode[];
  figma: boolean;
}

export interface SourceMeta {
  url?: string;
  env?: Env;
  file?: string;
  mime?: string;
  size?: number;
  pasted?: boolean;
  project_id?: number;
  repo?: string;
  ref?: string;
  commit?: string;
  path?: string;
  file_count?: number;
  files?: string[];
}

export interface Suggestion {
  status: "queued" | "ready" | "failed" | "skipped";
  place?: Place;
  node_id?: number | null;
  module?: string | null;
  function?: string | null;
  reason?: string;
}

export interface StudioSource {
  id: number;
  place: Place;
  node_id: number | null;
  type: SourceType;
  name: string;
  note: string | null;
  status: SourceStatus;
  error: string | null;
  version_id: number;
  number: number;
  meta: SourceMeta;
  chars: number;
  import_id: number | null;
  kb_version: number | null;
  watch: boolean;
  changed_at: string | null;
  suggestion: Suggestion | null;
  created_by: string | null;
  created_at: string;
}

export interface SourceVersion {
  id: number;
  number: number;
  state: "queued" | "ready" | "failed";
  meta: SourceMeta;
  chars: number;
  error: string | null;
  import_id: number | null;
  kb_version: number | null;
  created_by: string | null;
  created_at: string;
  text?: string | null;
}

export interface SourceDetail extends StudioSource {
  versions: SourceVersion[];
}

export type Env = "dev" | "staging" | "production";
export const ENV: Record<Env, string> = { dev: "Dev", staging: "Staging", production: "Production" };

export const SOURCE_TYPES: SourceType[] = ["doc", "mockup", "ui", "code", "web", "image"];
export const TYPE_LABEL: Record<SourceType, string> = {
  doc: "Tài liệu",
  mockup: "Mockup",
  ui: "Trang UI",
  code: "Code",
  web: "Trang web",
  image: "Ảnh",
};
export const TYPE_HINT: Record<SourceType, string> = {
  doc: "File docx, pdf, xlsx, md, txt (tối đa 10 MB) hoặc văn bản dán.",
  mockup: "Ảnh thiết kế, file HTML hoặc link Figma.",
  ui: "Ảnh chụp trang đang chạy, kèm link và môi trường. Hệ thống không tự mở trang này.",
  code: "Một thư mục hoặc file trong repo của dự án (tối đa 40 file). Chỉ lưu vị trí, không lưu code.",
  web: "Trang công khai, wiki, Google Docs / Sheets đã chia sẻ, file tài liệu trên GitLab.",
  image: "Ảnh PNG, JPEG, WebP, GIF (tối đa 5 MB). Dán bằng Ctrl+V được.",
};

export const STATUS: Record<SourceStatus, { text: string; tone?: "good" | "bad" | "warn" | "info" }> = {
  new: { text: "Chưa vào kho" },
  working: { text: "Đang xử lý", tone: "info" },
  review: { text: "Chờ duyệt", tone: "warn" },
  in_kb: { text: "Đã vào kho", tone: "good" },
  unreadable: { text: "Không đọc được", tone: "bad" },
};

export const statusText = (s: Pick<StudioSource, "status" | "kb_version">) =>
  s.status === "in_kb" && s.kb_version ? `Đã vào kho (v${s.kb_version})` : STATUS[s.status].text;

/** Neither moved, replaced nor deleted while it is read or waits for approval. */
export const locked = (s: Pick<StudioSource, "status">) => s.status === "working" || s.status === "review";

/** Whether something is still going on, so the screen looks again soon. */
export const unsettled = (list?: StudioSource[]) =>
  Boolean(list?.some((s) => s.status === "working" || s.suggestion?.status === "queued"));

/** Sources read again from where they are; a file or pasted text is replaced instead. */
export const rereadable = (s: Pick<StudioSource, "type" | "meta">) =>
  s.type === "code" || s.type === "web" || (s.type === "mockup" && Boolean(s.meta.url));

/** The names of a place, for a title: "Tài khoản › Đăng nhập". */
export function placeName(place: Place, nodeId: number | null, nodes: TreeNode[]): string {
  if (place === "inbox") return "Chưa phân loại";
  if (place === "common") return "Chung toàn dự án";
  const node = nodes.find((n) => n.id === nodeId);
  if (!node) return "—";
  const parent = nodes.find((n) => n.id === node.parent_id);
  return parent ? `${parent.name} › ${node.name}` : node.name;
}

/** Where the AI would put a source, in words; null when it has nothing to say. */
export function suggestionText(s: Suggestion | null, nodes: TreeNode[]): string | null {
  if (!s || s.status !== "ready") return null;
  if (s.place === "common") return "Chung toàn dự án";
  if (s.node_id) return nodes.some((n) => n.id === s.node_id) ? placeName("node", s.node_id, nodes) : null;
  if (!s.module) return null;
  return `${s.function ? `${s.module} › ${s.function}` : s.module} (tạo mới)`;
}

/** The body of POST /sources/{id}/move that takes a suggestion. */
export function acceptBody(s: Suggestion): Record<string, unknown> {
  if (s.place === "common") return { place: "common" };
  if (s.node_id) return { place: "node", node_id: s.node_id };
  return { place: "node", module: s.module, function: s.function || null };
}

/** The type a dropped or pasted file is, for the type chosen: null when it does not go there. */
export function fits(type: SourceType, file: { name: string; type: string }): boolean {
  const image = file.type.startsWith("image/");
  if (type === "ui" || type === "image") return image;
  if (type === "mockup") return image || /\.html?$/i.test(file.name);
  return type === "doc" && !image;
}
