"use client";

import { useState } from "react";
import { createPortal } from "react-dom";

import { Modal } from "@/components/CriteriaParts";
import { StatusDot } from "@/components/FeedbackStatusMenu";
import { Icon } from "@/components/icons";
import { Alert } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { type FeedbackRow, type FeedbackStatus, STATUS_LABEL, setFeedbackStatus } from "@/lib/feedback";

/*
 * Confirm moving one or many reports (docs/specs/32 §7.3). "Đã xong" may name the release that
 * has the change and who accepted it (§12); left empty, the release is 1.0 and nobody is named.
 */

const errorText = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

export function DoneFields({
  version,
  acceptedBy,
  onVersion,
  onAcceptedBy,
  autoFocus,
}: {
  version: string;
  acceptedBy: string;
  onVersion: (v: string) => void;
  onAcceptedBy: (v: string) => void;
  autoFocus?: boolean;
}) {
  return (
    <div className="fbk-form-grid">
      <label className="adm-field">
        <span className="small muted">Phiên bản phát hành (tuỳ chọn)</span>
        <input value={version} onChange={(e) => onVersion(e.target.value)} maxLength={200} placeholder="Bỏ trống: 1.0" autoFocus={autoFocus} />
      </label>
      <label className="adm-field">
        <span className="small muted">Người nghiệm thu (tuỳ chọn)</span>
        <input value={acceptedBy} onChange={(e) => onAcceptedBy(e.target.value)} maxLength={200} />
      </label>
    </div>
  );
}

export function StatusDialog({
  rows,
  status,
  onClose,
  onDone,
}: {
  rows: Pick<FeedbackRow, "id" | "title" | "status">[];
  status: FeedbackStatus;
  onClose: () => void;
  onDone: (changed: number, unchanged: number) => void;
}) {
  const [note, setNote] = useState("");
  const [version, setVersion] = useState("");
  const [acceptedBy, setAcceptedBy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const already = rows.filter((r) => r.status === status).length;
  const moved = rows.length - already;
  const finishing = status === "done";
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      const got = await setFeedbackStatus(rows.filter((r) => r.status !== status).map((r) => r.id), status, note, finishing ? { version, acceptedBy } : undefined);
      onDone(got.changed.length, got.unchanged.length + already);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  // On the page itself: the detail pane it is opened from is sticky, a layer of its own that the
  // list's sticky header stands over (it covered the dialog's fields).
  return createPortal(
    <Modal
      title={`Chuyển ${rows.length} phản ánh sang “${STATUS_LABEL[status]}”`}
      onClose={onClose}
      busy={busy}
      width={468}
      footer={
        <>
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>
            Đóng
          </button>
          <button type="button" className="primary ink" onClick={() => void go()} disabled={busy || moved === 0}>
            {busy ? "Đang chuyển…" : `Chuyển ${moved} phản ánh`}
          </button>
        </>
      }
    >
      <p className="muted small fbk-status-lead">
        Tác giả thấy trạng thái mới ở tab “Của tôi”.{already ? ` ${already} phản ánh đã ở trạng thái này, giữ nguyên.` : ""}
      </p>
      {finishing && (
        <DoneFields version={version} acceptedBy={acceptedBy} onVersion={setVersion} onAcceptedBy={setAcceptedBy} autoFocus />
      )}
      <label className="adm-field">
        <span className="small muted">Ghi chú cho tác giả (tuỳ chọn, thêm dưới ghi chú đang có)</span>
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          rows={2}
          maxLength={1000}
          placeholder={status === "rejected" ? "Lý do từ chối…" : ""}
          autoFocus={!finishing}
        />
      </label>
      <ul className="fbk-status-preview" aria-label="Các phản ánh sẽ chuyển">
        {rows.map((r) => (
          <li key={r.id} className={r.status === status ? "same" : undefined}>
            <span className="fbk-id">#{r.id}</span>
            <span className="fbk-status-preview-title">{r.title}</span>
            <span className="fbk-status-preview-move">
              <StatusDot status={r.status} /> {STATUS_LABEL[r.status]}
              {r.status !== status && (
                <>
                  <Icon name="chevronRight" size={12} />
                  <StatusDot status={status} /> {STATUS_LABEL[status]}
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
      {error && <Alert tone="error">{error}</Alert>}
    </Modal>,
    document.body,
  );
}
