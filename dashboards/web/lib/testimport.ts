/**
 * The four-step import of test cases (docs/specs/30b §11): what the server reads and says of a
 * sheet, the mapping kept as a .json by column names (BRD R18), and what locks the Import button.
 */

export interface ReadSheet {
  name: string;
  header_row: number;
  mapping: Record<string, number>;
  rows: string[][];
  total: number;
  left_out?: number[];
  encoding?: string | null;
  delimiter?: string | null;
}

export interface ReadFile {
  title: string;
  source_url: string | null;
  sheets: ReadSheet[];
  fields: Record<string, string>;
  max_rows?: number;
  max_bytes?: number;
}

export type ImportAction = "new" | "update" | "same" | "skip" | "error";
export type Duplicates = "update" | "skip" | "create";
export type Shape = "steps" | "text";

export interface PreviewRow {
  row: number;
  title: string;
  section: string;
  action: ImportAction;
  errors: string[];
  key: string | null;
  steps: number;
  type: string | null;
  priority: string | null;
}

export interface Preview {
  rows: PreviewRow[];
  counts: Record<ImportAction, number>;
  new_sections: string[];
  dropped_steps: number;
  unknown: Record<string, string[]>;
  can_approve: boolean;
  suite: string;
}

export interface ImportDone {
  suite_id: number;
  name: string;
  created: number;
  updated: number;
  unchanged: number;
  skipped: number;
  sections: number;
  op_id: number | null;
  case_ids: number[];
}

export const ENCODINGS: [string, string][] = [
  ["utf-8", "UTF-8 (có hoặc không có BOM)"],
  ["utf-16", "UTF-16"],
  ["cp1258", "Windows-1258 (tiếng Việt)"],
  ["cp1252", "Windows-1252"],
  ["latin-1", "Latin-1"],
];
export const DELIMITERS: [string, string][] = [
  [",", "Dấu phẩy ( , )"],
  [";", "Chấm phẩy ( ; )"],
  ["\t", "Tab"],
  ["|", "Gạch đứng ( | )"],
];
export const DUPLICATES: [Duplicates, string][] = [
  ["update", "Cập nhật ca đang có (giữ mã và lịch sử)"],
  ["skip", "Bỏ qua ca trùng"],
  ["create", "Vẫn tạo ca mới"],
];
export const ACTION_LABEL: Record<ImportAction, string> = {
  new: "Mới",
  update: "Cập nhật",
  same: "Giữ nguyên",
  skip: "Bỏ qua",
  error: "Lỗi",
};

/** The label of a row of the preview: "Trùng C12 – cập nhật", "Mới (dù trùng C12)"… (BRD 7.5). */
export function actionText(row: PreviewRow): string {
  if (row.action === "error") return row.errors.join("; ") || "Lỗi";
  if (!row.key) return ACTION_LABEL[row.action];
  if (row.action === "new") return `Mới (dù trùng ${row.key})`;
  if (row.action === "update") return `Trùng ${row.key} – cập nhật`;
  if (row.action === "skip") return `Trùng ${row.key} – bỏ qua`;
  return `Trùng ${row.key} – giữ nguyên`;
}

/** The shape a sheet is written in: a column of steps a row means "steps". */
export function shapeOf(mapping: Record<string, number>): Shape {
  return "step_content" in mapping ? "steps" : "text";
}

/** field of each column (the inverse of the server's mapping). */
export function byColumn(mapping: Record<string, number>): Record<number, string> {
  const out: Record<number, string> = {};
  for (const [field, i] of Object.entries(mapping)) out[i] = field;
  return out;
}

/** Give column `index` the field `field` ("" = not used); a field is one column's only. */
export function assign(mapping: Record<string, number>, index: number, field: string): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [f, i] of Object.entries(mapping)) if (i !== index && f !== field) out[f] = i;
  if (field) out[field] = index;
  return out;
}

/** Columns with a header that are neither matched nor knowingly left out: shown as "chưa ghép". */
export function unmatched(header: string[], mapping: Record<string, number>, leftOut: number[]): number[] {
  const used = new Set(Object.values(mapping));
  const known = new Set(leftOut);
  return header.map((cell, i) => (cell.trim() && !used.has(i) && !known.has(i) ? i : -1)).filter((i) => i >= 0);
}

/* ---- the mapping kept as a file ---- */

