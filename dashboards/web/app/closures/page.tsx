"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";
import useSWRInfinite from "swr/infinite";

import { REVIEW_MENU, ReviewTabs } from "@/components/ReviewTabs";
import { DateRangePicker } from "@/components/DateRangePicker";
import { ClosureMcpMeta, ViaMcpBadge } from "@/components/ClosureMeta";
import { CommitList, SubmissionButton, hasSubmission } from "@/components/ClosureSubmission";
import { AcceptedRisks } from "@/components/AcceptedRisks";
import { CLOSED_AS, ConfirmSettle, OverrideClose, shortShas } from "@/components/FindingClose";
import { Icon, IconButton } from "@/components/icons";
import { Card, EmptyState, IdChip, Loading, Message, PageHeader, Pill, Segmented, SeverityBadge } from "@/components/ui";
import { ApiError, api, qs, useApi } from "@/lib/api";
import { CATEGORY_LABEL, dateTimeMin, localDay } from "@/lib/format";
import type { ClosureFacets, ClosureListItem } from "@/lib/types";

/**
 * "Đóng finding": critical/high findings closed because a later change fixed them.
 * - Chờ duyệt (managers, admins): requests of their teams' members waiting for a decision —
 *   "Chạy review" checks the commits (closes the finding if they fix it), "Từ chối" with a note.
 * - Lịch sử: every request and closing this person may see (their own work, their teams', all
 *   for an admin), filtered by status, way, severity, dự án, repo, member, period and text.
 * Each row opens to the whole story: the request, the decision, the result.
 */

interface Page {
  items: ClosureListItem[];
  next_cursor: string | null;
}

type Tab = "todo" | "history";

const STATUS: Record<string, { label: string; tone?: "good" | "bad" | "warn" | "info" }> = {
  pending: { label: "Chờ duyệt", tone: "info" },
  checking: { label: "Đang review", tone: "info" },
  proposed: { label: "Đề xuất chấp nhận rủi ro", tone: "warn" },
  unmet: { label: "Chưa đủ điều kiện · chờ quyết định", tone: "bad" },
  awaiting_merge: { label: "Chờ hợp nhất", tone: "info" },
  closed: { label: "Đã đóng", tone: "good" },
  rejected: { label: "Bị từ chối", tone: "bad" },
  failed: { label: "Chưa kiểm được", tone: "warn" },
  cancelled: { label: "Đã rút" },
  reopened: { label: "Mở lại", tone: "warn" },
};
/** Why a check left a request open (app/models/review.py CLOSURE_REASON_CODES). */
const REASON: Record<string, string> = {
  partial: "Mới xử lý một phần",
  unsure: "Model chưa đủ chắc chắn",
  not_fixed: "Commit chưa sửa lỗi",
  argument_unproven: "Phản biện chưa được code chứng minh",
  no_change: "Commit không có thay đổi xem được",
  too_large: "Thay đổi quá lớn",
  bad_commit: "Commit không hợp lệ",
  llm_refused: "Repo không cho dùng LLM ngoài",
};

/** The check found the finding already closed another way (app/models/review.py ALREADY_CLOSED). */
const ALREADY_CLOSED = "Finding đã được đóng trước khi kiểm";

/** The request's own outcome, in words (a moot request is not "withdrawn"). */
function requestLabel(c: ClosureListItem): string {
  if (c.status === "cancelled" && (c.reason ?? "").startsWith(ALREADY_CLOSED)) return "Không cần nữa (finding đã đóng trước)";
  return STATUS[c.status]?.label ?? c.status;
}

/** The finding's own state now, as the row shows it (`shown_status`). */
function FindingNow({ closure: c }: { closure: ClosureListItem }) {
  const shown = c.shown_status ?? c.status;
  const st = STATUS[shown] ?? { label: shown };
  const how = shown === "closed" ? (c.shown_closed_as ?? c.closed_as) : null;
  return (
    <Pill tone={st.tone}>
      {shown === "checking" && <span className="spinner inline" aria-hidden="true" />} {st.label}
      {how ? ` · ${CLOSED_AS[how] ?? how}` : ""}
      {c.status === "closed" && c.severity_before && c.severity_after ? ` (${c.severity_before} → ${c.severity_after})` : ""}
    </Pill>
  );
}

/**
 * The row's state (user 2026-11-06: the list must say what the finding's page says): a finding
 * closed now shows "Đã đóng · <how>", whatever became of this request; the request's own result
 * is told beside it when it differs.
 */
