"use client";

import { useState } from "react";
import { mutate as mutateAll } from "swr";

import { api, ApiError } from "@/lib/api";
import type { BusinessProject, Project, ReviewFact } from "@/lib/types";

const blank = (): ReviewFact => ({ key: "", value: "", source: "" });

/** What the AI is told about a dự án beyond its code (docs/specs/37 §5, §6): the repo holding its
 *  documents / ADRs, and the system facts every review and analysis must agree on. */
export function ReviewContext({ project, repos }: { project: BusinessProject; repos: Project[] }) {
  const [docs, setDocs] = useState(project.docs_project_id?.toString() ?? "");
  const [facts, setFacts] = useState<ReviewFact[]>(project.review_facts ?? []);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const edit = (i: number, patch: Partial<ReviewFact>) => setFacts((all) => all.map((f, n) => (n === i ? { ...f, ...patch } : f)));
  const bad = facts.some((f) => f.key.trim().length < 2 || f.value.trim() === "");
  const choices = repos.filter((r) => r.tracked && r.allow_external_llm !== false);

  const save = async () => {
    setBusy(true);
    setMessage(null);
    try {
      await api.patch(`/business-projects/${project.id}`, {
        name: project.name,
        description: project.description,
        docs_project_id: docs === "" ? null : Number(docs),
        review_facts: facts.map((f) => ({ key: f.key.trim(), value: f.value.trim(), source: f.source?.trim() || null })),
      });
      setMessage("Đã lưu; áp dụng cho review và phân tích tiếp theo.");
      await mutateAll("/business-projects");
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h4 style={{ margin: "18px 0 6px" }}>Repo tài liệu / ADR &amp; tham số hệ thống</h4>
      <p className="muted small" style={{ margin: "0 0 8px" }}>
        Repo tài liệu được AI mở cùng repo của finding khi phân tích khiếu nại và kiểm yêu cầu đóng, để tự tìm ADR người viết
        dẫn. Tham số hệ thống (vd. thời hạn access token, môi trường nào dừng khi thiếu secret) được đưa vào mọi review và
        mọi phân tích của dự án, để các kết luận dùng chung một con số.
      </p>
      <label className="small">
        Repo tài liệu / ADR{" "}
        <select value={docs} onChange={(e) => setDocs(e.target.value)} disabled={busy}>
          <option value="">(không có)</option>
          {choices.map((r) => (
            <option key={r.id} value={r.id}>
              {r.path_with_namespace}
            </option>
          ))}
        </select>
      </label>
      {facts.map((f, i) => (
        <div key={i} style={{ display: "grid", gap: 6, gridTemplateColumns: "1fr 1fr 1fr auto", marginTop: 8 }}>
          <input placeholder="Tham số (vd. Access token TTL)" value={f.key} maxLength={80} onChange={(e) => edit(i, { key: e.target.value })} aria-label="Tham số" />
          <input placeholder="Giá trị (vd. 3600 giây)" value={f.value} maxLength={300} onChange={(e) => edit(i, { value: e.target.value })} aria-label="Giá trị" />
          <input placeholder="Nguồn: ADR, file, ticket (tuỳ chọn)" value={f.source ?? ""} maxLength={200} onChange={(e) => edit(i, { source: e.target.value })} aria-label="Nguồn" />
          <button type="button" className="sm" onClick={() => setFacts((all) => all.filter((_, n) => n !== i))} disabled={busy}>
            Xoá
          </button>
        </div>
      ))}
      <div className="toolbar" style={{ margin: "8px 0 0" }}>
        <button type="button" className="sm" onClick={() => setFacts((all) => [...all, blank()])} disabled={busy || facts.length >= 30}>
          Thêm tham số
        </button>
        {message && (
          <span className="small" role="status">
            {message}
          </span>
        )}
        <span className="spacer" />
        <button type="button" className="primary" onClick={() => void save()} disabled={busy || bad}>
          Lưu repo tài liệu &amp; tham số
        </button>
      </div>
    </>
  );
}
