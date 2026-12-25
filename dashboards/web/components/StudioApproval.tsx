"use client";

/** Whom a document is sent to, and how a dự án approves its documents (docs/specs/38 §5). */

import { useEffect, useState } from "react";

import { Card, Loading, Message } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";

export function ApproverPick({ projectId, docId, onPick }: { projectId: number; docId: number; onPick: (id: number | null) => void }) {
  const people = useApi<{ id: number; name: string }[]>(`/docstudio/${projectId}/approvers?doc_id=${docId}`);
  if (people.error || !people.data) return <Loading error={people.error} rows={1} />;
  if (!people.data.length) return <p className="small">Chưa có ai khác được quyền duyệt tài liệu này. Vẫn gửi được; nhờ quản trị cấp quyền duyệt cho một người, hoặc cho phép tự duyệt ở tab Cấu hình.</p>;
  return (
    <label className="stack">
      Người duyệt
      <select defaultValue="" onChange={(e) => onPick(Number(e.target.value) || null)}>
        <option value="">Mọi người có quyền duyệt của dự án</option>
        {people.data.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
    </label>
  );
}

interface Rules {
  self_approve: boolean;
  remind_days: number;
  can_edit: boolean;
}

export function ApprovalConfig({ projectId }: { projectId: number }) {
  const kept = useApi<Rules>(`/docstudio/${projectId}/settings`);
  const [own, setOwn] = useState(false);
  const [days, setDays] = useState("2");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const r = kept.data;
  useEffect(() => {
    if (!r) return;
    setOwn(r.self_approve);
    setDays(String(r.remind_days));
  }, [r]);
  const right = /^\d+$/.test(days) && Number(days) <= 30;
  const same = r && r.self_approve === own && String(r.remind_days) === days;
  return (
    <Card title="Duyệt tài liệu" collapsible={false}>
      {kept.error || !r ? (
        <Loading error={kept.error} rows={2} />
      ) : (
        <form
          className="stack"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setMessage(null);
            try {
              const out = await api.put<Rules>(`/docstudio/${projectId}/settings`, { self_approve: own, remind_days: Number(days) });
              await kept.mutate(out, { revalidate: false });
              setMessage("Đã lưu cách duyệt.");
            } catch (x) {
              setMessage(`Lỗi: ${x instanceof ApiError ? x.message : String(x)}`);
            } finally {
              setBusy(false);
            }
          }}
        >
          <Message text={message} onClose={() => setMessage(null)} />
          <label className="studio-check">
            <input type="checkbox" checked={own} disabled={!r.can_edit || busy} onChange={(e) => setOwn(e.target.checked)} />
            Cho phép tự duyệt tài liệu do mình tạo hoặc sửa
          </label>
          <label className="studio-check">
            Nhắc người duyệt sau
            <input type="number" min={0} max={30} value={days} disabled={!r.can_edit || busy} onChange={(e) => setDays(e.target.value)} style={{ width: 72 }} />
            ngày làm việc (0: không nhắc)
          </label>
          {r.can_edit && (
            <div>
              <button type="submit" className="sm" disabled={busy || !right || same}>
                Lưu cách duyệt
              </button>
            </div>
          )}
        </form>
      )}
    </Card>
  );
}
