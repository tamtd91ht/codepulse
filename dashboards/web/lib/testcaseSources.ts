/** What an AI test case is written from (docs/specs/30 §16): shapes and the sums the form shows. */

export interface StudioDoc {
  id: number;
  kind: "brd" | "srs";
  title: string;
  status: "draft" | "approved";
  stale: boolean;
  chars: number;
  updated_at: string | null;
}

export interface StudioItem {
  key: string;
  kind: "module" | "function";
  title: string;
  chars: number;
}

export interface StudioSources {
  allowed: boolean;
  source_chars: number;
  docs: StudioDoc[];
  version: number | null;
  items: StudioItem[];
}

export interface DocSection {
  path: string;
  title: string;
  chars: number;
}

export interface CaseSource {
  id: number;
  kind: "biz_doc" | "kb" | "document";
  title: string | null;
  href: string | null;
  sections: string[];
  state: "same" | "changed" | "removed";
  needs_check: boolean;
  /** The source as shown, sent back with "Đã rà soát". */
  seen: string;
  certain: boolean;
  checked_at: string | null;
  checked_by: { id: number; name: string } | null;
}

/** The DocStudio part of what is being asked. */
export interface StudioPicks {
  docs: Record<number, string[]>;
  scope: string[];
}

export const NO_PICKS: StudioPicks = { docs: {}, scope: [] };

/** Each document is a source; the chosen part of the knowledge is one, whatever its size. */
export const picksCount = (p: StudioPicks): number => Object.keys(p.docs).length + (p.scope.length ? 1 : 0);

/** Without accents or case, as the server searches. */
export const fold = (text: string): string =>
  text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase();

const inside = (key: string, scope: string[]) => scope.some((s) => key.startsWith(`${s}/`));

/** Tick or untick an item: a module stands for everything under it, so its functions go. */
export function toggleScope(scope: string[], key: string, on: boolean): string[] {
  if (!on) return scope.filter((s) => s !== key);
  return [...scope.filter((s) => s !== key && !s.startsWith(`${key}/`)), key];
}

export const coveredByParent = inside;

/** Characters of the chosen scope. */
export const scopeChars = (items: StudioItem[], scope: string[]): number =>
  items.filter((i) => scope.includes(i.key)).reduce((n, i) => n + i.chars, 0);

export const SOURCE_KIND_LABEL: Record<CaseSource["kind"], string> = {
  biz_doc: "DocStudio",
  kb: "Kho nghiệp vụ",
  document: "Tài liệu dự án",
};
