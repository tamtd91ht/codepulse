"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { type DayRange, DateRangePicker } from "@/components/DateRangePicker";
import { REVIEW_MENU, ReviewTabs } from "@/components/ReviewTabs";
import { Card, EmptyState, ExternalLink, IdChip, Loading, PageHeader, Pill, SeverityBadge } from "@/components/ui";
import { api, qs, scopeOf, useApi } from "@/lib/api";
import { date, localDay, shiftDays } from "@/lib/format";
import type { BoardFinding, Me, Page, Team } from "@/lib/types";

type Level = "" | "critical" | "high";

/**
 * What a dashboard count links here with (lib/api boardLink): one severity, a dự án, repo, team
 * or person, and for "new in the period" counts the period's [from, to) with status=any (dự án
 * numbers) or status=counted (team and person numbers).
 */
interface Scope {
  severity: Level;
  bp: string;
  bpName: string;
  repoId: string;
  repo: string;
  team: string;
  teamName: string;
  userId: string;
  userName: string;
  status: string;
  from: string;
  to: string;
  period: string;
}

const NO_SCOPE: Scope = {
  severity: "",
  bp: "",
  bpName: "",
  repoId: "",
  repo: "",
  team: "",
  teamName: "",
  userId: "",
  userName: "",
  status: "",
  from: "",
  to: "",
  period: "",
};

function readScope(): Scope {
  const p = new URLSearchParams(window.location.search);
  const severity = p.get("severity");
  const status = p.get("status");
  return {
    severity: severity === "critical" || severity === "high" ? severity : "",
    bp: p.get("bp") ?? "",
    bpName: p.get("bp_name") ?? "",
    repoId: p.get("repo_id") ?? "",
    repo: p.get("repo") ?? "",
    team: p.get("team") ?? "",
    teamName: p.get("team_name") ?? "",
    userId: p.get("user") ?? "",
    userName: p.get("user_name") ?? "",
    status: status === "any" || status === "counted" ? status : "",
    from: p.get("from") ?? "",
    to: p.get("to") ?? "",
    period: p.get("period") ?? "",
  };
}

const STATUS_LABEL: Record<string, string> = {
  fixed: "Đã sửa",
  disputed: "Đang khiếu nại",
  accepted_risk: "Chấp nhận rủi ro",
  false_positive: "Không phải lỗi",
};

/** Where a finding stands (docs/specs/36 §4): the board says who has the next move. */
const PROCESS: Record<string, { label: string; tone: "good" | "bad" | "warn" | "info" }> = {
  open: { label: "Chưa xử lý", tone: "bad" },
  disputed: { label: "Đang khiếu nại", tone: "info" },
  close_pending: { label: "Đã gửi yêu cầu đóng", tone: "info" },
  awaiting_merge: { label: "Chờ hợp nhất", tone: "info" },
  proposed: { label: "Chờ lead xác nhận đóng", tone: "warn" },
  fixed: { label: "Đã sửa", tone: "good" },
  accepted_risk: { label: "Chấp nhận rủi ro", tone: "good" },
  false_positive: { label: "Không phải lỗi", tone: "good" },
};

const ALL_TIME: DayRange = { from: "", to: "" };

/** The days a [from, to) pair of instants covers, in the viewer's time zone ("": all time). */
function daysOf(scope: Scope | null): DayRange {
  if (!scope?.from) return ALL_TIME;
  const to = scope.to ? new Date(Date.parse(scope.to) - 1) : new Date();
  return { from: localDay(new Date(scope.from)), to: localDay(to) };
}

