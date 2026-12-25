"use client";

import { useState } from "react";

import { Pill } from "@/components/ui";
import { api, ApiError, useApi } from "@/lib/api";
import { date } from "@/lib/format";

/** One entry of a dự án's register of accepted risks (docs/specs/36 §4). */
interface AcceptedRisk {
  id: number;
  project: string | null;
  paths: string[];
  category: string | null;
  keyword: string | null;
  reason: string;
  /** The decision behind it: an ADR code, a ticket or a link (docs/specs/37 §4). */
  reference?: string | null;
  exit_condition: string | null;
  review_at: string;
  created_by_name: string | null;
  closure_id: number | null;
  revoked_at: string | null;
  in_force: boolean;
}

/** The register of one dự án: what later reviews tell as a note instead of scoring. Only who sets
 *  the dự án up (its Lead / Manager, an admin) can open it; for anyone else nothing shows. */
export function AcceptedRisks({ projects }: { projects: { id: number; name: string }[] }) {
  const [bp, setBp] = useState<number | null>(projects[0]?.id ?? null);
  const path = bp ? `/business-projects/${bp}/accepted-risks` : null;
  const { data, error, mutate } = useApi<AcceptedRisk[]>(path);
  const [paths, setPaths] = useState("");
  const [category, setCategory] = useState("");
  const [keyword, setKeyword] = useState("");
  const [reason, setReason] = useState("");
  const [reference, setReference] = useState("");
  const [maxSeverity, setMaxSeverity] = useState("");
  const [exit, setExit] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!bp || (error instanceof ApiError && (error.status === 403 || error.status === 404))) return null;

  const run = async (what: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await what();
      setMessage(done);
      await mutate();
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };
  const wideReady =
    category.trim() !== "" && keyword.trim().length >= 4 && reference.trim() !== "" && maxSeverity !== "";
  const globs = paths
    .split(/[\n,]/)
    .map((p) => p.trim())
    .filter(Boolean);

  return (
    <details className="card" style={{ marginTop: 16, padding: "12px 16px" }}>
      <summary style={{ cursor: "pointer", fontWeight: 600 }}>
        Sổ rủi ro đã chấp nhận{data ? ` (${data.filter((r) => r.in_force).length} mục đang hiệu lực)` : ""}
      </summary>
      <p className="muted small">
        Finding của review sau khớp một mục đang hiệu lực (repo, đường dẫn, loại, từ khoá) được ghi nhận như ghi chú, không
        tính điểm. AI review được cho xem sổ này: một rủi ro đã chấp nhận gặp ở nhiều chỗ của một thay đổi chỉ thành một
        ghi chú. Mỗi mục hết hiệu lực vào ngày xem lại (90 ngày) nếu không gia hạn. Xác nhận “chấp nhận rủi ro” ở một
        yêu cầu đóng tự thêm một mục cho đúng file đó.
      </p>
      {projects.length > 1 && (
        <select value={bp} onChange={(e) => setBp(Number(e.target.value))} aria-label="Dự án">
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
      {message && (
        <p className="small" role="status">
          {message}
        </p>
      )}
      {data && data.length > 0 && (
        <div className="table-wrap">
          <table className="small">
            <thead>
              <tr>
                <th>Phạm vi</th>
                <th>Lý do</th>
                <th>Xem lại</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id}>
                  <td style={{ whiteSpace: "normal" }}>
                    {r.paths.length > 0 ? <code>{r.paths.join(", ")}</code> : <strong>Toàn dự án</strong>}
                    <div className="muted">
                      {r.project ?? "mọi repo của dự án"}
                      {r.category ? ` · ${r.category}` : ""}
                      {r.keyword ? ` · có “${r.keyword}”` : ""}
                    </div>
                  </td>
                  <td style={{ whiteSpace: "normal", maxWidth: 420 }}>
                    {r.reason}
                    {r.reference && <div className="muted">Căn cứ: {r.reference}</div>}
                    {r.exit_condition && <div className="muted">Thôi chấp nhận khi: {r.exit_condition}</div>}
                    <div className="muted">
                      #{r.id}
                      {r.created_by_name ? ` · ${r.created_by_name}` : ""}
                      {r.closure_id ? " · từ một yêu cầu đóng" : ""}
                    </div>
                  </td>
                  <td>
                    {r.revoked_at ? (
                      <Pill tone="info">Đã thu hồi</Pill>
                    ) : r.in_force ? (
                      date(r.review_at)
                    ) : (
                      <Pill tone="warn">Hết hạn {date(r.review_at)}</Pill>
                    )}
                  </td>
                  <td>
                    {!r.revoked_at && (
                      <span style={{ display: "flex", gap: 6 }}>
                        <button
                          className="sm"
                          disabled={busy}
                          onClick={() => run(() => api.post(`/accepted-risks/${r.id}/extend`, {}), "Đã gia hạn 90 ngày.")}
                        >
                          Gia hạn
                        </button>
                        <button
                          className="sm"
                          disabled={busy}
                          onClick={() =>
                            window.confirm("Thu hồi mục này? Review sau sẽ tính điểm lại các finding khớp.") &&
                            run(() => api.post(`/accepted-risks/${r.id}/revoke`, {}), "Đã thu hồi.")
                          }
                        >
                          Thu hồi
                        </button>
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <form
        style={{ display: "grid", gap: 8, maxWidth: 640, marginTop: 12 }}
        onSubmit={(e) => {
          e.preventDefault();
          void run(
            () =>
              api.post(path!, {
                max_severity: maxSeverity || null,
                paths: globs,
                category: category.trim() || null,
                keyword: keyword.trim() || null,
                reason,
                reference: reference.trim() || null,
                exit_condition: exit.trim() || null,
              }),
            "Đã thêm vào sổ rủi ro; áp dụng cho review tiếp theo.",
          ).then(() => {
            setPaths("");
            setReason("");
            setReference("");
            setExit("");
          });
        }}
      >
        <strong className="small">Thêm mục</strong>
        <label className="small">
          Đường dẫn (mẫu glob, mỗi dòng một mẫu; ví dụ <code>deploy/kafka/*</code>). Để trống cho một lỗ hổng chung của
          toàn dự án: khi đó cần đủ loại finding, từ khoá (ít nhất 4 ký tự), căn cứ và mức nặng nhất được che.
          <textarea rows={2} value={paths} onChange={(e) => setPaths(e.target.value)} />
        </label>
        <span style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input placeholder="Loại finding (vd. security), tuỳ chọn" value={category} onChange={(e) => setCategory(e.target.value)} />
          <input placeholder="Từ khoá trong tiêu đề / mô tả, tuỳ chọn" value={keyword} onChange={(e) => setKeyword(e.target.value)} />
        </span>
        <label className="small">
          Lý do chấp nhận (ADR, quyết định của team)
          <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} required minLength={10} />
        </label>
        <input
          placeholder="Căn cứ: mã ADR, ticket hoặc link (bắt buộc với mục toàn dự án)"
          value={reference}
          onChange={(e) => setReference(e.target.value)}
          maxLength={300}
        />
        <label className="small">
          Mức nặng nhất được che{" "}
          <select value={maxSeverity} onChange={(e) => setMaxSeverity(e.target.value)}>
            <option value="">(không giới hạn; mục toàn dự án phải chọn)</option>
            <option value="critical">critical</option>
            <option value="high">high</option>
            <option value="medium">medium</option>
            <option value="low">low</option>
          </select>
        </label>
        <input placeholder="Thôi chấp nhận khi… (tuỳ chọn)" value={exit} onChange={(e) => setExit(e.target.value)} />
        <div>
          <button className="primary sm" type="submit" disabled={busy || reason.trim().length < 10 || (globs.length === 0 && !wideReady)}>
            Thêm vào sổ
          </button>
        </div>
      </form>
    </details>
  );
}
