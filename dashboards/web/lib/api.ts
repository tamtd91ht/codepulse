import useSWR, { type SWRResponse } from "swr";

import type { KnowledgeEdit, KnowledgeEditAction, KnowledgeResponse, KnowledgeStats, KnowledgeVersion, KnowledgeVersionRow, Me } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit, redirectOn401 = true): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    credentials: "same-origin",
    // A FormData body sets its own multipart Content-Type (with the boundary).
    headers: init?.body instanceof FormData ? { ...init?.headers } : { "Content-Type": "application/json", ...init?.headers },
  });
  if (response.status === 401 && redirectOn401 && typeof window !== "undefined") {
    window.location.href = "/login";
  }
  if (!response.ok) {
    let detail: unknown = response.statusText;
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(response.status, typeof detail === "string" ? detail : describeDetail(detail));
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** Pydantic's 422 body is a list of {loc, msg}; show "field: message" instead of raw JSON. */
function describeDetail(detail: unknown): string {
  if (Array.isArray(detail) && detail.every((d) => d && typeof d === "object" && "msg" in d)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = (d.loc ?? []).filter((p) => p !== "body").join(".");
        return field ? `${field}: ${d.msg}` : String(d.msg);
      })
      .join("; ");
  }
  return JSON.stringify(detail);
}

export const api = {
  /** `init`: an AbortSignal for a read the reader may stop. */
  get: <T>(path: string, init?: RequestInit) => request<T>(path, init),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PATCH", body: JSON.stringify(body) }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  /** PUT a file's raw bytes as the body (an avatar upload): same errors and 401 redirect. */
  putRaw: <T>(path: string, body: Blob) =>
    request<T>(path, { method: "PUT", body, headers: { "Content-Type": body.type || "application/octet-stream" } }),
  /** POST a file's raw bytes as the body (rule files, project documents). */
  postRaw: <T>(path: string, body: Blob, contentType = "application/octet-stream") =>
    request<T>(path, { method: "POST", body, headers: { "Content-Type": contentType } }),
  /** POST a multipart form (a file with its fields). */
  postForm: <T>(path: string, body: FormData) => request<T>(path, { method: "POST", body }),
};

/**
 * GET with caching; pass null to skip (e.g. while a dependency is loading).
 * `redirect: false` keeps a signed-out visitor on public pages instead of sending them to /login.
 */
export function useApi<T>(
  path: string | null,
  {
    redirect = true,
    keepPreviousData = false,
    refreshInterval = 0,
    fixed = false,
  }: {
    redirect?: boolean;
    keepPreviousData?: boolean;
    /** ms between polls; a function decides from the latest data (0 = no polling). */
    refreshInterval?: number | ((latest?: T) => number);
    /** What is at `path` never changes: asked for once. */
    fixed?: boolean;
  } = {},
): SWRResponse<T, ApiError> {
  return useSWR<T, ApiError>(path, (p: string) => request<T>(p, undefined, redirect), {
    ...(fixed ? { revalidateOnFocus: false, revalidateOnReconnect: false, revalidateIfStale: false } : {}),
    keepPreviousData,
    refreshInterval,
    // A 4xx is an answer (not allowed, not found), not a transient failure: do not retry it.
    shouldRetryOnError: (err: ApiError) => !err.status || err.status >= 500,
  });
}

/* ---- review knowledge (docs/specs/19 §3.5) ---- */

/** Where a repo's knowledge lives; the hook paths and the write calls share it. */
export const knowledgePath = (projectId: number | string) => `/projects/${projectId}/knowledge`;

