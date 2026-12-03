"use client";

import { Fragment, useEffect, useState } from "react";

import { Icon } from "@/components/icons";
import { Card, EmptyState, Loading, PageHeader } from "@/components/ui";
import { can, qs, useApi } from "@/lib/api";
import type { Me } from "@/lib/types";
import { dateTimeMin } from "@/lib/format";

/*
 * Audit log (docs/specs/21 §14): who changed what, newest first. `audit.view` at "all" reads
 * every row; at "project" only the rows of the dự án one manages. Read-only.
 */

interface AuditRow {
  id: number;
  at: string;
  actor: { id: number; name: string } | null;
  action: string;
  target: string | null;
  details: Record<string, unknown> | null;
  business_project: { id: number; name: string } | null;
}

interface AuditPage {
  items: AuditRow[];
  total: number;
  limit: number;
  offset: number;
  date_from: string;
  date_to: string;
  scope: "all" | "project";
  projects: { id: number; name: string }[];
}

const PAGE = 50;

/** The usual groups of actions, as a quick filter (the box also takes any action or prefix). */
const ACTION_GROUPS: { value: string; label: string }[] = [
  { value: "", label: "Mọi hành động" },
  { value: "permission_set", label: "Phân quyền" },
  { value: "business_project", label: "Dự án, quyền truy cập" },
  { value: "project", label: "Repo" },
  { value: "user", label: "Người, tài khoản" },
  { value: "team", label: "Team" },
  { value: "api_token", label: "Token" },
  { value: "doc", label: "Tài liệu dự án" },
  { value: "jira", label: "Jira" },
  { value: "dispute", label: "Khiếu nại" },
  { value: "evidence", label: "Hồ sơ tháng" },
  { value: "member_report", label: "Báo cáo thành viên" },
];

function useDebounced<T>(value: T, ms = 300): T {
  const [seen, setSeen] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => setSeen(value), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return seen;
}

export default function AuditLogPage() {
  const me = useApi<Me>("/auth/me");
  const [project, setProject] = useState("");
  const [action, setAction] = useState("");
  const [text, setText] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const q = useDebounced(text.trim());
  const allowed = can(me.data, "audit.view");

  useEffect(() => setOffset(0), [project, action, q, from, to]);

  const page = useApi<AuditPage>(
    allowed
      ? `/audit-log${qs({ business_project_id: project, action, q, from, to, limit: PAGE, offset })}`
      : null,
    { keepPreviousData: true },
  );

  if (me.data && !allowed) {
    return (
      <>
        <PageHeader title="Audit log" />
        <EmptyState icon="alert" title="Bạn chưa có quyền xem audit log">
          Cần quyền “Xem audit log” (audit.view). Nhờ admin cấp ở Admin › Phân quyền.
        </EmptyState>
      </>
    );
  }

  const data = page.data;
  const last = data ? Math.min(data.offset + data.items.length, data.total) : 0;

  return (
    <>
      <PageHeader
        title="Audit log"
        subtitle={
          data?.scope === "project"
            ? "Nhật ký thay đổi của các dự án bạn quản lý. Chỉ đọc."
            : "Nhật ký thay đổi cấu hình, phân quyền và lượt xem dữ liệu cá nhân của toàn hệ thống. Chỉ đọc."
        }
      />
      <Card title="Nhật ký" collapsible={false} flush>
        <div className="toolbar filters">
          <label className="filter search">
            <span className="small muted">Tìm</span>
            <input
              type="search"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Đối tượng hoặc nội dung chi tiết"
              maxLength={200}
            />
          </label>
          <label className="filter">
            <span className="small muted">Hành động</span>
            <select value={action} onChange={(e) => setAction(e.target.value)}>
              {ACTION_GROUPS.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </label>
          <label className="filter">
            <span className="small muted">Dự án</span>
            <select value={project} onChange={(e) => setProject(e.target.value)}>
              <option value="">{data?.scope === "project" ? "Các dự án của tôi" : "Tất cả"}</option>
              {(data?.projects ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <label className="filter">
            <span className="small muted">Từ ngày</span>
            <input type="date" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />
          </label>
          <label className="filter">
            <span className="small muted">Đến ngày</span>
            <input type="date" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
          </label>
        </div>
        {!data ? (
          <div className="adm-pad">
            <Loading error={page.error} rows={6} />
          </div>
        ) : data.items.length === 0 ? (
          <EmptyState icon="history" title="Không có dòng nào khớp">
            Mặc định xem 30 ngày gần nhất; đổi khoảng ngày hoặc bỏ bớt điều kiện lọc.
          </EmptyState>
        ) : (
          <>
            <div className="table-wrap">
              <table className="tc-table au-table">
                <thead>
                  <tr>
                    <th className="au-toggle" aria-label="Mở chi tiết" />
                    <th>Lúc</th>
                    <th>Ai</th>
                    <th>Hành động</th>
                    <th>Đối tượng</th>
                    <th>Dự án</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((r) => {
                    const shown = open === r.id;
                    const has = !!r.details && Object.keys(r.details).length > 0;
                    return (
                      <Fragment key={r.id}>
                        <tr>
                          <td className="au-toggle">
                            {has && (
                              <button
                                type="button"
                                className="icon-btn"
                                aria-expanded={shown}
                                aria-controls={`audit-${r.id}`}
                                title={shown ? "Ẩn chi tiết" : "Xem chi tiết"}
                                aria-label={shown ? "Ẩn chi tiết" : "Xem chi tiết"}
                                onClick={() => setOpen(shown ? null : r.id)}
                              >
                                <Icon name={shown ? "chevronDown" : "chevronRight"} size={14} />
                              </button>
                            )}
                          </td>
                          <td className="small tc-nowrap">{dateTimeMin(r.at)}</td>
                          <td className="small">{r.actor?.name ?? <span className="muted">Hệ thống</span>}</td>
                          <td className="small">
                            <code>{r.action}</code>
                          </td>
                          <td className="small">{r.target ?? <span className="muted">—</span>}</td>
                          <td className="small">{r.business_project?.name ?? <span className="muted">—</span>}</td>
                        </tr>
                        {shown && has && (
                          <tr id={`audit-${r.id}`} className="au-detail">
                            <td />
                            <td colSpan={5}>
                              <pre className="small" style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                                {JSON.stringify(r.details, null, 2)}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="tc-foot small muted" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
              <span>
                {(data.offset + 1).toLocaleString("vi-VN")}–{last.toLocaleString("vi-VN")} / {data.total.toLocaleString("vi-VN")} dòng
                · {data.date_from} → {data.date_to}
              </span>
              <span className="spacer" />
              <button type="button" className="ghost sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                <Icon name="chevronLeft" size={14} />
                Mới hơn
              </button>
              <button type="button" className="ghost sm" disabled={last >= data.total} onClick={() => setOffset(offset + PAGE)}>
                Cũ hơn
                <Icon name="chevronRight" size={14} />
              </button>
            </div>
          </>
        )}
      </Card>
    </>
  );
}
