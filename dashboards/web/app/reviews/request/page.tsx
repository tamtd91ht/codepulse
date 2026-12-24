"use client";

import Link from "next/link";
import { type FormEvent, type KeyboardEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";

import { REVIEW_MENU, ReviewTabs } from "@/components/ReviewTabs";
import { type DayRange, DateRangePicker } from "@/components/DateRangePicker";
import { Icon, IconButton } from "@/components/icons";
import { LinkAuthor } from "@/components/LinkAuthor";
import { MultiSelect } from "@/components/MultiSelect";
import { announceReviewQueued } from "@/components/ReviewActivity";
import { Alert, Avatar, Card, EmptyState, Loading, PageHeader, Pill } from "@/components/ui";
import { ApiError, api, qs, useApi } from "@/lib/api";
import { type SearchPhase, useCommitSearch } from "@/lib/commitSearch";
import { VERDICT_LABEL, dateTime, localDay, relative, shiftDays, thisMonth } from "@/lib/format";
import type { Branch, CommitList, CommitRow, Person, Repo, ReviewCommitsResult } from "@/lib/types";

/** Quick picks of the commit-day range, all ending today (they replace the old window chips). */
function quickPicks(today: string): { label: string; range: DayRange }[] {
  const back = (days: number) => ({ from: shiftDays(today, -(days - 1)), to: today });
  return [
    { label: "Hôm nay", range: back(1) },
    { label: "3 ngày", range: back(3) },
    { label: "7 ngày", range: back(7) },
    { label: "14 ngày", range: back(14) },
    { label: "30 ngày", range: back(30) },
    { label: "Tháng này", range: { from: thisMonth(), to: today } },
  ];
}
const ALL = "all";
const POLL_MS = 10_000;
const POLL_HIDDEN_MS = 60_000; // a tab not shown asks GitLab less often
// Repos searched at once (each asks GitLab): the next one starts when one is through.
const LOAD_AT_ONCE = 4;
const ROWS_AT_ONCE = 200; // rows drawn first, then "Hiện thêm": a long window finds thousands
const NOTICE_MS = 12_000; // how long "Đã tìm xong" stays up by itself
const count = (n: number) => n.toLocaleString("vi-VN");
const dayOf = (ms: number) => new Date(ms).toLocaleDateString("vi-VN");

/** Local days to the API's window: from the start of `from`; up to now when `to` is today. */
function sinceOf(range: DayRange): { since?: string; until?: string } {
  return {
    since: range.from ? new Date(`${range.from}T00:00:00`).toISOString() : undefined,
    until: range.to && range.to !== localDay() ? new Date(`${range.to}T23:59:59`).toISOString() : undefined,
  };
}

/** One labelled field of the scope form. */
function Field({
  label,
  htmlFor,
  hint,
  hintError,
  children,
}: {
  label: string;
  htmlFor?: string;
  hint?: string;
  /** The hint says what is wrong with the value. */
  hintError?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="rq-field">
      {htmlFor ? (
        <label className="rq-label" htmlFor={htmlFor}>
          {label}
        </label>
      ) : (
        <span className="rq-label">{label}</span>
      )}
      {children}
      {hint && (
        <span className={hintError ? "error small" : "muted small"} id={htmlFor ? `${htmlFor}-hint` : undefined}>
          {hint}
        </span>
      )}
    </div>
  );
}

function StatusCell({ c }: { c: CommitRow }) {
  if (c.review_id && c.review_status === "done")
    return (
      <Link href={`/reviews/${c.review_id}`} className="status-link" aria-label={`Xem review ${c.short_sha}`}>
        {c.verdict ? <span className={`verdict ${c.verdict}`}>{VERDICT_LABEL[c.verdict] ?? c.verdict}</span> : null}
        <span className="muted">{c.score !== null ? ` ${Math.round(c.score)}/100` : c.verdict ? "" : "Xem review"}</span>
      </Link>
    );
  if (c.review_status === "queued" || c.review_status === "running")
    return <Pill tone="info" icon="sync">{c.review_status === "running" ? "Đang review" : "Trong hàng đợi"}</Pill>;
  if (c.review_status === "failed" || c.review_status === "skipped") {
    const pill =
      c.review_status === "failed" ? (
        <Pill tone="bad" title={c.review_error ?? undefined}>
          Lỗi, review lại được
        </Pill>
      ) : (
        <Pill tone="warn" title={c.review_error ?? undefined}>
          Đã bỏ qua
        </Pill>
      );
    if (!c.review_id) return pill;
    // A skipped commit is not picked here (a batch would skip it again): its review page says
    // why and runs it again, past the LOC limit when that is the reason.
    return (
      <>
        <Link href={`/reviews/${c.review_id}`}>{pill}</Link>{" "}
        <Link
          href={`/reviews/${c.review_id}`}
          className="small"
          title={c.review_status === "skipped" ? "Xem lý do và review lại (có tuỳ chọn bỏ qua giới hạn LOC)" : undefined}
        >
          Xem chi tiết
        </Link>
      </>
    );
  }
  if (c.is_merge) return <span className="muted">Merge commit</span>;
  if (!c.reviewable) return <span className="muted">{c.reason}</span>;
  return <span className="muted">Chưa review</span>;
}

/** Not reviewed yet: what a new scope and "chọn hết" pick. A reviewed one is only picked by hand. */
const fresh = (c: CommitRow) => c.reviewable && !c.again;

/** One submitted scope: the same branch, people and window for every chosen repo. */
interface Scope {
  seq: number; // every new scope remounts the tabs, so each primes and reports again
  ref: string;
  /** Looking up one commit by its id instead of listing a branch (spec 17 §Tìm commit theo id). */
  sha: string | null;
  params: string;
  repos: number[];
  /** The window asked for, to say how far through it the search is (no start: not known). */
  sinceMs: number | null;
  untilMs: number;
}
const commitsPath = (repoId: number, scope: Scope) =>
  scope.sha ? `/repos/${repoId}/commits/${scope.sha}` : `/repos/${repoId}/commits?${scope.params}`;
/** A commit id as GitLab takes it: the full sha or its first 7+ characters. */
const SHA_RE = /^[0-9a-f]{7,40}$/;

/** What one repo's search has come to, as its tab reports it. */
interface RepoState {
  phase: SearchPhase;
  list: CommitList | undefined;
  /** Looked up by commit id and GitLab has no such commit there (a 404): an answer, not a failure. */
  notFound?: boolean;
}
const through = (phase: SearchPhase | undefined) => phase === "done" || phase === "error";

/** 0..1 of the window read: GitLab lists newest first, so the last date read says how far. */
function progressOf(state: RepoState | undefined, scope: Scope): number | null {
  if (state?.phase === "done") return 1;
  if (scope.sinceMs === null) return null;
  const at = state?.list?.read_to ? Date.parse(state.list.read_to) : Number.NaN;
  if (Number.isNaN(at) || scope.untilMs <= scope.sinceMs) return 0;
  return Math.min(0.99, Math.max(0, (scope.untilMs - at) / (scope.untilMs - scope.sinceMs)));
}

type Outcome = ReviewCommitsResult | { error: string };

/** Pick repos (any number, all at once if wanted), a branch, people and a window; see the commits per repo; queue reviews (docs/specs/17). */
export default function RequestReviewPage() {
  const repos = useApi<Repo[]>("/repos");
  const people = useApi<Person[]>("/people?for=review");
  const [bp, setBp] = useState(ALL);
  const [repoIds, setRepoIds] = useState<number[]>([]);
  const [branch, setBranch] = useState("");
  const [branchSearch, setBranchSearch] = useState("");
  // A commit id typed: that commit is looked up in each picked repo; branch, people and days are not used.
  const [commitId, setCommitId] = useState("");
  const sha = commitId.trim().toLowerCase();
  const bySha = sha !== "";
  const shaOk = SHA_RE.test(sha);
  const shaBad = /[^0-9a-f]/.test(sha); // said at once; too short only once it is sent
  const [who, setWho] = useState<number[]>([]); // empty = everyone I may review
  const [range, setRange] = useState<DayRange>(() => ({ from: shiftDays(localDay(), -6), to: localDay() }));
  const [excludeReviewed, setExcludeReviewed] = useState(false);
  const [scope, setScope] = useState<Scope | null>(null);
  const [tab, setTab] = useState<number | null>(null);
  const [states, setStates] = useState<Record<number, RepoState>>({});
  // "Dừng tìm": every search stops where it is and keeps what it found, until "Tìm tiếp".
  const [halted, setHalted] = useState(false);
  // Bumped per repo after its commits were queued: its tab reads the review states again.
  const [reread, setReread] = useState<Record<number, number>>({});
  // "Đã tìm xong" is shown for the scope with this seq (once per search).
  const [notice, setNotice] = useState<number | null>(null);
  const [selected, setSelected] = useState<Record<number, Set<string>>>({});
  const [outcomes, setOutcomes] = useState<Record<number, Outcome> | null>(null);
  const [busy, setBusy] = useState(false);

  const byId = useMemo(() => new Map((repos.data ?? []).map((r) => [r.id, r])), [repos.data]);
  const projects = useMemo(() => {
    const seen = new Map<string, string>();
    for (const r of repos.data ?? []) seen.set(String(r.business_project_id ?? "none"), r.business_project ?? "Chưa gán dự án");
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [repos.data]);
  // Opened from a repo elsewhere (the dự án page's repo drawer): ?project=&repo= are read once,
  // when the repo list arrives, and prefill dự án, repo and its review branch; the rest is the
  // reader's. A repo that is gone or not reviewable leaves only its dự án picked.
  const [arrived, setArrived] = useState(false);
  useEffect(() => {
    if (arrived || !repos.data) return;
    setArrived(true);
    const params = new URL(window.location.href).searchParams;
    const wanted = (repos.data ?? []).find((r) => String(r.id) === params.get("repo"));
    const project = params.get("project") ?? (wanted ? String(wanted.business_project_id ?? "none") : null);
    if (project && (repos.data ?? []).some((r) => String(r.business_project_id ?? "none") === project)) setBp(project);
    if (wanted?.review_enabled && (!project || String(wanted.business_project_id ?? "none") === project)) {
      setRepoIds([wanted.id]);
      setBranch(wanted.review_branch ?? wanted.default_branch ?? "");
    }
  }, [arrived, repos.data]);
  // The dự án filter narrows the repo box; repos picked under another dự án stay listed.
  const repoOptions = (repos.data ?? []).filter(
    (r) => bp === ALL || String(r.business_project_id ?? "none") === bp || repoIds.includes(r.id),
  );
  const picked = repoIds.map((id) => byId.get(id)).filter((r): r is Repo => !!r);
  const first = picked[0] ?? null;
  const pickRepos = (next: number[]) => {
    // The first repo picked fills the branch with its review branch.
    const firstNew = repoIds.length === 0 ? byId.get(next[0]) : undefined;
    if (firstNew && !branch.trim()) setBranch(firstNew.review_branch ?? firstNew.default_branch ?? "");
    setRepoIds(next);
    setBranchSearch("");
  };
  // Repos whose own review branch differs from the one typed: they are listed on it anyway.
  const otherBranch = picked.filter((r) => branch.trim() && branch.trim() !== "*" && (r.review_branch ?? r.default_branch) !== branch.trim());

  // Branch names for the datalist, from the first chosen repo: the default first; typing searches GitLab.
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(branchSearch.trim()), 300);
    return () => clearTimeout(t);
  }, [branchSearch]);
  const branches = useApi<Branch[]>(first && !bySha ? `/repos/${first.id}/branches${qs({ search: debounced || null })}` : null);

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (picked.length === 0 || (bySha ? !shaOk : !branch.trim())) return;
    setOutcomes(null);
    if (bySha) {
      const next: Scope = { seq: (scope?.seq ?? 0) + 1, ref: sha, sha, params: "", repos: picked.map((r) => r.id), sinceMs: null, untilMs: Date.now() };
      setSelected({});
      setStates({});
      setHalted(false);
      setNotice(null);
      setScope(next);
      setTab(next.repos[0]);
      return;
    }
    const params = new URLSearchParams();
    params.set("ref", branch.trim());
    const { since, until } = sinceOf(range);
    if (since) params.set("since", since);
    if (until) params.set("until", until);
    for (const id of who) params.append("user_id", String(id));
    if (excludeReviewed) params.set("exclude_reviewed", "true");
    // Every submit is a new search (the same scope again reads GitLab again from the start).
    const next: Scope = {
      seq: (scope?.seq ?? 0) + 1,
      ref: branch.trim(),
      sha: null,
      params: params.toString(),
      repos: picked.map((r) => r.id),
      sinceMs: since ? Date.parse(since) : null,
      untilMs: until ? Date.parse(until) : Date.now(),
    };
    setSelected({});
    setStates({});
    setHalted(false);
    setNotice(null);
    setScope(next);
    setTab(next.repos[0]);
  }

  const onState = (repoId: number, state: RepoState) => setStates((prev) => ({ ...prev, [repoId]: state }));
  const lists = useMemo(() => {
    const out: Record<number, CommitList | undefined> = {};
    for (const [id, s] of Object.entries(states)) out[Number(id)] = s.list;
    return out;
  }, [states]);
  const setRepoSelected = (repoId: number, update: (prev: Set<string>) => Set<string>) =>
    setSelected((prev) => ({ ...prev, [repoId]: update(prev[repoId] ?? new Set()) }));

  // What would be sent, per repo: only shas the latest list still offers.
  const chosen = (scope?.repos ?? []).map((id) => {
    const rows = (lists[id]?.commits ?? []).filter((c) => c.reviewable && selected[id]?.has(c.sha));
    return { id, rows, max: lists[id]?.batch_max ?? 50 };
  });
  const total = chosen.reduce((n, c) => n + c.rows.length, 0);
  const againCount = chosen.reduce((n, c) => n + c.rows.filter((r) => r.again).length, 0);
  const tooMany = chosen.filter((c) => c.rows.length > c.max);
  const reposChosen = chosen.filter((c) => c.rows.length > 0).length;
  // Repos searched to the end (or failed): the next ones may start.
  const settled = (scope?.repos ?? []).filter((id) => through(states[id]?.phase)).length;
  const pending = scope ? scope.repos.length - settled : 0;
  // Searching: some repo is not through and nobody stopped it. The buttons that act on the
  // result wait for it, so nothing is sent on a list that is still growing.
  const searching = pending > 0 && !halted;
  const found = (scope?.repos ?? []).reduce((n, id) => n + (lists[id]?.commits.length ?? 0), 0);
  const scanned = (scope?.repos ?? []).reduce((n, id) => n + (lists[id]?.scanned ?? 0), 0);
  const notFoundRepos = (scope?.repos ?? []).filter((id) => states[id]?.notFound).length;
  const failedRepos = (scope?.repos ?? []).filter((id) => states[id]?.phase === "error").length - notFoundRepos;
  const parts = scope ? scope.repos.map((id) => progressOf(states[id], scope)) : [];
  const progress =
    parts.length && parts.every((p) => p !== null) ? parts.reduce<number>((n, p) => n + (p ?? 0), 0) / parts.length : null;
  // The oldest date any running search has reached, for "tới ngày dd/mm".
  const reachedMs = (scope?.repos ?? [])
    .filter((id) => !through(states[id]?.phase))
    .reduce<number | null>((min, id) => {
      const at = Date.parse(lists[id]?.read_to ?? "");
      return Number.isNaN(at) ? min : min === null ? at : Math.min(min, at);
    }, null);

  // Nothing left to stop: "Dừng tìm" pressed as the last repo ended must not stay on, or a
  // later "Thử lại" of a failed repo would be stopped at once.
  useEffect(() => {
    if (halted && pending === 0) setHalted(false);
  }, [halted, pending]);
  // The search of this scope has just come to its end (a failed repo tried again ends it
  // again): say so at the button to press next.
  const wasSearching = useRef(false);
  const seq = scope?.seq ?? null;
  useEffect(() => {
    if (wasSearching.current && !searching && !halted && seq !== null && pending === 0) setNotice(seq);
    wasSearching.current = searching;
  }, [searching, halted, seq, pending]);

  async function queue() {
    if (!scope || searching || total === 0 || tooMany.length) return;
    setNotice(null);
    if (againCount > 0) {
      // Reviewing again spends LLM budget on work that has a result: say how much, by verdict.
      const byVerdict = new Map<string, number>();
      for (const c of chosen)
        for (const r of c.rows.filter((row) => row.again)) {
          const label = r.verdict ? (VERDICT_LABEL[r.verdict] ?? r.verdict) : "Chưa có kết luận";
          byVerdict.set(label, (byVerdict.get(label) ?? 0) + 1);
        }
      const lines = [...byVerdict].map(([label, n]) => `  • ${label}: ${n}`).join("\n");
      const ok = window.confirm(
        `Sẽ review lại ${againCount} commit đã có kết quả:\n${lines}\n` +
          (total > againCount ? `và review ${total - againCount} commit chưa review.\n` : "") +
          "\nReview lại tốn thêm ngân sách LLM và tạo lần review mới; kết quả cũ được giữ làm lịch sử. Tiếp tục?",
      );
      if (!ok) return;
    }
    setBusy(true);
    setOutcomes(null);
    try {
      const sent = chosen.filter((c) => c.rows.length > 0);
      // Not yet reviewed and review-again go separately: `again` must not reach a commit that
      // finished reviewing after the list was drawn, which the page never warned about.
      const post = (id: number, rows: CommitRow[], again: boolean) =>
        rows.length
          ? api.post<ReviewCommitsResult>(`/repos/${id}/review-commits`, {
              // By id: the full sha GitLab answered, for the audit record.
              ref: scope.sha ? (lists[id]?.ref ?? scope.ref) : scope.ref,
              shas: rows.map((r) => r.sha),
              again,
            })
          : Promise.resolve<ReviewCommitsResult>({ queued: [], skipped: [] });
      const settled = await Promise.allSettled(
        sent.map(async (c) => {
          const [a, b] = await Promise.all([
            post(c.id, c.rows.filter((r) => !r.again), false),
            post(c.id, c.rows.filter((r) => r.again), true),
          ]);
          return { queued: [...a.queued, ...b.queued], skipped: [...a.skipped, ...b.skipped] };
        }),
      );
      const out: Record<number, Outcome> = {};
      settled.forEach((s, i) => {
        out[sent[i].id] =
          s.status === "fulfilled" ? s.value : { error: s.reason instanceof ApiError ? s.reason.message : String(s.reason) };
      });
      setOutcomes(out);
      // A repo that failed keeps its picks, to send again.
      setSelected((prev) => {
        const next = { ...prev };
        for (const [id, o] of Object.entries(out)) if (!("error" in o)) next[Number(id)] = new Set();
        return next;
      });
      if (Object.values(out).some((o) => !("error" in o) && o.queued.length)) announceReviewQueued();
      setReread((prev) => {
        const next = { ...prev };
        for (const c of sent) next[c.id] = (next[c.id] ?? 0) + 1;
        return next;
      });
    } finally {
      setBusy(false);
    }
  }

  const queuedTotal = outcomes ? Object.values(outcomes).reduce((n, o) => n + ("error" in o ? 0 : o.queued.length), 0) : 0;
  const activeTab = scope && tab !== null && scope.repos.includes(tab) ? tab : (scope?.repos[0] ?? null);
  // Whose turn it is to search: LOAD_AT_ONCE repos at a time, many must not ask GitLab all
  // at once. Those already searching keep their place; of the rest the shown tab goes first,
  // then the order picked. Walking the tabs therefore changes who is next, not how many run.
  const turn = useMemo(() => {
    const repos = scope?.repos ?? [];
    const running = repos.filter((id) => states[id]?.phase === "searching");
    const rest = repos.filter((id) => !through(states[id]?.phase) && states[id]?.phase !== "searching");
    const queue = [...rest.filter((id) => id === activeTab), ...rest.filter((id) => id !== activeTab)];
    return new Set([...running, ...queue.slice(0, Math.max(0, LOAD_AT_ONCE - running.length))]);
  }, [scope, states, activeTab]);
  // The progress strip goes away when the search ends; focus that was on its button would
  // fall to the page, so it moves to the shown tab.
  const stripShown = searching || (halted && pending > 0);
  const stripFocused = useRef(false);
  useEffect(() => {
    if (stripShown || !stripFocused.current) return;
    stripFocused.current = false;
    if (activeTab !== null) document.getElementById(`repo-tab-${activeTab}`)?.focus();
  }, [stripShown, activeTab]);
  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!scope || activeTab === null) return;
    const i = scope.repos.indexOf(activeTab);
    const n = scope.repos.length;
    const next =
      e.key === "ArrowRight" ? (i + 1) % n
      : e.key === "ArrowLeft" ? (i - 1 + n) % n
      : e.key === "Home" ? 0
      : e.key === "End" ? n - 1
      : -1;
    if (next < 0) return;
    e.preventDefault();
    setTab(scope.repos[next]);
    document.getElementById(`repo-tab-${scope.repos[next]}`)?.focus();
  };

  return (
    <>
      <PageHeader
        eyebrow={REVIEW_MENU}
        title="Yêu cầu review"
        subtitle="Chọn repo (bao nhiêu cũng được, hoặc tất cả), một branch, người và khoảng thời gian; review chạy trong nền và lưu vào dashboard như review tự động. Chỉ repo thuộc dự án bạn được cấp quyền; trong đó bạn review được việc của mình; người quản lý dự án và admin review được mọi người."
      />
      <ReviewTabs current="/reviews/request" />

      <Card title="Phạm vi">
        {!repos.data || !people.data ? (
          <Loading error={repos.error ?? people.error} />
        ) : repos.data.length === 0 ? (
          <EmptyState icon="folder" title="Chưa có repo nào bạn được yêu cầu review">
            Chỉ repo thuộc dự án bạn được cấp quyền mới hiện ở đây; liên hệ admin nếu thiếu.
          </EmptyState>
        ) : (
          <form onSubmit={submit} className="request-form">
            <div className="rq-grid">
              <Field label="Dự án" htmlFor="rq-project">
                <select id="rq-project" value={bp} onChange={(e) => setBp(e.target.value)}>
                  <option value={ALL}>Mọi dự án</option>
                  {projects.map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Repo"
                hint={repoIds.length > LOAD_AT_ONCE ? `Danh sách commit tải lần lượt ${LOAD_AT_ONCE} repo một lúc.` : undefined}
              >
                <MultiSelect
                  label="Repo"
                  empty="Chọn repo…"
                  unit="repo"
                  placeholder="Tìm repo…"
                  value={repoIds}
                  onChange={pickRepos}
                  options={repoOptions.map((r) => ({
                    value: r.id,
                    label: r.path_with_namespace,
                    hint: bp === ALL ? (r.business_project ?? undefined) : undefined,
                    disabled: !r.review_enabled,
                    note: r.review_enabled ? undefined : "Đã tắt review",
                  }))}
                />
              </Field>
              <Field
                label="Commit id"
                htmlFor="rq-sha"
                hintError={shaBad}
                hint={
                  shaBad
                    ? "Chỉ gồm 0-9 và a-f (sha đầy đủ hoặc phần đầu)."
                    : bySha && !shaOk
                      ? "Nhập ít nhất 7 ký tự đầu của sha."
                      : bySha
                        ? "Tìm đúng commit này trong repo đã chọn; branch, thành viên và ngày không dùng."
                        : "Bỏ trống để xem commit theo branch."
                }
              >
                <input
                  id="rq-sha"
                  value={commitId}
                  onChange={(e) => setCommitId(e.target.value)}
                  placeholder={first ? "Sha của commit, vd. 3f2a9c1" : "Chọn repo trước"}
                  disabled={!first && !bySha}
                  aria-invalid={shaBad || undefined}
                  aria-describedby="rq-sha-hint"
                  autoComplete="off"
                  spellCheck={false}
                  maxLength={40}
                />
              </Field>
              <Field label="Branch" htmlFor="rq-branch">
                <input
                  id="rq-branch"
                  list="branch-options"
                  value={branch}
                  onChange={(e) => {
                    setBranch(e.target.value);
                    setBranchSearch(e.target.value === "*" ? "" : e.target.value);
                  }}
                  placeholder={first ? "Tên branch, * = mọi nhánh" : "Chọn repo trước"}
                  disabled={!first || bySha}
                  required={!bySha}
                  autoComplete="off"
                  spellCheck={false}
                />
                <datalist id="branch-options">
                  <option value="*">mọi nhánh</option>
                  {(branches.data ?? []).map((b) => (
                    <option key={b.name} value={b.name}>
                      {b.default ? "mặc định" : b.last_commit_at ? relative(b.last_commit_at) : ""}
                    </option>
                  ))}
                </datalist>
              </Field>
              <Field label="Thành viên">
                <MultiSelect
                  label="Thành viên"
                  empty="Mọi người bạn được review"
                  placeholder="Tìm tên hoặc email…"
                  value={who}
                  onChange={setWho}
                  disabled={bySha}
                  options={people.data.map((p) => ({
                    value: p.id,
                    label: p.full_name ?? p.primary_email ?? `#${p.id}`,
                    hint: p.full_name ? (p.primary_email ?? undefined) : undefined,
                    lead: <Avatar name={p.full_name} email={p.primary_email} size="sm" src={p.avatar_url} />,
                  }))}
                />
              </Field>
              <Field label="Ngày commit">
                <DateRangePicker
                  label="Ngày commit"
                  showLabel={false}
                  value={range}
                  max={localDay()}
                  onChange={setRange}
                  quickPicks={quickPicks(localDay())}
                />
              </Field>
              <Field label="Lọc thêm">
                <label
                  className="rq-check"
                  title="Bỏ commit đã có review xong hoặc đang chờ / đang review; đọc tiếp GitLab cho tới khi đủ commit chưa review hoặc hết khoảng thời gian"
                >
                  <input type="checkbox" checked={excludeReviewed} disabled={bySha} onChange={(e) => setExcludeReviewed(e.target.checked)} />
                  Ẩn commit đã review
                </label>
              </Field>
            </div>

            {branches.error && (
              <span className="error small" role="status">
                Không lấy được danh sách branch: {branches.error.message}
              </span>
            )}
            {picked.length > 1 && branch.trim() && !bySha && (
              <Alert tone="warning">
                Cả {picked.length} repo sẽ lấy commit trên cùng branch <code>{branch.trim()}</code>
                {branch.trim() === "*" ? " (mọi nhánh)" : ""}. Repo không có branch này sẽ báo lỗi trong tab của nó.
                {otherBranch.length > 0 && ` Branch review của ${otherBranch.map((r) => r.path_with_namespace).join(", ")} khác với branch này.`}
              </Alert>
            )}

            <div className="rq-foot">
              <span className="muted small">
                {bySha
                  ? "Tìm commit có id này trong từng repo đã chọn, đọc thẳng từ GitLab."
                  : "Tìm hết commit khớp bộ lọc trong khoảng ngày đã chọn, đọc thẳng từ GitLab. Khoảng ngày dài hoặc repo lớn sẽ mất một lúc; dừng lúc nào cũng được."}
              </span>
              <button
                className={scope ? undefined : "primary ink"}
                type="submit"
                disabled={busy || searching || picked.length === 0 || (bySha ? !shaOk : !branch.trim())}
                aria-busy={searching}
                title={searching ? "Đang tìm, chờ tìm xong hoặc bấm Dừng tìm" : undefined}
              >
                {searching ? (
                  <>
                    <span className="spinner inline" aria-hidden="true" /> Đang tìm…
                  </>
                ) : (
                  <>
                    <Icon name="search" size={14} /> {bySha ? "Tìm commit" : "Xem commit"}
                  </>
                )}
              </button>
            </div>
          </form>
        )}
      </Card>

      {scope && (
        <Card
          title={scope.sha ? `Commit ${scope.sha}` : `Commit trên ${scope.ref}`}
          // Never folds: a fold remembered in this browser (keyed by the title) would hide the
          // answer to "Xem commit" and unmount the lists, which reads as the page hanging.
          collapsible={false}
          subtitle={`${scope.repos.length} repo · đang chọn ${total} commit${reposChosen > 1 ? ` ở ${reposChosen} repo` : ""}${tooMany.length ? ` · ${tooMany.map((c) => `${byId.get(c.id)?.path_with_namespace ?? c.id} quá ${c.max}`).join(", ")}, bỏ bớt để gửi` : ""}`}
          actions={
            <span className="rq-anchor">
              <button
                className="primary"
                type="button"
                disabled={busy || searching || total === 0 || tooMany.length > 0}
                title={
                  searching
                    ? "Đang tìm commit, chờ tìm xong rồi chọn"
                    : tooMany.length
                      ? "Mỗi repo có giới hạn số commit mỗi lần"
                      : undefined
                }
                onClick={() => void queue()}
              >
                {busy ? "Đang đưa vào hàng đợi…" : searching ? "Đang tìm…" : `Review ${total} commit`}
              </button>
              {notice === scope.seq && !searching && (
                <FoundNotice
                  found={found}
                  picked={total}
                  repos={scope.repos.length}
                  failed={failedRepos}
                  notFound={notFoundRepos}
                  bySha={scope.sha !== null}
                  onClose={() => setNotice(null)}
                />
              )}
            </span>
          }
          flush
        >
          {stripShown && (
            <div
              className={`rq-search${halted ? " paused" : ""}`}
              onFocus={() => (stripFocused.current = true)}
              onBlur={() => (stripFocused.current = false)}
            >
              <div className="rq-search-line">
                {halted ? <Icon name="stop" size={14} /> : <span className="spinner" aria-hidden="true" />}
                <strong>{halted ? "Đã dừng tìm" : scope.sha ? "Đang tìm commit theo id…" : "Đang tìm commit khớp bộ lọc…"}</strong>
                <span className="muted small">
                  {scope.repos.length > 1 ? `${settled}/${scope.repos.length} repo xong · ` : ""}
                  đã đọc {count(scanned)} commit
                  {reachedMs !== null ? `, tới ngày ${dayOf(reachedMs)}` : ""} · tìm thấy {count(found)}
                </span>
                <span className="spacer" />
                <button type="button" className="sm" onClick={() => setHalted(!halted)}>
                  {halted ? "Tìm tiếp" : "Dừng tìm"}
                </button>
              </div>
              <div
                className={`rq-bar${progress === null && !halted ? " unknown" : ""}`}
                role="progressbar"
                aria-label="Tiến độ tìm commit"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress === null ? undefined : Math.round(progress * 100)}
              >
                <span
                  style={
                    progress === null
                      ? halted
                        ? { width: 0 }
                        : undefined
                      : { width: `${Math.max(2, Math.round(progress * 100))}%` }
                  }
                />
              </div>
              {halted && (
                <span className="muted small">
                  Các commit đã tìm thấy vẫn chọn và gửi review được; bấm Tìm tiếp để đọc phần còn lại.
                </span>
              )}
            </div>
          )}
          <span className="sr-only" role="status">
            {searching
              ? "Đang tìm commit"
              : halted && pending > 0
                ? "Đã dừng tìm"
                : notice === scope.seq
                  ? `Đã tìm xong, tìm thấy ${count(found)} commit, đang chọn ${count(total)}`
                  : ""}
          </span>
          {againCount > 0 && (
            <div style={{ padding: "0 18px" }}>
              <Alert tone="warning">
                <strong>{againCount}</strong> commit đã chọn đã có kết quả review. Gửi đi sẽ review lại thành lần mới (tốn thêm ngân sách
                LLM); kết quả cũ được giữ và chỉ được thay khi lần mới xong.
              </Alert>
            </div>
          )}
          {outcomes && (
            <div style={{ padding: "0 18px", display: "grid", gap: 8 }}>
              <Alert tone={queuedTotal ? "success" : "warning"} onClose={() => setOutcomes(null)}>
                Đã đưa <strong>{queuedTotal}</strong> commit vào hàng đợi review. Kết quả hiện ở cột trạng thái và trên dashboard sau vài phút.
                {Object.entries(outcomes).map(([id, o]) => {
                  const name = byId.get(Number(id))?.path_with_namespace ?? id;
                  if ("error" in o) return null;
                  return o.skipped.length ? (
                    <div key={id} className="small">
                      {name}: bỏ qua {o.skipped.map((s) => `${s.sha.slice(0, 8)} (${s.reason})`).join(", ")}
                    </div>
                  ) : null;
                })}
              </Alert>
              {Object.entries(outcomes)
                .filter(([, o]) => "error" in o)
                .map(([id, o]) => (
                  <Alert key={id} tone="error">
                    {byId.get(Number(id))?.path_with_namespace ?? id}: {"error" in o ? o.error : ""}. Các commit đã chọn của repo này vẫn được giữ, gửi lại được.
                  </Alert>
                ))}
            </div>
          )}
          <div className="tabs repo-tabs" role="tablist" aria-label="Repo" onKeyDown={onTabKey} style={{ padding: "0 18px" }}>
            {scope.repos.map((id) => {
              const list = lists[id];
              const phase = states[id]?.phase ?? "waiting";
              const n = chosen.find((c) => c.id === id)?.rows.length ?? 0;
              const on = id === activeTab;
              return (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  id={`repo-tab-${id}`}
                  aria-selected={on}
                  aria-controls={`repo-panel-${id}`}
                  tabIndex={on ? 0 : -1}
                  className={on ? "active" : undefined}
                  onClick={() => setTab(id)}
                  title={byId.get(id)?.path_with_namespace}
                >
                  {byId.get(id)?.path_with_namespace ?? `#${id}`}
                  {states[id]?.notFound ? (
                    <span className="muted small"> không có</span>
                  ) : phase === "error" ? (
                    <span className="error small"> lỗi</span>
                  ) : phase === "searching" && !halted ? (
                    <span className="muted small" title="Đang tìm">
                      {" "}
                      <span className="spinner inline" aria-hidden="true" />
                      {list ? ` ${list.commits.length}` : ""}
                      <span className="sr-only"> đang tìm</span>
                    </span>
                  ) : phase !== "done" ? (
                    <span className="muted small" title={halted ? "Đã dừng tìm" : "Chờ tới lượt tìm"}>
                      {" "}
                      {list ? `${list.commits.length}…` : "chờ"}
                    </span>
                  ) : (
                    <span className="muted small" title={list ? `đã chọn ${n} trên ${list.commits.length} commit` : undefined}>
                      {" "}
                      {list ? (n ? `${n}/${list.commits.length}` : list.commits.length) : 0}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
          {scope.repos.map((id) => (
            <RepoCommits
              key={`${scope.seq}:${id}`}
              repoId={id}
              path={commitsPath(id, scope)}
              bySha={scope.sha !== null}
              statesPath={`/repos/${id}/commit-states`}
              enabled={turn.has(id)}
              halted={halted}
              reread={reread[id] ?? 0}
              active={id === activeTab}
              selected={selected[id] ?? new Set()}
              setSelected={(update) => setRepoSelected(id, update)}
              onState={onState}
              onResume={() => setHalted(false)}
            />
          ))}
        </Card>
      )}
    </>
  );
}

/**
 * "Đã tìm xong", said once at the button to press next. When that button is off screen (the
 * reader scrolled down a long list) it shows as a toast at the top instead, with a way back up.
 */
function FoundNotice({
  found,
  picked,
  repos,
  failed,
  notFound,
  bySha,
  onClose,
}: {
  found: number;
  picked: number;
  repos: number;
  failed: number;
  /** Repos without the commit looked up by id. */
  notFound: number;
  /** Looked up by commit id. */
  bySha: boolean;
  onClose: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  const [floating, setFloating] = useState(false);
  // Read or about to be used (the pointer or focus is on it): it does not close by itself.
  const [held, setHeld] = useState(false);
  useEffect(() => {
    const anchor = box.current?.parentElement?.getBoundingClientRect();
    if (anchor) setFloating(anchor.bottom < 0 || anchor.top > window.innerHeight);
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") close.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (held) return;
    const timer = setTimeout(() => close.current(), NOTICE_MS);
    return () => clearTimeout(timer);
  }, [held]);
  const none = found === 0;
  const allFailed = none && failed >= repos;
  const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return (
    // Not a live region: the page's own status line (always mounted) says it to a screen reader.
    <div
      ref={box}
      className={`rq-notice${floating ? " floating" : ""}${none || failed ? " warn" : ""}`}
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
    >
      <Icon name={none ? "info" : "checkCircle"} size={18} />
      <div className="rq-notice-body">
        <strong>{allFailed ? "Tìm không thành công" : none ? (bySha ? "Không thấy commit này" : "Không có commit nào khớp bộ lọc") : "Đã tìm xong"}</strong>
        <span>
          {allFailed
            ? ""
            : none
            ? bySha
              ? notFound
                ? ""
                : "Commit không thuộc phạm vi review của bạn."
              : "Thử khoảng ngày rộng hơn, branch khác hoặc bỏ lọc thành viên."
            : `Tìm thấy ${count(found)} commit${repos > 1 ? ` ở ${repos} repo` : ""}. ` +
              (picked
                ? `Đã chọn sẵn ${count(picked)} commit chưa review: xem lại danh sách rồi bấm Review ${count(picked)} commit.`
                : "Chưa chọn commit nào: tick commit cần review rồi bấm Review.")}
          {notFound > 0 &&
            (notFound >= repos
              ? "Không repo nào có commit này. Kiểm tra lại id, hoặc nhập dài hơn nếu id ngắn trùng nhiều commit."
              : ` ${notFound} repo không có commit này.`)}
          {failed > 0 && ` ${failed} repo tìm bị lỗi, mở tab của repo đó để thử lại.`}
        </span>
        {floating && !none && (
          <button
            type="button"
            className="sm"
            onClick={() => {
              box.current?.parentElement?.scrollIntoView({ block: "center", behavior: calm ? "auto" : "smooth" });
              setFloating(false);
            }}
          >
            Lên chỗ chọn và gửi
          </button>
        )}
      </div>
      <IconButton icon="close" label="Đóng" onClick={onClose} size={14} />
    </div>
  );
}

/**
 * One repo's tab: it searches (and reads review states while a review runs) even when not shown, so
 * the tab counts are live. Rows show as they are found; picking waits for the search to settle.
 */
function RepoCommits({
  repoId,
  path,
  bySha,
  statesPath,
  enabled,
  halted,
  reread,
  active,
  selected,
  setSelected,
  onState,
  onResume,
}: {
  repoId: number;
  path: string;
  /** One commit looked up by id: a 404 means GitLab has no such commit in this repo. */
  bySha: boolean;
  statesPath: string;
  /** false: waiting for its turn to search. */
  enabled: boolean;
  /** The reader stopped every search ("Dừng tìm"). */
  halted: boolean;
  /** Bumped when this repo's review states changed (commits were queued). */
  reread: number;
  active: boolean;
  selected: Set<string>;
  setSelected: (update: (prev: Set<string>) => Set<string>) => void;
  onState: (repoId: number, state: RepoState) => void;
  onResume: () => void;
}) {
  // What linking an author did to their earlier reviews (LinkAuthor), until the next link.
  const [linkNote, setLinkNote] = useState<string | null>(null);
  const [shown, setShown] = useState(ROWS_AT_ONCE);
  const search = useCommitSearch(path, statesPath, enabled && !halted);
  const { phase, list, stop, resume, check, reload, refreshing, unanswered } = search;
  const notFound = bySha && phase === "error" && search.error instanceof ApiError && search.error.status === 404;
  useEffect(() => {
    onState(repoId, { phase, list, notFound });
    // onState is a fresh closure each render; only a new list or phase is news.
  }, [phase, list, repoId, notFound]);

  useEffect(() => {
    if (halted) stop();
    else if (enabled && phase === "stopped") resume();
  }, [halted, enabled, phase, stop, resume]);

  // Commits of this repo were sent: the state of every listed commit is read again.
  const served = useRef(reread);
  const touched = useRef(false);
  useEffect(() => {
    if (reread === served.current) return;
    served.current = reread;
    touched.current = true; // commits were sent: what is picked from here on is the reader's
    check((list?.commits ?? []).filter((c) => !c.is_merge).map((c) => c.sha));
    // Only a new send is news; the list is the one of that moment.
  }, [reread, check]);
  // "Thử lại" / "Tìm tiếp" of this repo: also ends "Dừng tìm", which would stop it at once.
  const again = () => {
    onResume();
    resume();
  };

  // While a review of a listed commit waits or runs, the state of those commits is read again
  // from the database (commit-states): GitLab is not searched again.
  // A commit the database does not answer for (its row is kept under another repo that has
  // the same sha, a fork) is not asked again: it would be polled for ever.
  const waiting = (list?.commits ?? []).filter(
    (c) => (c.review_status === "queued" || c.review_status === "running") && !unanswered.has(c.sha),
  );
  const live = waiting.length > 0;
  useEffect(() => {
    if (!live || refreshing) return;
    const timer = setInterval(
      () => {
        if (!document.hidden) check(waiting.map((c) => c.sha));
      },
      active ? POLL_MS : POLL_HIDDEN_MS,
    );
    return () => clearInterval(timer);
  }, [live, refreshing, active, check, list, unanswered]);

  // A search that settles starts with the not-yet-reviewed commits selected (up to the batch
  // limit) unless the reader has picked by hand; a re-read only drops shas that stopped being
  // reviewable, never re-checks boxes.
  const settled = phase === "done" || phase === "stopped" || phase === "error";
  const wasSettled = useRef(false);
  useEffect(() => {
    if (list && settled) {
      if (!wasSettled.current && !touched.current) {
        setSelected(() => new Set(list.commits.filter(fresh).slice(0, list.batch_max).map((c) => c.sha)));
      } else {
        const ok = new Set(list.commits.filter((c) => c.reviewable).map((c) => c.sha));
        setSelected((prev) => new Set([...prev].filter((sha) => ok.has(sha))));
      }
    }
    wasSettled.current = settled;
  }, [list, settled]); // setSelected is a fresh closure each render

  const batchMax = list?.batch_max ?? 50;
  // docs/specs/36 §5: what the chosen commits will roughly cost, before anything is sent.
  const cost = useApi<{ per_review_usd: number | null; sample: number; days: number }>("/reviews/cost-estimate");
  const reviewable = (list?.commits ?? []).filter((c) => c.reviewable);
  const unreviewed = reviewable.filter((c) => !c.again);
  const reviewed = (list?.commits ?? []).filter((c) => c.review_status === "done").length;
  const chosen = reviewable.filter((c) => selected.has(c.sha));
  const allOn = unreviewed.length > 0 && unreviewed.slice(0, batchMax).every((c) => selected.has(c.sha));
  const allPicked = reviewable.length > 0 && reviewable.slice(0, batchMax).every((c) => selected.has(c.sha));
  const pick = (update: (prev: Set<string>) => Set<string>) => {
    touched.current = true;
    setSelected(update);
  };
  const toggle = (sha: string, on: boolean) =>
    pick((prev) => {
      const next = new Set(prev);
      if (on) next.add(sha);
      else next.delete(sha);
      return next;
    });
  const rest = Math.max(0, (list?.commits.length ?? 0) - shown);
  const waitHint = "Đang tìm, chọn được khi tìm xong";

  return (
    <div role="tabpanel" id={`repo-panel-${repoId}`} aria-labelledby={`repo-tab-${repoId}`} hidden={!active}>
      {!active ? null : !list ? (
        <div className="rq-panel-state">
          {notFound ? (
            <EmptyState icon="search" title="Repo này không có commit này">
              Kiểm tra lại id, hoặc nhập dài hơn nếu id ngắn trùng nhiều commit.
            </EmptyState>
          ) : phase === "error" ? (
            <>
              <Loading error={search.error ?? undefined} />
              <div>
                <button type="button" className="sm" onClick={again}>
                  Thử lại
                </button>
              </div>
            </>
          ) : phase === "stopped" ? (
            <EmptyState icon="search" title="Repo này chưa được tìm">
              Việc tìm đã dừng trước khi tới repo này.{" "}
              <button type="button" className="sm" onClick={onResume}>
                Tìm tiếp
              </button>
            </EmptyState>
          ) : (
            <>
              <Loading>{phase === "waiting" ? `Chờ tới lượt (tìm ${LOAD_AT_ONCE} repo một lúc)…` : "Đang đọc commit từ GitLab…"}</Loading>
              <Loading rows={4} />
            </>
          )}
        </div>
      ) : (
        <>
          <div className="toolbar" style={{ margin: 0, padding: "0 18px 10px" }}>
            <span className="muted small">
              {`${count(list.commits.length)} commit${phase === "searching" ? " (đang tìm tiếp)" : phase === "stopped" ? " (đã dừng, còn phần chưa đọc)" : phase === "error" ? " (tìm dở dang)" : ""}${list.reviewed_hidden ? ` · bỏ ${count(list.reviewed_hidden)} đã review` : ""} · ${count(reviewed)} đã review · ${count(reviewable.length)} chọn được · tối đa ${batchMax} mỗi lần${list.hidden ? ` · ${count(list.hidden)} của người ngoài phạm vi của bạn` : ""}${chosen.length > batchMax ? ` · đang chọn ${chosen.length}, bỏ bớt để gửi` : ""}`}
            </span>
            {chosen.length > 0 && cost.data?.per_review_usd != null && (
              <span
                className="muted small"
                title={`Trung bình ${cost.data.sample} review có trả phí trong ${cost.data.days} ngày qua, mọi repo; chi phí thật theo kích thước từng thay đổi.`}
              >
                · ước tính ~{(Math.min(chosen.length, batchMax) * cost.data.per_review_usd).toLocaleString("vi-VN", { maximumFractionDigits: 2 })} USD cho{" "}
                {Math.min(chosen.length, batchMax)} commit đang chọn
              </span>
            )}
            {refreshing && <span className="spinner inline" role="img" aria-label="Đang cập nhật trạng thái review" title="Đang cập nhật trạng thái review" />}
            <span className="spacer" />
            {unreviewed.length > 0 && (
              <button
                type="button"
                className="sm"
                disabled={!settled}
                title={settled ? undefined : waitHint}
                onClick={() => pick(() => (allOn ? new Set() : new Set(unreviewed.slice(0, batchMax).map((c) => c.sha))))}
              >
                {allOn ? "Bỏ chọn hết" : `Chọn ${Math.min(unreviewed.length, batchMax)} chưa review`}
              </button>
            )}
            {reviewable.length > unreviewed.length && (
              // Reviewed ones too: sending them asks for a confirmation that counts them by verdict.
              <button
                type="button"
                className="sm"
                disabled={!settled}
                title={
                  settled ? "Gồm cả commit đã có kết quả (review lại thành lần mới); commit bị bỏ qua không được chọn" : waitHint
                }
                onClick={() => pick(() => (allPicked ? new Set() : new Set(reviewable.slice(0, batchMax).map((c) => c.sha))))}
              >
                {allPicked ? "Bỏ chọn tất cả" : `Chọn tất cả ${Math.min(reviewable.length, batchMax)} (cả đã review)`}
              </button>
            )}
            {search.refreshError && <span className="error small">Không làm mới được: {search.refreshError.message}</span>}
            {linkNote && (
              <span className="muted small" role="status">
                {linkNote}
              </span>
            )}
          </div>
          {phase === "error" && (
            <div style={{ padding: "0 18px" }}>
              <Alert tone="error">
                Tìm tới đây thì lỗi: {search.error?.message}. Các commit đã tìm thấy vẫn chọn được.{" "}
                <button type="button" className="sm" onClick={again}>
                  Tìm tiếp
                </button>
              </Alert>
            </div>
          )}
          {list.commits.length === 0 ? (
            phase === "searching" ? (
              <div className="rq-panel-state">
                <Loading>Chưa thấy commit nào khớp, đang đọc tiếp…</Loading>
              </div>
            ) : phase === "done" && bySha ? (
              <EmptyState icon="inbox" title="Commit này không thuộc phạm vi review của bạn">
                Bạn review được việc của mình; người quản lý dự án và admin review được mọi người.
              </EmptyState>
            ) : phase === "done" ? (
              <EmptyState icon="inbox" title="Không có commit nào khớp bộ lọc">
                Thử branch khác, khoảng thời gian rộng hơn, hoặc bỏ lọc người.
              </EmptyState>
            ) : (
              <EmptyState icon="inbox" title="Chưa thấy commit nào khớp trong phần đã đọc" />
            )
          ) : (
            <div className="table-wrap">
              <table className="commit-table">
                <thead>
                  <tr>
                    <th className="select-col">
                      <input
                        type="checkbox"
                        aria-label="Chọn mọi commit chưa review"
                        checked={allOn}
                        disabled={!settled || unreviewed.length === 0}
                        title={settled ? undefined : waitHint}
                        onChange={(e) =>
                          pick(() => (e.target.checked ? new Set(unreviewed.slice(0, batchMax).map((c) => c.sha)) : new Set()))
                        }
                      />
                    </th>
                    <th>Commit</th>
                    <th>Tác giả</th>
                    <th>Khi nào</th>
                    <th className="num hide-sm">+ / −</th>
                    <th>Trạng thái</th>
                  </tr>
                </thead>
                <tbody>
                  {list.commits.slice(0, shown).map((c) => (
                    <tr key={c.sha} className={c.reviewable ? undefined : "muted"}>
                      <td className="select-col">
                        <input
                          type="checkbox"
                          aria-label={c.again ? `Review lại ${c.short_sha}` : `Chọn ${c.short_sha}`}
                          title={!settled ? waitHint : c.again ? "Đã review: chọn để review lại thành lần mới" : undefined}
                          checked={selected.has(c.sha)}
                          disabled={!settled || !c.reviewable}
                          onChange={(e) => toggle(c.sha, e.target.checked)}
                        />
                      </td>
                      <td>
                        {c.web_url ? (
                          <a href={c.web_url} target="_blank" rel="noreferrer" title="Mở commit trên GitLab">
                            <code>{c.short_sha}</code>
                          </a>
                        ) : (
                          <code>{c.short_sha}</code>
                        )}{" "}
                        <span title={c.title}>{c.title}</span>
                      </td>
                      <td>
                        {c.user_id ? (
                          <Link href={`/members/${c.user_id}`}>{c.user_name ?? c.author_name}</Link>
                        ) : (
                          <span className="muted" title="Chưa gắn với người nào trong CodePulse">
                            {c.author_name ?? "—"} <Icon name="alertCircle" size={12} />
                          </span>
                        )}
                        {!c.user_id && c.author_email && (
                          <>
                            {" "}
                            <LinkAuthor
                              email={c.author_email}
                              name={c.author_name}
                              onDone={(note) => {
                                setLinkNote(note);
                                reload();
                              }}
                            />
                          </>
                        )}
                      </td>
                      <td className="muted" title={c.authored_at ? dateTime(c.authored_at) : undefined}>
                        {c.authored_at ? relative(c.authored_at) : "—"}
                      </td>
                      <td className="num hide-sm">
                        <span className="good">+{c.additions ?? 0}</span> <span className="bad">−{c.deletions ?? 0}</span>
                      </td>
                      <td>
                        <StatusCell c={c} />
                        {c.again && selected.has(c.sha) && (
                          <>
                            {" "}
                            <Pill tone="warn" icon="sync">
                              Sẽ review lại
                            </Pill>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {(rest > 0 || phase === "searching") && (
                <div className="rq-more">
                  {rest > 0 && (
                    <button type="button" className="sm" onClick={() => setShown(shown + ROWS_AT_ONCE)}>
                      Hiện thêm {count(Math.min(ROWS_AT_ONCE, rest))} (còn {count(rest)})
                    </button>
                  )}
                  {phase === "searching" && <Loading>Đang tìm tiếp…</Loading>}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
