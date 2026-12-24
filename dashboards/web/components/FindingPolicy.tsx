"use client";

import { useState } from "react";
import { mutate as mutateAll } from "swr";

import { api, ApiError } from "@/lib/api";
import type { BusinessProject, SeverityPathRule } from "@/lib/types";

const blank = (): SeverityPathRule => ({ id: "", paths: [], categories: null, lower_to: "medium", reason: "" });

/** A dự án's deadlines for open critical / high findings and its severity rules enforced in code
 *  (docs/specs/36 §4): the same people who edit its review rules. */
export function FindingPolicy({ project }: { project: BusinessProject }) {
  const [critical, setCritical] = useState(project.due_days_critical?.toString() ?? "");
  const [high, setHigh] = useState(project.due_days_high?.toString() ?? "");
  const [rules, setRules] = useState<SeverityPathRule[]>(project.severity_rules ?? []);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const days = (v: string) => (v.trim() === "" ? null : Number(v));
  const bad = [critical, high].some((v) => v.trim() !== "" && !(Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 365));
  const edit = (i: number, patch: Partial<SeverityPathRule>) => setRules((all) => all.map((r, n) => (n === i ? { ...r, ...patch } : r)));

  const save = async () => {
    setBusy(true);
    setMessage(null);
    try {
      await api.patch(`/business-projects/${project.id}`, {
        name: project.name,
        description: project.description,
        due_days_critical: days(critical),
        due_days_high: days(high),
        severity_rules: rules.map((r) => ({ ...r, id: r.id.trim(), reason: r.reason.trim(), paths: r.paths.map((p) => p.trim()).filter(Boolean) })),
      });
      setMessage("Đã lưu; áp dụng cho review tiếp theo và lần nhắc hạn kế tiếp.");
      await mutateAll("/business-projects");
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h4 style={{ margin: "18px 0 6px" }}>Hạn xử lý finding &amp; quy tắc mức độ</h4>
      <p className="muted small" style={{ margin: "0 0 8px" }}>
        Hạn tính từ ngày của thay đổi; để trống dùng mặc định của hệ thống (critical 7 ngày, high 30 ngày). Quy tắc mức độ do
        code áp sau khi AI trả kết quả: chỉ hạ, không dưới medium; “giữ nguyên” loại đường dẫn khỏi quy tắc có sẵn (test, mock,
        ví dụ, tài liệu, cấu hình dev → tối đa medium). Mẫu phải nêu tên thư mục / file cụ thể.
      </p>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
        <label className="small">
          Critical (ngày){" "}
          <input type="number" min={1} max={365} value={critical} onChange={(e) => setCritical(e.target.value)} style={{ width: 80 }} placeholder="7" />
        </label>
        <label className="small">
          High (ngày){" "}
          <input type="number" min={1} max={365} value={high} onChange={(e) => setHigh(e.target.value)} style={{ width: 80 }} placeholder="30" />
        </label>
      </div>
      {rules.map((r, i) => (
        <div key={i} style={{ display: "grid", gap: 6, gridTemplateColumns: "140px 1fr 130px auto", alignItems: "start", marginTop: 8 }}>
          <input placeholder="mã (vd. legacy)" value={r.id} onChange={(e) => edit(i, { id: e.target.value })} aria-label="Mã quy tắc" />
          <input
            placeholder="đường dẫn, cách nhau dấu phẩy (vd. legacy/*, */generated/*)"
            value={r.paths.join(", ")}
            onChange={(e) => edit(i, { paths: e.target.value.split(",").map((p) => p.trimStart()) })}
            aria-label="Mẫu đường dẫn"
          />
          <select value={r.lower_to} onChange={(e) => edit(i, { lower_to: e.target.value as SeverityPathRule["lower_to"] })} aria-label="Hạ xuống">
            <option value="high">tối đa high</option>
            <option value="medium">tối đa medium</option>
            <option value="keep">giữ nguyên</option>
          </select>
          <button type="button" className="sm" onClick={() => setRules((all) => all.filter((_, n) => n !== i))} disabled={busy}>
            Xoá
          </button>
          <input
            style={{ gridColumn: "1 / -1" }}
            placeholder="lý do (ghi vào finding khi áp)"
            value={r.reason}
            onChange={(e) => edit(i, { reason: e.target.value })}
            aria-label="Lý do"
          />
        </div>
      ))}
      <div className="toolbar" style={{ margin: "8px 0 0" }}>
        <button type="button" className="sm" onClick={() => setRules((all) => [...all, blank()])} disabled={busy || rules.length >= 50}>
          Thêm quy tắc mức độ
        </button>
        {message && (
          <span className="small" role="status">
            {message}
          </span>
        )}
        <span className="spacer" />
        <button type="button" className="primary" onClick={() => void save()} disabled={busy || bad}>
          Lưu hạn &amp; quy tắc mức độ
        </button>
      </div>
    </>
  );
}