function RowState({ closure: c }: { closure: ClosureListItem }) {
  const shown = c.shown_status ?? c.status;
  return (
    <>
      <FindingNow closure={c} />
      {shown !== c.status && (
        <div className="muted small" title="Kết quả riêng của yêu cầu này; trạng thái trên là của finding hiện giờ">
          Yêu cầu này: {requestLabel(c)}
        </div>
      )}
    </>
  );
}
const KIND: Record<string, string> = {
  request: "Thành viên yêu cầu",
  auto: "Tự động sau review",
  admin: "Admin đóng tay",
  reopen: "Admin mở lại",
};

/** A request the decider may send to the check ("Chạy review", or again after a miss). */
function runnable(c: ClosureListItem): boolean {
  return !!(c.can_check ?? c.can_decide) && (c.status === "pending" || c.status === "failed" || c.status === "unmet");

}

/** A decider may confirm or refuse it now (docs/specs/36 §5: several at once). */
function settleable(c: ClosureListItem): boolean {
  return !!(c.can_settle ?? c.can_decide) && ["pending", "failed", "unmet", "awaiting_merge", "proposed"].includes(c.status);
}

interface RunManyOut {
  started: number[];
  failed: { id: number; error: string }[];
}

const EMPTY = { status: "", kind: "", severity: "", bp: "", repo: "", author: "", from: "", to: "", q: "", reason: "" };
type Filters = typeof EMPTY;