export const knowledgeApi = {
  get: (projectId: number | string) => api.get<KnowledgeResponse>(knowledgePath(projectId)),
  versions: (projectId: number | string) => api.get<KnowledgeVersionRow[]>(`${knowledgePath(projectId)}/versions`),
  version: (projectId: number | string, version: number) =>
    api.get<KnowledgeVersion>(`${knowledgePath(projectId)}/versions/${version}`),
  /** 202 {job_id}; 409 while a build is already running. */
  refresh: (projectId: number | string) => api.post<{ job_id: string }>(`${knowledgePath(projectId)}/refresh`),
  approve: (projectId: number | string) => api.post<KnowledgeVersion>(`${knowledgePath(projectId)}/approve`),
  addEdit: (projectId: number | string, body: { item_id: string; action: KnowledgeEditAction; payload: KnowledgeEdit["payload"] }) =>
    api.post<KnowledgeEdit>(`${knowledgePath(projectId)}/edits`, body),
  removeEdit: (projectId: number | string, editId: number) => api.delete<void>(`${knowledgePath(projectId)}/edits/${editId}`),
  /** Per-rule counters over the last `days` days (docs/specs/19 §5); the hook path is `knowledgeStatsPath`. */
  stats: (projectId: number | string, days: 30 | 90 = 30) => api.get<KnowledgeStats>(knowledgeStatsPath(projectId, days)),
};

export const knowledgeStatsPath = (projectId: number | string, days: 30 | 90 = 30) => `${knowledgePath(projectId)}/stats?days=${days}`;

/** Holds permission `key` at any scope (docs/specs/21); an admin holds every one. Buttons on a
 * specific person's work still need the server's answer: the scope decides there. */
export function can(me: Me | undefined, key: string): boolean {
  if (!me) return false;
  if (me.is_admin || Boolean(me.permissions && key in me.permissions)) return true;
  // docs/specs/21 §13: held in some dự án through its own sets (the server checks the dự án).
  return Object.values(me.project_permissions ?? {}).some((keys) => keys.includes(key));
}

/** Holds `key` over dự án `bpId`: across the system (any scope; the server decides the rest) or
 * through that dự án's own sets (docs/specs/21 §13). */
export function canIn(me: Me | undefined, key: string, bpId: number): boolean {
  if (!me) return false;
  if (me.is_admin || Boolean(me.permissions && key in me.permissions)) return true;
  return Boolean(me.project_permissions?.[String(bpId)]?.includes(key));
}

/** `canIn` for the signed-in person (docs/specs/21 §14: export buttons and the like). True
 * until /auth/me answers, so a button does not flash away; the server decides anyway. */
export function useCanIn(key: string, bpId: number | null | undefined): boolean {
  const { data: me } = useApi<Me>("/auth/me");
  if (!me) return true;
  return bpId == null ? can(me, key) : canIn(me, key, bpId);
}

const SCOPE_RANK: Record<string, number> = { own: 1, team: 2, project: 3, all: 4, flag: 4 };

/** docs/specs/21 §14: granting `p` at `scope` is confirmed as sensitive (some rights only from
 * "team" up: one's own reviews or hours are not someone else's data). */
export function sensitiveAt(
  p: { sensitive: boolean; sensitive_from?: string | null } | undefined,
  scope: string | undefined,
): boolean {
  if (!p?.sensitive) return false;
  if (!p.sensitive_from || !scope) return true;
  return (SCOPE_RANK[scope] ?? 0) >= (SCOPE_RANK[p.sensitive_from] ?? 0);
}

/** docs/specs/21 §10: the dự án `me` sets up (null: every one, admin.projects). */
export function setupProjects(me: Me | undefined): number[] | null {
  if (!me) return [];
  if (me.is_admin || can(me, "admin.projects")) return null;
  return me.setup_projects ?? [];
}

/** May set up dự án `id`: add repos, configure them, the .claude repo, rule files, review rules. */
export function canSetupProject(me: Me | undefined, id: number): boolean {
  const mine = setupProjects(me);
  return mine === null ? !!me : mine.includes(id);
}

/** Manager ("manage" grant) of at least one dự án: sees everyone in it (people, reviews, closings, disputes). */
export function managesAnyProject(me: Me | undefined): boolean {
  return !!me && (me.is_admin || Object.values(me.projects ?? {}).includes("manage"));
}

/** Who may rebuild, approve and hand-edit a repo's knowledge (docs/specs/21: knowledge.edit,
 * across the system or through dự án `bpId`'s own sets). */