export interface MappingFile {
  codepulse: "testcase-import";
  version: 1;
  shape: Shape;
  duplicates: Duplicates;
  /** "" = by the sheet's Section column. */
  target: string;
  /** field -> the header of its column. */
  columns: Record<string, string>;
  words: Record<string, Record<string, string>>;
}

const norm = (text: string) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/gi, "d").replace(/\s+/g, " ").trim().toLowerCase();

export function toMappingFile(
  header: string[],
  mapping: Record<string, number>,
  more: { shape: Shape; duplicates: Duplicates; target: string; words: Record<string, Record<string, string>> },
): MappingFile {
  const columns: Record<string, string> = {};
  for (const [field, i] of Object.entries(mapping)) if (header[i]?.trim()) columns[field] = header[i].trim();
  return { codepulse: "testcase-import", version: 1, ...more, columns };
}

/** A saved mapping read back; null: not one of ours. */
export function parseMappingFile(text: string): MappingFile | null {
  try {
    const got = JSON.parse(text) as Partial<MappingFile>;
    if (got?.codepulse !== "testcase-import" || typeof got.columns !== "object" || !got.columns) return null;
    const columns: Record<string, string> = {};
    for (const [k, v] of Object.entries(got.columns)) if (typeof v === "string") columns[k] = v;
    const words: Record<string, Record<string, string>> = {};
    for (const kind of ["priority", "type"]) {
      const of = (got.words as Record<string, unknown> | undefined)?.[kind];
      if (of && typeof of === "object") words[kind] = Object.fromEntries(Object.entries(of as Record<string, unknown>).filter(([, v]) => typeof v === "string")) as Record<string, string>;
    }
    return {
      codepulse: "testcase-import",
      version: 1,
      shape: got.shape === "text" ? "text" : "steps",
      duplicates: got.duplicates === "skip" || got.duplicates === "create" ? got.duplicates : "update",
      target: typeof got.target === "string" ? got.target : "",
      columns,
      words,
    };
  } catch {
    return null;
  }
}

/**
 * The saved columns laid over what was found for this file, by the names of its columns (not
 * their places): a saved column the file does not have keeps what was found (BRD 7.5 AC14).
 */
export function applyMappingFile(saved: MappingFile, header: string[], found: Record<string, number>, fields: string[]): Record<string, number> {
  const at = new Map(header.map((cell, i) => [norm(cell), i] as const).filter(([name]) => name));
  let out = { ...found };
  for (const [field, name] of Object.entries(saved.columns)) {
    const i = at.get(norm(name));
    if (i !== undefined && fields.includes(field)) out = assign(out, i, field);
  }
  return out;
}

/* ---- step 4 ---- */

/** Why Import is locked, or null (BRD R17): a ticked case in error, or nothing valid ticked. */
export function locked(rows: PreviewRow[], skipped: ReadonlySet<number>): string | null {
  const ticked = rows.filter((r) => !skipped.has(r.row));
  const bad = ticked.filter((r) => r.action === "error").length;
  if (bad) return `Còn ${bad} ca lỗi đang được chọn: bỏ chọn các ca đó, hoặc quay lại sửa cách ghép cột.`;
  if (!ticked.some((r) => r.action === "new" || r.action === "update" || r.action === "same")) return "Chưa có ca hợp lệ nào được chọn.";
  return null;
}

/** What the ticked rows come to. */
export function tally(rows: PreviewRow[], skipped: ReadonlySet<number>): Record<ImportAction, number> {
  const out: Record<ImportAction, number> = { new: 0, update: 0, same: 0, skip: 0, error: 0 };
  for (const r of rows) if (!skipped.has(r.row)) out[r.action] += 1;
  return out;
}

const cell = (text: string) => {
  const safe = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
};

/** The report of an import as a .csv (UTF-8 with a BOM): every row and what became of it. */
export function reportCsv(rows: PreviewRow[], skipped: ReadonlySet<number>): string {
  const lines = [["Dòng", "Tiêu đề", "Section", "Kết quả", "Ca trùng", "Ghi chú"]];
  for (const r of rows) {
    const left = skipped.has(r.row);
    lines.push([String(r.row), r.title, r.section, left ? "Không import (bỏ chọn)" : ACTION_LABEL[r.action], r.key ?? "", r.errors.join("; ")]);
  }
  return `\ufeff${lines.map((l) => l.map(cell).join(",")).join("\r\n")}\r\n`;
}