/** Every open critical/high finding (docs/specs/10 "Critical Board"). */
export default function CriticalBoard() {
  const [scope, setScope] = useState<Scope | null>(null);
  const [team, setTeam] = useState("");
  const [person, setPerson] = useState("");
  const [project, setProject] = useState("");
  // The link's filters are read once on arrival (not with useSearchParams: no Suspense boundary).
  useEffect(() => {
    const read = readScope();
    setScope(read);
    setProject(read.repo);
    setTeam(read.team);
    setPerson(read.userId);
  }, []);
  const { data: teams } = useApi<Team[]>("/teams/visible");
  const { data: me } = useApi<Me>("/auth/me");
  const severities = scope?.severity ? [scope.severity] : ["critical", "high"];
  const path =
    scope &&
    `/findings${qs({
      team_id: team,
      limit: 200,
      business_project_id: scope.bp,
      project_id: scope.repoId,
      user_id: scope.userId,
      // Not in a period's count: everything still to deal with, disputed included.
      status: scope.status || "unresolved",
      found_from: scope.from,
      found_to: scope.to,
    })}${severities.map((s) => `&severity=${s}`).join("")}`;
  const { data, error } = useApi<Page<BoardFinding>>(path, { keepPreviousData: true });
  // Pages after the first 200, for the query they were loaded with.
  const [more, setMore] = useState<{ path: string; items: BoardFinding[]; cursor: string | null } | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const extra = more && more.path === path ? more : null;
  const cursor = extra ? extra.cursor : (data?.next_cursor ?? null);
  const loadMore = async () => {
    if (!path || !cursor) return;
    setLoadingMore(true);
    try {
      const page = await api.get<Page<BoardFinding>>(`${path}&cursor=${encodeURIComponent(cursor)}`);
      setMore({ path, items: [...(extra?.items ?? []), ...page.items], cursor: page.next_cursor });
    } finally {
      setLoadingMore(false);
    }
  };

  const rows = [...(data?.items ?? []), ...(extra?.items ?? [])]
    .filter((f) => !person || String(f.author_user_id) === person)
    .filter((f) => !project || f.project === project)
    // A leaked secret first, then what is furthest past its deadline, then the oldest.
    .sort(
      (a, b) =>
        Number(!!b.needs_rotation) - Number(!!a.needs_rotation) ||
        (b.overdue_days ?? 0) - (a.overdue_days ?? 0) ||
        b.age_days - a.age_days,
    );
  const overdue = rows.filter((f) => (f.overdue_days ?? 0) > 0).length;
  const rotate = rows.filter((f) => f.needs_rotation).length;
  // The same problem reported by several reviews (file and title): one root, counted once.
  const rootOf = (f: BoardFinding) => `${f.project}\u0000${f.file_path}\u0000${f.title}`;
  const roots = new Map<string, number>();
  for (const f of rows) roots.set(rootOf(f), (roots.get(rootOf(f)) ?? 0) + 1);
  const tally = (key: (f: BoardFinding) => string | null) =>
    [...rows.reduce((m, f) => m.set(key(f) ?? "—", (m.get(key(f) ?? "—") ?? 0) + 1), new Map<string, number>())]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 6);
  const people = [
    ...new Map([
      // The person a link came for stays selectable even with nothing listed.
      ...(scope?.userId ? [[Number(scope.userId), scope.userName || null] as const] : []),
      ...(data?.items ?? []).filter((f) => f.author_user_id !== null).map((f) => [f.author_user_id, f.author] as const),
    ]).entries(),
  ];
  const projects = [...new Set([...(data?.items ?? []).map((f) => f.project), ...(project ? [project] : [])])].sort();
  const critical = rows.filter((f) => f.severity === "critical").length;
  const scoped = !!scope && (scope.bp !== "" || scope.team !== "" || scope.userId !== "" || scope.from !== "" || scope.severity !== "");
  const filtering = !!(team || person || project) || scoped;
  const found = scope?.status === "any" || scope?.status === "counted";
  const level = scope?.severity || "critical / high";
  // The URL keeps the level, so a reload or a copied link shows the same list.
  const setLevel = (severity: Level) => {
    const url = new URL(window.location.href);
    if (severity) url.searchParams.set("severity", severity);
    else url.searchParams.delete("severity");
    window.history.replaceState(null, "", url);
    setScope((s) => (s ? { ...s, severity } : s));
  };
  // The commit-time filter (user 2026-11-06): days in the viewer's time zone, sent as the
  // [from, to) instants the dashboards' links use; kept in the URL like the level.
  const setRange = (range: DayRange) => {
    const url = new URL(window.location.href);
    url.searchParams.delete("period");
    if (range.from && range.to) {
      const from = new Date(`${range.from}T00:00:00`).toISOString();
      const to = new Date(`${shiftDays(range.to, 1)}T00:00:00`).toISOString();
      url.searchParams.set("from", from);
      url.searchParams.set("to", to);
      window.history.replaceState(null, "", url);
      setScope((s) => (s ? { ...s, from, to, period: "" } : s));
    } else {
      // Without a period, "found in the period" means nothing: back to the open findings.
      for (const key of ["from", "to", "status"]) url.searchParams.delete(key);
      window.history.replaceState(null, "", url);
      setScope((s) => (s ? { ...s, from: "", to: "", period: "", status: "" } : s));
    }
  };
  const setRepo = (repo: string) => {
    // The link's repo filter is applied by the server; picking another one is local.
    setProject(repo);
    setScope((s) => (s && s.repoId ? { ...s, repoId: "" } : s));
  };
  const setUser = (userId: string) => {
    // Like the repo: the link's person is filtered by the server, another pick is local.
    setPerson(userId);
    setScope((s) => (s && s.userId ? { ...s, userId: "" } : s));
  };
  const clear = () => {
    setTeam("");
    setPerson("");
    setProject("");
    setScope(NO_SCOPE);
    window.history.pushState(null, "", "/critical");
  };

  return (
    <>
      <PageHeader
        eyebrow={REVIEW_MENU}
        title={found ? `Finding ${level} mới${scope?.period ? ` · ${scope.period}` : ""}` : `Finding ${level} đang mở`}
        subtitle={[
          scope?.bpName ? `Dự án ${scope.bpName}${project ? ` · repo ${project}` : ""}.` : null,
          scope?.teamName && scope.team !== "" && team === scope.team ? `Team ${scope.teamName}.` : null,
          scope?.userName && scope.userId !== "" && person === scope.userId ? `Của ${scope.userName}.` : null,
          scope?.status === "counted"
            ? "Tìm thấy trong kỳ, tính như chỉ số team/thành viên: bỏ finding đã duyệt là không phải lỗi, tính theo team của người viết vào ngày review. Chỉ số được tổng hợp định kỳ, danh sách thì cập nhật ngay nên có thể lệch nếu có thay đổi sau lần tổng hợp gần nhất."
            : found
            ? "Tìm thấy trong kỳ, kể cả đã sửa hoặc khiếu nại sau đó."
            : "Cần thu hồi secret xếp đầu, rồi quá hạn lâu nhất. Gồm cả finding đang khiếu nại hoặc chờ đóng. Bấm vào vấn đề để xem review và trích đoạn code.",
        ]
          .filter(Boolean)
          .join(" ")}
        actions={
          data && (
            <>
              {scope?.severity !== "high" && <Pill tone={critical ? "bad" : "good"}>{critical} critical</Pill>}
              {scope?.severity !== "critical" && (
                <Pill tone={rows.length - critical ? "warn" : "good"}>{rows.length - critical} high</Pill>
              )}
              {!found && overdue > 0 && <Pill tone="bad">{overdue} quá hạn</Pill>}
              {!found && rotate > 0 && <Pill tone="bad">{rotate} cần thu hồi secret</Pill>}
            </>
          )
        }
      />
      <ReviewTabs current="/critical" />
      <div className="toolbar">
        <select value={scope?.severity ?? ""} onChange={(e) => setLevel(e.target.value as Level)} aria-label="Lọc theo mức">
          <option value="">Critical và high</option>
          <option value="critical">Chỉ critical</option>
          <option value="high">Chỉ high</option>
        </select>
        <select value={team} onChange={(e) => setTeam(e.target.value)} aria-label="Lọc theo team">
          <option value="">Mọi team</option>
          {teams?.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        <select value={project} onChange={(e) => setRepo(e.target.value)} aria-label="Lọc theo repo">
          <option value="">Mọi repo</option>
          {projects.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
        <select value={person} onChange={(e) => setUser(e.target.value)} aria-label="Lọc theo người">
          <option value="">Mọi người</option>
          {people.map(([pid, name]) => (
            <option key={String(pid)} value={String(pid)}>
              {name ?? "—"}
            </option>
          ))}
        </select>
        <DateRangePicker label="Ngày commit" value={daysOf(scope)} max={localDay()} onChange={setRange} clearable />
        {filtering && (
          <button className="ghost" onClick={clear}>
            Bỏ lọc
          </button>
        )}
      </div>

      {scoped && me && scopeOf(me, "review.view") !== "all" && (
        <p className="muted small">
          Danh sách chỉ gồm finding bạn được quyền xem; số trên dashboard tính cho mọi người nên có thể lớn hơn.
        </p>
      )}
      {data && rows.length > 0 && !found && (
        <p className="muted small" style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
          <span>
            <strong>Theo repo:</strong>{" "}
            {tally((f) => f.project)
              .map(([name, n]) => `${name.split("/").pop()} ${n}`)
              .join(" · ")}
          </span>
          <span>
            <strong>Theo người:</strong>{" "}
            {tally((f) => f.author)
              .map(([name, n]) => `${name} ${n}`)
              .join(" · ")}
          </span>
        </p>
      )}
      {!data ? (
        <Loading error={error} rows={5} />
      ) : rows.length === 0 ? (
        <Card>
          <EmptyState icon="checkCircle" tone="good" title={found ? `Không có finding ${level} nào trong kỳ` : `Không có finding ${level} nào đang mở`}>
            {filtering ? "Thử bỏ bớt bộ lọc." : "Mọi vấn đề nghiêm trọng đã được xử lý hoặc khiếu nại."}
          </EmptyState>
        </Card>
      ) : (
        <Card flush>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Mức</th>
                  <th>Vấn đề</th>
                  <th>Vị trí</th>
                  <th>Người</th>
                  <th>Thay đổi</th>
                  <th>Trạng thái</th>
                  <th title="Thời điểm commit; với MR là lúc mở MR">Ngày commit</th>
                  <th className="num">Tồn tại</th>
                  <th title="Critical 7 ngày, high 30 ngày kể từ ngày commit (dự án có thể đặt hạn riêng)">Hạn</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((f) => (
                  <tr key={f.id}>
                    <td>
                      <SeverityBadge severity={f.severity} />
                    </td>
                    <td style={{ whiteSpace: "normal", minWidth: 240 }}>
                      <Link href={`/reviews/${f.review_id}#finding-${f.id}`}>{f.title}</Link>
                      {f.needs_rotation && (
                        <>
                          {" "}
                          <span title="Secret đã vào repo coi như đã lộ: sửa code chưa đủ, phải thu hồi và cấp lại secret.">
                            <Pill tone="bad">Cần thu hồi secret</Pill>
                          </span>
                        </>
                      )}
                      {(roots.get(rootOf(f)) ?? 1) > 1 && (
                        <>
                          {" "}
                          <span className="muted small" title="Cùng file và cùng tiêu đề ở nhiều review: một gốc, sửa một lần.">
                            cùng gốc ×{roots.get(rootOf(f))}
                          </span>
                        </>
                      )}
                      {" "}
                      <IdChip id={f.id} />
                    </td>
                    <td>
                      <code>
                        {f.project}/{f.file_path}:{f.line_start}
                      </code>
                    </td>
                    <td>{f.author_user_id ? <Link href={`/members/${f.author_user_id}`}>{f.author ?? "—"}</Link> : (f.author ?? "—")}</td>
                    <td>{f.web_url ? <ExternalLink href={f.web_url}>{f.target}</ExternalLink> : f.target}</td>
                    <td>
                      <Pill tone={PROCESS[f.process ?? "open"]?.tone ?? "info"}>{PROCESS[f.process ?? "open"]?.label ?? f.process}</Pill>
                    </td>
                    <td>{date(f.committed_at ?? null)}</td>
                    <td className="num">{f.age_days} ngày</td>
                    <td className={(f.overdue_days ?? 0) > 0 ? "bad" : undefined} style={{ whiteSpace: "nowrap" }}>
                      {!f.due_at ? "—" : (f.overdue_days ?? 0) > 0 ? `Quá ${f.overdue_days} ngày` : date(f.due_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {cursor && (
            <div className="muted small" style={{ padding: "10px 16px" }}>
              Đang hiện {rows.length} finding đầu tiên, còn nữa.{" "}
              <button className="ghost" onClick={loadMore} disabled={loadingMore}>
                {loadingMore ? "Đang tải…" : "Tải thêm"}
              </button>
            </div>
          )}
        </Card>
      )}
    </>
  );
}