export function canEditKnowledge(me: Me | undefined, bpId: number | null | undefined): boolean {
  if (!me) return false;
  // A repo outside any dự án: only a system-wide holder (no dự án's sets reach it).
  if (bpId == null) return me.is_admin || Boolean(me.permissions && "knowledge.edit" in me.permissions);
  return canIn(me, "knowledge.edit", bpId);
}

/** The scope `key` is held at across the system: "flag", "all", "project", "team", "own"; "all"
 * for an admin; "project" when only held through some dự án's own sets (docs/specs/21 §13);
 * null when not held at all. */
export function scopeOf(me: Me | undefined, key: string): string | null {
  if (!me) return null;
  if (me.is_admin) return "all";
  const scope = me.permissions?.[key];
  if (scope) return scope;
  return Object.values(me.project_permissions ?? {}).some((keys) => keys.includes(key)) ? "project" : null;
}

/** Holds `key` over other people's data (a scope wider than "own", or through a dự án's sets). */
export function canBeyondOwn(me: Me | undefined, key: string): boolean {
  const scope = scopeOf(me, key);
  return scope !== null && scope !== "own";
}

/** The Admin page's tabs, in display order (app/admin/page.tsx). */
export type AdminTab =
  | "gitlab"
  | "repos"
  | "criteria"
  | "people"
  | "permissions"
  | "jira"
  | "telegram"
  | "webhooks"
  | "llm"
  | "commands"
  | "system"
  | "data";

/** Which Admin tab each catalog right opens (docs/specs/21 §5); an admin sees every tab. */
export function adminTabs(me: Me | undefined): AdminTab[] {
  if (!me) return [];
  const has = (key: string) => can(me, key);
  const allowed: Record<AdminTab, boolean> = {
    gitlab: has("admin.connections"),
    repos: has("admin.projects"),
    // Bộ tiêu chí (docs/specs/22 §5): who manages sets, or assigns them to a dự án.
    criteria: has("criteria.manage") || has("criteria.assign"),
    people: has("admin.people"),
    permissions: has("admin.permissions"),
    // Jira (docs/specs/27 §12): the same screen as DPI › Jira.
    jira: has("jira.admin"),
    telegram: has("admin.notifications"),
    webhooks: has("admin.notifications"),
    llm: has("admin.llm") || has("admin.review_settings"),
    // Only while COMMAND_RUNS_ENABLED is on (/auth/me command_runs).
    commands: has("admin.commands") && !!me.command_runs,
    system: has("admin.system"),
    data: has("admin.purge"),
  };
  return (Object.keys(allowed) as AdminTab[]).filter((k) => allowed[k]);
}

/** Poll every 5 s while the worker is building, otherwise not at all. */
export function knowledgePoll(latest?: KnowledgeResponse): number {
  return latest?.building ? 5000 : 0;
}

export function qs(params: Record<string, string | number | null | undefined>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== null && v !== undefined && v !== "");
  return entries.length ? `?${new URLSearchParams(entries.map(([k, v]) => [k, String(v)]))}` : "";
}

/**
 * What a dashboard count is about: a dự án, one of its repos, a team or a person, the period it
 * was found in. `counted`: team and person numbers, which leave out false positives and count a
 * member's findings in the team they were in that day (status=counted on /findings).
 */
export interface BoardScope {
  project?: { id: number; name: string } | null;
  repo?: { id: number; path: string };
  team?: { id: number; name: string };
  user?: { id: number; name: string };
  period?: { range: [string, string]; label: string; counted?: boolean };
}

/**
 * The Critical Board showing what a dashboard count counts: one severity, open now, or found in
 * `period` ([from, to) instants and a label) when given, narrowed to the rest of `scope`.
 */
export function boardLink(severity: "critical" | "high", scope: BoardScope = {}): string {
  const { project, repo, team, user, period } = scope;
  return `/critical${qs({
    severity,
    bp: project?.id,
    bp_name: project?.name,
    repo_id: repo?.id,
    repo: repo?.path,
    team: team?.id,
    team_name: team?.name,
    user: user?.id,
    user_name: user?.name,
    ...(period
      ? { status: period.counted ? "counted" : "any", from: period.range[0], to: period.range[1], period: period.label }
      : {}),
  })}`;
}
