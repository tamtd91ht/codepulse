"use client";

import { type ReactNode, useState } from "react";

import { Modal } from "@/components/CriteriaParts";
import { Icon } from "@/components/icons";
import { errorText } from "@/components/TestcaseParts";
import { Alert, Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { type Stats, type Suite, type TestCase, caseKey } from "@/lib/testcases";

/*
 * Parts of the tab "Testcase" (components/TestcaseBoard.tsx): the selects of its toolbars, the
 * coverage strip, and the dialogs that delete for good.
 */

/** A "pick to apply" select of the bulk bar (resets to its prompt after each pick). */
export function BulkSelect({ label, busy, onPick, children }: { label: string; busy: boolean; onPick: (value: string) => void; children: ReactNode }) {
  return (
    <label className="filter">
      <span className="sr-only">{label}</span>
      <select disabled={busy} value="" onChange={(e) => e.target.value && onPick(e.target.value)}>
        <option value="">{label}…</option>
        {children}
      </select>
    </label>
  );
}


export function Select({ label, value, onChange, options, all }: { label: string; value: string; onChange: (v: string) => void; options: [string, string][]; all: string }) {
  return (
    <label className="filter">
      <span className="small muted">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{all}</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
}

export function CoverageStrip({
  stats,
  error,
  onGenerate,
}: {
  stats: Stats | undefined;
  error: Error | undefined;
  onGenerate?: (issue: { key: string; title: string | null }) => void;
}) {
  if (error) return null;
  if (!stats)
    return (
      <div className="tc-kpis">
        {[0, 1, 2, 3].map((i) => (
          <div key={i}>
            <Skeleton width={60} height={22} />
            <Skeleton width={110} />
          </div>
        ))}
      </div>
    );
  const pct = (n: number, d: number) => (d ? `${Math.round((n * 100) / d)}%` : "—");
  return (
    <>
      <div className="tc-kpis">
        <div>
          <span className="docs-kpi-value">{stats.total}</span>
          <span className="small muted">testcase đang dùng · {stats.by_status.approved} đã duyệt{stats.by_status.review ? ` · ${stats.by_status.review} chờ duyệt` : ""}</span>
        </div>
        <div>
          <span className="docs-kpi-value">{pct(stats.automated, stats.total)}</span>
          <span className="small muted">đã tự động ({stats.automated})</span>
        </div>
        <div>
          <span className={`docs-kpi-value${stats.problems ? " warn" : ""}`}>{stats.problems}</span>
          <span className="small muted">thiếu bước / kết quả mong đợi</span>
        </div>
        <div>
          <span className="docs-kpi-value">{stats.jira_issues ? pct(stats.jira_covered, stats.jira_issues) : "—"}</span>
          <span className="small muted">{stats.jira_issues ? `issue Jira 90 ngày có testcase (${stats.jira_covered}/${stats.jira_issues})` : "chưa có issue Jira của dự án"}</span>
        </div>
      </div>
      {stats.uncovered.length > 0 && (
        <details className="tc-uncovered small">
          <summary>{stats.jira_issues - stats.jira_covered} issue Jira chưa có testcase</summary>
          <ul>
            {stats.uncovered.map((u) => (
              <li key={u.key}>
                {u.url ? (
                  <a className="link" href={u.url} target="_blank" rel="noreferrer">
                    {u.key}
                  </a>
                ) : (
                  <strong>{u.key}</strong>
                )}{" "}
                {u.title}
                {onGenerate && (
                  <>
                    {" "}
                    <button type="button" className="link sm" onClick={() => onGenerate({ key: u.key, title: u.title })}>
                      <Icon name="sparkle" size={12} /> Sinh testcase
                    </button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

/** Delete one case or the ticked ones, for good (their history too). */
export function DeleteCases({ cases, onClose, onDeleted }: { cases: TestCase[]; onClose: () => void; onDeleted: (n: number) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const remove = async () => {
    setBusy(true);
    try {
      const got = await api.post<{ changed: number }>("/testcases/bulk", { ids: cases.map((c) => c.id), action: "delete" });
      onDeleted(got.changed);
      onClose();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  const one = cases.length === 1 ? cases[0] : null;
  return (
    <Modal
      title={one ? `Xoá testcase ${caseKey(one)}?` : `Xoá ${cases.length} testcase?`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button className="ghost" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button className="danger" onClick={() => void remove()} disabled={busy}>
            {busy ? "Đang xoá…" : one ? "Xoá testcase" : `Xoá ${cases.length} testcase`}
          </button>
        </>
      }
    >
      {error && <Alert tone="error">{error}</Alert>}
      {one ? (
        <p>
          <strong>{one.title}</strong> cùng lịch sử sửa sẽ bị xoá hẳn, không khôi phục được.
        </p>
      ) : (
        <>
          <p>Các testcase sau cùng lịch sử sửa sẽ bị xoá hẳn, không khôi phục được:</p>
          <ul className="tc-delete-list small">
            {cases.slice(0, 8).map((c) => (
              <li key={c.id}>
                <span className="tc-codes">{caseKey(c)}</span> {c.title}
              </li>
            ))}
            {cases.length > 8 && <li className="muted">… và {cases.length - 8} testcase khác</li>}
          </ul>
        </>
      )}
      <p className="small muted">Nếu testcase chỉ không còn dùng, có thể đổi trạng thái sang “Lỗi thời” thay vì xoá: vẫn giữ để tra cứu và không bị gợi ý test lại.</p>
    </Modal>
  );
}

export function DeleteSuite({ suite, onClose, onDeleted }: { suite: Suite; onClose: () => void; onDeleted: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const remove = async () => {
    setBusy(true);
    try {
      await api.delete(`/testcases/suites/${suite.id}`);
      onDeleted();
      onClose();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Xoá bộ “${suite.name}”?`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button className="ghost" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button className="danger" onClick={() => void remove()} disabled={busy}>
            Xoá {suite.total} testcase
          </button>
        </>
      }
    >
      {error && <Alert tone="error">{error}</Alert>}
      <p>
        Bộ và <strong>{suite.total}</strong> testcase cùng lịch sử sửa sẽ bị xoá hẳn{suite.shared ? `, ở cả ${suite.projects.length} dự án dùng chung` : ""}. Không khôi phục được — nếu chỉ không dùng nữa, hãy chọn “Lưu trữ”.
      </p>
    </Modal>
  );
}