export default function ClosuresPage() {
  const facets = useApi<ClosureFacets>("/close-requests/facets");
  const [tab, setTab] = useState<Tab | null>(null);
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [sending, setSending] = useState(false);

  // Start where there is something to do: a decider with requests waiting lands on them.
  useEffect(() => {
    if (tab === null && facets.data) setTab(facets.data.can_decide && facets.data.todo > 0 ? "todo" : "history");
  }, [facets.data, tab]);
  // Typing in the search box filters after a short pause.
  useEffect(() => {
    const id = setTimeout(() => setFilters((f) => (f.q === query.trim() ? f : { ...f, q: query.trim() })), 350);
    return () => clearTimeout(id);
  }, [query]);

  const view = tab ?? "history";
  const base =
    tab === null
      ? null
      : `/close-requests${qs({
          view,
          kind: filters.kind,
          severity: filters.severity,
          reason_code: view === "todo" ? filters.reason : "",
          business_project_id: filters.bp,
          project_id: filters.repo,
          author_id: filters.author,
          from: filters.from,
          to: filters.to,
          q: filters.q,
        })}${statusParams(filters.status)}`;
  const pages = useSWRInfinite<Page, ApiError>(
    (index, previous) => {
      if (!base) return null;
      if (index === 0) return base;
      return previous?.next_cursor ? `${base}${base.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(previous.next_cursor)}` : null;
    },
    (path: string) => api.get<Page>(path),
    {
      keepPreviousData: true,
      shouldRetryOnError: (e: ApiError) => !e.status || e.status >= 500,
      // Follow checks until they end.
      refreshInterval: (loaded) => (loaded?.some((p) => p.items.some((c) => c.status === "checking")) ? 4000 : 0),
    },
  );
  const items = pages.data?.flatMap((p) => p.items) ?? [];
  const more = !!pages.data?.at(-1)?.next_cursor;
  const loadingMore = pages.isValidating && pages.size > (pages.data?.length ?? 0);
  const filtered = Object.values(filters).some(Boolean);
  const set = (key: keyof Filters, value: string) =>
    setFilters((f) => ({ ...f, [key]: value, ...(key === "bp" ? { repo: "" } : {}) }));
  const refresh = async () => {
    await Promise.all([pages.mutate(), facets.mutate()]);
  };

  // Several requests checked at once (user 2026-11-19), only on "Chờ duyệt".
  // docs/specs/36 §5: the same boxes answer several at once (confirm the proposals, or refuse).
  const selectable = view === "todo" ? items.filter((c) => runnable(c) || settleable(c)) : [];
  const picks = selectable.filter((c) => picked.has(c.id));
  const selected = picks.filter(runnable);
  const toConfirm = picks.filter((c) => settleable(c) && c.status === "proposed");
  const toRefuse = picks.filter(settleable);
  const decideMany = async (list: typeof picks, action: "confirm" | "reject") => {
    const note =
      action === "reject"
        ? window.prompt(`Từ chối ${list.length} yêu cầu đã chọn. Lý do gửi cho từng người yêu cầu (bắt buộc):`)
        : window.confirm(`Xác nhận ${list.length} đề xuất đã chọn theo đúng nhận định của bước kiểm? Điểm sẽ được tính lại.`)
          ? ""
          : null;
    if (note === null) return;
    const findingOf = new Map(list.map((c) => [c.id, c.finding.id]));
    setSending(true);
    try {
      const out = await api.post<{ decided: number[]; failed: { id: number; error: string }[] }>("/close-requests/decide", {
        action,
        note: note.trim() || null,
        ids: list.slice(0, 50).map((c) => c.id),
      });
      const why = out.failed
        .slice(0, 5)
        .map((x) => `finding #${findingOf.get(x.id) ?? x.id}: ${x.error}`)
        .join("; ");
      const did = action === "reject" ? "từ chối" : "xác nhận";
      setMessage(
        out.failed.length === 0
          ? `Đã ${did} ${out.decided.length} yêu cầu.`
          : `Đã ${did} ${out.decided.length} yêu cầu, ${out.failed.length} không làm được (${why}).`,
      );
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setPicked(new Set());
      setSending(false);
      await refresh();
    }
  };
  const allPicked = selectable.length > 0 && picks.length === selectable.length;
  const togglePick = (id: number) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const runMany = async () => {
    const ids = selected.map((c) => c.id);
    const findingOf = new Map(selected.map((c) => [c.id, c.finding.id]));
    if (!ids.length || !window.confirm(`Chạy AI review ${ids.length} yêu cầu? Mỗi yêu cầu là một lần gọi model (tốn ngân sách LLM).`)) return;
    setSending(true);
    const out: RunManyOut = { started: [], failed: [] };
    try {
      for (let i = 0; i < ids.length; i += 100) {
        const part = await api.post<RunManyOut>("/close-requests/run", { ids: ids.slice(i, i + 100) });
        out.started.push(...part.started);
        out.failed.push(...part.failed);
      }
      const why =
        out.failed
          .slice(0, 5)
          .map((x) => `finding #${findingOf.get(x.id) ?? x.id}: ${x.error}`)
          .join("; ") + (out.failed.length > 5 ? `; và ${out.failed.length - 5} yêu cầu khác` : "");
      setMessage(
        out.failed.length === 0
          ? `Đã gửi ${out.started.length} yêu cầu đi review; kết quả hiện ở đây sau ít phút.`
          : `Đã gửi ${out.started.length} yêu cầu đi review, ${out.failed.length} không chạy được (${why}).`,
      );
    } catch (e) {
      const done = out.started.length ? `Đã gửi ${out.started.length} yêu cầu; phần còn lại ` : "";
      setMessage(`${done}Không gửi được: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setPicked(new Set());
      setSending(false);
      await refresh();
    }
  };

  const f = facets.data;
  const repos = f ? (filters.bp ? f.repos.filter((r) => String(r.business_project_id) === filters.bp) : f.repos) : [];

  return (
    <>
      <PageHeader
        eyebrow={REVIEW_MENU}
        title="Đóng finding"
        subtitle="Critical/high đã được sửa ở commit sau: thành viên gửi yêu cầu kèm commit, lead hoặc manager của họ (hoặc admin) chạy review để kiểm, ngay tại đây hoặc trên trang review; đạt thì đóng. Đóng nhờ commit thì giữ mức và giữ điểm; đóng nhờ phản biện (chấp nhận rủi ro) thì hạ xuống medium/low và tính lại điểm. Không đạt thì ghi lý do."
        actions={
          f?.can_decide ? (
            <Segmented
              label="Xem"
              value={view}
              onChange={(v) => {
                setTab(v);
                setOpen(null);
                setPicked(new Set());
              }}
              options={[
                { value: "todo", label: `Chờ duyệt${f.todo ? ` · ${f.todo}` : ""}` },
                { value: "history", label: "Lịch sử" },
              ]}
            />
          ) : undefined
        }
      />
      <ReviewTabs current="/closures" />
      <Message text={message} onClose={() => setMessage(null)} />

      <ol className="closure-flow small muted" aria-label="Các bước">
        <li>
          <strong>1. Thành viên</strong> mở finding critical/high của mình ở trang review, bấm “Yêu cầu đóng”, dán mã hoặc
          link các commit đã sửa.
        </li>
        <li>
          <strong>2. Lead, manager của tác giả hoặc admin</strong> xem yêu cầu ở tab “Chờ duyệt” (hoặc ngay trên finding ở trang review), bấm “Chạy review” (hoặc từ chối kèm lý do). Người gửi không tự duyệt được yêu cầu của mình. Bước kiểm xem diff của các commit và code hiện tại của file chứa finding trên nhánh mặc định: dòng lỗi đã bị xoá ở commit khác hay code đã viết lại thì code hiện tại đủ chứng minh, không cần tìm đúng commit.
        </li>
        <li>
          <strong>3. Kết quả</strong>: đạt thì finding được đóng; chưa đạt thì lý do hiện ở đây và dưới finding, và yêu cầu nằm lại ở “Chờ duyệt” để người duyệt quyết: vẫn đóng (ghi lý do), chạy lại hoặc từ chối. Commit sửa chưa vào nhánh mặc định thì yêu cầu ở trạng thái “Chờ hợp nhất”: chưa kiểm, chưa cần ai duyệt; commit vào nhánh mặc định là hệ thống tự kiểm.
        </li>
      </ol>

      {view === "todo" && f && Object.keys(f.todo_reasons ?? {}).length > 0 && (
        <div className="toolbar filters">
          <label className="filter">
            <span className="small muted">Lý do chưa đạt</span>
            <select
              value={filters.reason}
              onChange={(e) => {
                set("reason", e.target.value);
                setPicked(new Set());
              }}
            >
              <option value="">Mọi lý do</option>
              {Object.entries(f.todo_reasons ?? {}).map(([code, n]) => (
                <option key={code} value={code}>
                  {REASON[code] ?? code} · {n}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      {!!f?.awaiting_merge && (
        <p className="small muted" style={{ margin: "0 0 12px" }}>
          {f.awaiting_merge} yêu cầu đang chờ commit vào nhánh mặc định, chưa cần duyệt.{" "}
          <button
            className="link"
            onClick={() => {
              setTab("history");
              setFilters({ ...EMPTY, status: "awaiting_merge" });
              setQuery("");
            }}
          >
            Xem danh sách
          </button>
        </p>
      )}

      {view === "history" && (
        <div className="toolbar filters">
          <label className="filter search">
            <span className="small muted">Tìm</span>
            <input
              type="search"
              value={query}
              placeholder="Tiêu đề, file, mã commit"
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Tìm theo tiêu đề finding, file hoặc mã commit"
            />
          </label>
          <label className="filter">
            <span className="small muted">Trạng thái</span>
            <select value={filters.status} onChange={(e) => set("status", e.target.value)}>
              <option value="">Mọi trạng thái</option>
              <option value="waiting">Đang chờ (chờ duyệt, đang review, chờ xác nhận, chưa đủ điều kiện, chờ hợp nhất)</option>
              <option value="unmet">Chưa đủ điều kiện, chờ quyết định</option>
              <option value="awaiting_merge">Chờ hợp nhất</option>
              <option value="closed">Đã đóng</option>
              <option value="rejected">Bị từ chối</option>
              <option value="failed">Chưa kiểm được</option>
              <option value="cancelled">Đã rút</option>
              <option value="reopened">Mở lại</option>
            </select>
          </label>
          <label className="filter">
            <span className="small muted">Cách đóng</span>
            <select value={filters.kind} onChange={(e) => set("kind", e.target.value)}>
              <option value="">Mọi cách</option>
              {Object.entries(KIND).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="filter">
            <span className="small muted">Mức</span>
            <select value={filters.severity} onChange={(e) => set("severity", e.target.value)}>
              <option value="">Critical và high</option>
              <option value="critical">Chỉ critical</option>
              <option value="high">Chỉ high</option>
            </select>
          </label>
          {f && f.business_projects.length > 1 && (
            <label className="filter">
              <span className="small muted">Dự án</span>
              <select value={filters.bp} onChange={(e) => set("bp", e.target.value)}>
                <option value="">Mọi dự án</option>
                {f.business_projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {repos.length > 1 && (
            <label className="filter">
              <span className="small muted">Repo</span>
              <select value={filters.repo} onChange={(e) => set("repo", e.target.value)}>
                <option value="">Mọi repo</option>
                {repos.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.path}
                  </option>
                ))}
              </select>
            </label>
          )}
          {f && f.authors.length > 1 && (
            <label className="filter">
              <span className="small muted">Thành viên</span>
              <select value={filters.author} onChange={(e) => set("author", e.target.value)}>
                <option value="">Mọi thành viên</option>
                {f.authors.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name ?? `#${a.id}`}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="filter">
            <span className="small muted" aria-hidden="true">
              Thời gian
            </span>
            <DateRangePicker
              label="Thời gian"
              showLabel={false}
              clearable
              value={{ from: filters.from, to: filters.to }}
              max={localDay()}
              onChange={(r) => setFilters((f) => ({ ...f, from: r.from, to: r.to }))}
            />
          </div>
          {filtered && (
            <button
              className="ghost"
              onClick={() => {
                setFilters(EMPTY);
                setQuery("");
              }}
            >
              Bỏ lọc
            </button>
          )}
        </div>
      )}

      {!pages.data ? (
        <Loading error={pages.error ?? facets.error} rows={5} />
      ) : items.length === 0 ? (
        <Card>
          <EmptyState icon="checkCircle" tone={view === "todo" ? "good" : undefined} title={emptyTitle(view, filtered)}>
            {view === "history" && !filtered
              ? "Thành viên yêu cầu đóng finding critical/high của mình ở trang review, kèm các commit đã sửa."
              : undefined}
          </EmptyState>
        </Card>
      ) : (
        <Card flush>
          {selectable.length > 0 && (
            <div className={`closure-selbar${picks.length ? " selecting" : ""}`}>
              <label className="closure-selbar-check">
                <input
                  type="checkbox"
                  checked={allPicked}
                  ref={(el) => {
                    if (el) el.indeterminate = picks.length > 0 && !allPicked;
                  }}
                  onChange={() => setPicked(allPicked ? new Set() : new Set(selectable.map((c) => c.id)))}
                  aria-label="Chọn mọi yêu cầu chạy review được"
                />
                {picks.length ? (
                  <span>
                    Đã chọn <strong>{picks.length}</strong> / {selectable.length}
                  </span>
                ) : (
                  <span className="muted small">Chọn nhiều yêu cầu để chạy AI review, xác nhận hoặc từ chối một lần</span>
                )}
              </label>
              {picks.length > 0 && (
                <div className="closure-selbar-actions">
                  <button type="button" className="sm ghost" onClick={() => setPicked(new Set())} disabled={sending}>
                    Bỏ chọn
                  </button>
                  {toConfirm.length > 0 && (
                    <button type="button" className="sm" onClick={() => void decideMany(toConfirm, "confirm")} disabled={sending}>
                      Xác nhận {toConfirm.length} đề xuất
                    </button>
                  )}
                  {toRefuse.length > 0 && (
                    <button type="button" className="sm" onClick={() => void decideMany(toRefuse, "reject")} disabled={sending}>
                      Từ chối {toRefuse.length}
                    </button>
                  )}
                  {selected.length > 0 && (
                    <button type="button" className="sm primary" onClick={() => void runMany()} disabled={sending}>
                      {sending ? "Đang gửi…" : `Chạy AI review ${selected.length}`}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
          <div className="table-wrap">
            <table className="closures">
              <thead>
                <tr>
                  {selectable.length > 0 && (
                    <th className="check-col">
                      <span className="visually-hidden">Chọn</span>
                    </th>
                  )}
                  <th>Finding</th>
                  <th>Thành viên</th>
                  <th>Cách đóng</th>
                  <th>Trạng thái</th>
                  <th aria-label="Chi tiết" />
                </tr>
              </thead>
              <tbody>
                {items.map((c) => {
                  const st = STATUS[c.status] ?? { label: c.status };
                  const expanded = open === c.id;
                  return (
                    <Fragment key={c.id}>
                      <tr className={expanded ? "open" : undefined}>
                        {selectable.length > 0 && (
                          <td className="check-col">
                            {(runnable(c) || settleable(c)) && (
                              <input
                                type="checkbox"
                                checked={picked.has(c.id)}
                                onChange={() => togglePick(c.id)}
                                aria-label={`Chọn yêu cầu đóng finding #${c.finding.id}`}
                              />
                            )}
                          </td>
                        )}
                        <td style={{ whiteSpace: "normal", minWidth: 260 }}>
                          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                            <SeverityBadge severity={c.finding.severity} />
                            {c.can_open_review ? (
                              <Link href={`/reviews/${c.finding_review_id}#finding-${c.finding.id}`}>{c.finding.title ?? `Finding #${c.finding.id}`}</Link>
                            ) : (
                              <strong>{c.finding.title ?? `Finding #${c.finding.id}`}</strong>
                            )}
                            {/* At the end of the title, as on the Critical Board. */}
                            <IdChip id={c.finding.id} />
                          </div>
                          <div className="muted small">
                            {c.repo?.path ?? "—"}
                            {c.finding.file_path && (
                              <>
                                {" · "}
                                <code>
                                  {c.finding.file_path}
                                  {c.finding.line_start ? `:${c.finding.line_start}` : ""}
                                </code>
                              </>
                            )}
                          </div>
                        </td>
                        <td>{c.author?.name ?? "—"}</td>
                        <td>
                          {KIND[c.kind] ?? c.kind}
                          {c.shas.length > 0 && (
                            <div className="small">
                              <code title={c.shas.join("\n")}>{shortShas(c.shas)}</code>
                            </div>
                          )}
                          {hasSubmission(c) && (
                            <div>
                              <SubmissionButton closure={c} />
                            </div>
                          )}
                          {c.via === "system" && <div className="small muted">Hệ thống quét lại định kỳ</div>}
                          {c.via === "mcp" && (
                            <div className="small">
                              <ViaMcpBadge closure={c} />
                            </div>
                          )}
                        </td>
                        <td>
                          <RowState closure={c} />
                          <div className="muted small">{dateTimeMin(c.decided_at ?? c.created_at)}</div>
                        </td>
                        <td style={{ width: 44 }}>
                          <IconButton
                            icon={expanded ? "chevronUp" : "chevronDown"}
                            label={expanded ? "Thu gọn" : "Xem chi tiết"}
                            aria-expanded={expanded}
                            onClick={() => setOpen(expanded ? null : c.id)}
                          />
                        </td>
                      </tr>
                      {expanded && (
                        <tr className="closure-detail">
                          <td colSpan={selectable.length > 0 ? 6 : 5}>
                            <Detail closure={c} onDone={refresh} onMessage={setMessage} />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
          {more && (
            <div style={{ padding: "12px 18px" }}>
              <button onClick={() => void pages.setSize((pages.data?.length ?? 0) + 1)} disabled={loadingMore}>
                {loadingMore ? "Đang tải…" : "Tải thêm"}
              </button>
            </div>
          )}
        </Card>
      )}
      {f && f.business_projects.length > 0 && <AcceptedRisks projects={f.business_projects} />}
    </>
  );
}

/** "waiting" groups the two in-flight states. */
function statusParams(status: string): string {
  if (!status) return "";
  const list = status === "waiting" ? ["pending", "checking", "proposed", "unmet", "awaiting_merge"] : [status];
  return list.map((s) => `&status=${s}`).join("");
}

function emptyTitle(view: Tab, filtered: boolean): string {
  if (view === "todo") return "Không có yêu cầu nào chờ bạn duyệt";
  return filtered ? "Không có mục nào khớp bộ lọc" : "Chưa có finding nào được yêu cầu đóng hay được đóng";
}

/** The story of one row: request, decision, result; and the decider's buttons. */
function Detail({
  closure: c,
  onDone,
  onMessage,
}: {
  closure: ClosureListItem;
  onDone: () => Promise<void>;
  onMessage: (text: string) => void;
}) {
  const [refusing, setRefusing] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  // docs/specs/21 §18: each button by its own right (an older server: can_decide for all).
  // Waiting for its merge: a decider may refuse it, or have it checked on the default branch
  // as it is (a squash or rebase merge puts the fix there under another hash).
  const awaitingMerge = c.status === "awaiting_merge";
  const waiting = c.status === "pending" || c.status === "failed" || c.status === "unmet" || awaitingMerge;
  const runs = !!(c.can_check ?? c.can_decide) && waiting;
  const refuses = !!(c.can_settle ?? c.can_decide) && waiting;
  // The check found it not good enough: the decider may still close the finding, with a reason.
  const overridable = !!(c.can_override ?? c.can_decide) && c.status === "unmet";
  const confirmable = !!(c.can_settle ?? c.can_decide) && c.status === "proposed";
  const decidable = runs || refuses || overridable;
  const refusedByPerson = c.status === "rejected" && (c.reason ?? "").startsWith("Từ chối:");
  // Refused after the check found it not good enough (the API keeps the check's reason after this).
  const refusedAfterCheck = refusedByPerson && (c.reason ?? "").includes("\nKết quả kiểm:");

  async function act(path: string, body: unknown, done: string) {
    setBusy(true);
    setError(null);
    try {
      await api.post(path, body);
      onMessage(done);
      await onDone();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const st = STATUS[c.status] ?? { label: c.status };
  return (
    <div className="closure-story">
      <div className="closure-finding small">
        <span className="muted">{CATEGORY_LABEL[c.finding.category] ?? c.finding.category}</span>
        {c.business_project && <span className="muted"> · dự án {c.business_project.name}</span>}
        {c.finding.message && <p style={{ margin: "4px 0 0" }}>{c.finding.message}</p>}
      </div>
      <ol className="closure-timeline">
        <li>
          <span className="step-dot" aria-hidden="true">
            <Icon name={c.kind === "auto" ? "sync" : "user"} size={14} />
          </span>
          <div>
            <div className="step-title">{firstStep(c)}</div>
            <div className="muted small">{dateTimeMin(c.created_at)}</div>
            {c.shas.length > 0 && (
              <div className="small">
                Commit ({c.shas.length}):
                <CommitList shas={c.shas} repoUrl={c.repo?.web_url} repoKind={c.repo?.kind} />
              </div>
            )}
            {c.kind === "auto" && c.review_id && (
              <div className="small">
                Từ <Link href={`/reviews/${c.review_id}`}>review #{c.review_id}</Link>
              </div>
            )}
            {c.argument && (
              <blockquote className="closure-argument small">
                <strong>Phản biện:</strong> {c.argument}
              </blockquote>
            )}
            {c.note && (
              <div className="small closure-text">
                <strong>Ghi chú:</strong> {c.note}
              </div>
            )}
            <ClosureMcpMeta closure={c} />
          </div>
        </li>
        {c.kind === "request" && (
          <li>
            <span className="step-dot" aria-hidden="true">
              <Icon name="scale" size={14} />
            </span>
            <div>
              <div className="step-title">
                {c.status === "pending"
                  ? c.can_cancel
                    ? "Chờ lead, manager hoặc admin duyệt (bạn không tự duyệt yêu cầu của mình)"
                    : "Chờ lead, manager hoặc admin duyệt"
                  : c.status === "cancelled"
                    ? (c.reason ?? "").startsWith(ALREADY_CLOSED)
                      ? "Không kiểm: finding đã được đóng trước đó"
                      : "Người gửi đã rút yêu cầu"
                    : refusedAfterCheck
                      ? `${c.decided_by_name ?? "Người duyệt"} chạy review, chưa đạt, rồi từ chối`
                      : refusedByPerson
                        ? `${c.decided_by_name ?? "Người duyệt"} từ chối, không chạy review`
                      : `${
                          c.decided_by_name ??
                          // An MCP request is checked by the system as soon as it is saved
                          // (no decider pressed "Chạy review").
                          (c.via === "mcp" && c.decided_by === null ? "Hệ thống tự động" : "Người duyệt")
                        } chạy review ${[c.shas.length ? "các commit" : "", c.argument ? "phản biện" : ""].filter(Boolean).join(" và ")}`}
              </div>
              {c.decided_at && c.status !== "pending" && <div className="muted small">{dateTimeMin(c.decided_at)}</div>}
            </div>
          </li>
        )}
        <li>
          <span className="step-dot" aria-hidden="true">
            <Icon name={c.status === "closed" ? "checkCircle" : c.status === "checking" ? "sync" : "info"} size={14} />
          </span>
          <div>
            <div className="step-title">
              Kết quả của yêu cầu:{" "}
              <Pill tone={st.tone}>
                {requestLabel(c)}
                {c.status === "closed" && c.closed_as ? ` · ${CLOSED_AS[c.closed_as]}` : ""}
                {c.severity_before && c.severity_after ? ` (${c.severity_before} → ${c.severity_after})` : ""}
              </Pill>
            </div>
            {(c.shown_status ?? c.status) !== c.status && (
              <div className="small">
                Finding hiện giờ: <FindingNow closure={c} />
              </div>
            )}
            {c.status === "checking" && <div className="muted small">Đang lấy diff và hỏi model, thường dưới 1 phút…</div>}
            {c.status === "proposed" && c.via === "system" && (
              <div className="small">
                Hệ thống quét lại định kỳ: lỗi không còn thấy trên nhánh mặc định. Không ai gửi yêu cầu này; finding chỉ
                được đóng (“Đã sửa”, giữ mức và điểm) khi bạn xác nhận. Từ chối thì hệ thống không đề xuất lại.
              </div>
            )}
            {c.status === "proposed" && c.via !== "system" && (
              <div className="small">
                Model thấy phản biện được code hiện tại chứng minh. Finding chỉ được đóng (“Chấp nhận rủi ro”) khi manager
                hoặc admin xác nhận: hãy mở file bằng chứng trên GitLab và chắc đó là cấu hình đang chạy thật.
              </div>
            )}
            {c.status === "unmet" && (
              <div className="small">
                {c.can_decide
                  ? "Kiểm chưa đạt. Bạn quyết: vẫn đóng finding (ghi lý do), chạy review lại, hoặc từ chối."
                  : "Kiểm chưa đạt; chờ lead, manager hoặc admin quyết: vẫn đóng, chạy lại hoặc từ chối."}
              </div>
            )}
            {c.reason && (
              <div className="small" style={{ whiteSpace: "pre-line" }}>
                {c.reason}
              </div>
            )}
            {c.evidence && (
              <div className="small">
                Chỗ sửa: <code>{c.evidence}</code>
              </div>
            )}
            {c.cost_usd != null && <div className="muted small">Chi phí kiểm: ${c.cost_usd.toFixed(4)}</div>}
          </div>
        </li>
      </ol>

      {confirmable && !refusing && (
        <div style={{ marginTop: 12 }}>
          <ConfirmSettle
            closure={c}
            severity={c.finding.severity}
            canLowerFar={!!c.can_lower_far}
            onDone={async (m) => {
              onMessage(m);
              await onDone();
            }}
          />
        </div>
      )}
      {overridable && closing && (
        <div style={{ marginTop: 12 }}>
          <OverrideClose
            closure={c}
            severity={c.finding.severity}
            canLowerFar={!!c.can_lower_far}
            onCancel={() => setClosing(false)}
            onDone={async (m) => {
              onMessage(m);
              await onDone();
            }}
          />
        </div>
      )}
      {(decidable || confirmable || c.can_cancel) && !closing && (
        <div className="toolbar" style={{ marginTop: 12 }}>
          {overridable && !refusing && (
            <button className="primary" disabled={busy} onClick={() => setClosing(true)}>
              Đóng finding
            </button>
          )}
          {runs && (
            <button
              className={overridable || awaitingMerge ? undefined : "primary"}
              disabled={busy}
              title={awaitingMerge ? "Dùng khi commit đã vào nhánh mặc định dưới mã khác (squash, rebase): kiểm trên code hiện tại của nhánh mặc định." : undefined}
              onClick={() => act(`/close-requests/${c.id}/run`, undefined, "Đã gửi đi review; kết quả hiện ở đây sau ít phút.")}
            >
              {awaitingMerge ? "Kiểm trên nhánh mặc định" : c.status === "pending" ? "Chạy review" : "Chạy review lại"}
            </button>
          )}
          {(refuses || confirmable) && !refusing && (
            <button disabled={busy} onClick={() => setRefusing(true)}>
              Từ chối
            </button>
          )}
          {c.can_cancel && (
            <button className="ghost" disabled={busy} onClick={() => act(`/close-requests/${c.id}/cancel`, undefined, "Đã rút yêu cầu.")}>
              Rút yêu cầu
            </button>
          )}
        </div>
      )}
      {refusing && (
        <form
          style={{ display: "grid", gap: 8, maxWidth: 520 }}
          onSubmit={(e) => {
            e.preventDefault();
            void act(`/close-requests/${c.id}/reject`, { note: note.trim() }, "Đã từ chối yêu cầu.");
          }}
        >
          <label htmlFor={`refuse-${c.id}`} style={{ fontWeight: 600 }}>
            Lý do từ chối (người gửi sẽ thấy)
          </label>
          <textarea id={`refuse-${c.id}`} rows={2} value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
          <div style={{ display: "flex", gap: 8 }}>
            <button className="primary sm" type="submit" disabled={busy || note.trim().length < 5}>
              Từ chối
            </button>
            <button className="sm" type="button" onClick={() => setRefusing(false)} disabled={busy}>
              Huỷ
            </button>
          </div>
        </form>
      )}
      {error && (
        <p className="error small" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

function firstStep(c: ClosureListItem): string {
  if (c.kind === "auto") return "Tự động: review của một commit sau thấy lỗi đã được sửa";
  if (c.kind === "admin") return `${c.requested_by_name ?? "Admin"} đóng thủ công`;
  if (c.kind === "reopen") return `${c.requested_by_name ?? "Admin"} mở lại finding`;
  return `${c.requested_by_name ?? "Thành viên"} gửi yêu cầu đóng`;
}

/** "#123" and a small copy button: the finding's id, e.g. for get_finding in Claude Code. */

