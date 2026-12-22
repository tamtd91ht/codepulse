/** docs/specs/21 §18.6: the "project" scope ("Dự án mình quản lý") reaches only the dự án one
 * manages. What it is worth to people who manage none, in words, for the screens that grant. */

type Right = { label: string; scopes: string[]; project_only?: boolean };

const RANK: Record<string, number> = { own: 1, team: 2, project: 3, all: 4, flag: 4 };

export const PROJECT_SCOPE_FIX =
  "Muốn họ dùng được ở mọi dự án họ xem được: chọn Tất cả. Chỉ ở một dự án: dùng bộ quyền riêng của dự án đó (Quản trị dự án).";

const some = (items: string[], sep: string, rest: string) =>
  `${items.slice(0, 5).join(sep)}${items.length > 5 ? ` và ${items.length - 5} ${rest}` : ""}`;

/** The widest scope of each right over several sets of items, as the server merges them. */
export function widest(items: { permission: string; scope: string }[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const { permission, scope } of items) if (scope && (RANK[scope] ?? 0) > (RANK[out[permission]] ?? 0)) out[permission] = scope;
  return out;
}

/** What is left of a right at "project" for someone who manages no dự án, by the scopes it has. */
function reach(right: Right | undefined): string {
  const scopes = right?.scopes ?? [];
  if (right?.project_only ?? scopes[0] === "project") return "chưa có hiệu lực";
  if (scopes[0] !== "own") return "chỉ tới việc của người trong team họ lead (không lead ai thì chưa có hiệu lực)";
  return scopes.includes("team") ? "chỉ tới việc của chính họ và của người trong team họ lead" : "chỉ tới việc của chính họ";
}

/** The rights `keys`, held at "project", for `idle` (people who manage no dự án): one sentence
 * for each thing they are still worth. Empty: nothing to say. */
export function projectScopeNotes(keys: string[], byKey: Record<string, Right>, idle: string[]): string[] {
  if (!keys.length || !idle.length) return [];
  const who = `${some(idle, ", ", "người khác")} (không quản lý dự án nào)`;
  const groups = new Map<string, string[]>();
  for (const k of keys) {
    const left = reach(byKey[k]);
    groups.set(left, [...(groups.get(left) ?? []), byKey[k]?.label ?? k]);
  }
  return [...groups].map(
    ([left, labels]) =>
      `${labels.length} quyền ở phạm vi Dự án mình quản lý, với ${who}, ${left}: ${some(labels, "; ", "quyền khác")}.`,
  );
}
