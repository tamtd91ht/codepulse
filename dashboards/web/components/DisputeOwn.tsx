"use client";

import { useState } from "react";

import { ApiError, api } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { Dispute, DisputeEvent } from "@/lib/types";

/** Same limits as the server (app/api/routers/disputes.py). */
const REASON_MAX = 2000;
const REASON_TOTAL = 6000;
const MIN = 5;

type Mode = "edit" | "add" | null;

/**
 * The raiser's own actions on a pending dispute (feedback #5): rewrite the argument, add to it,
 * or withdraw it after a confirmation. Shown only when the server allows them.
 */
export function OwnDisputeActions({ d, onChanged }: { d: Dispute; onChanged: (message: string) => Promise<void> }) {
  const [mode, setMode] = useState<Mode>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!d.can_edit && !d.can_withdraw) return null;

  async function run(call: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    try {
      await call();
      setMode(null);
      setText("");
      await onChanged(done);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      if (e instanceof ApiError && e.status === 409) {
        // The server says why (decided meanwhile, or edited too often). The form goes by itself
        // when the refreshed row can no longer be edited; until then the text stays.
        await onChanged(`Lỗi: ${e.message}`);
      }
    } finally {
      setBusy(false);
    }
  }

  function open(next: Mode) {
    setMode(next);
    setText(next === "edit" ? (d.reason ?? "") : "");
    setError(null);
  }

  // An addition counts against the whole argument too (the server's 6000).
  const max = mode === "edit" ? REASON_TOTAL : Math.min(REASON_MAX, Math.max(0, REASON_TOTAL - (d.reason?.length ?? 0) - 40));
  const unchanged = mode === "edit" && text.trim() === (d.reason ?? "").trim();
  const short = text.trim().length < MIN;
  const ready = !short && !unchanged && max > 0;

  if (mode)
    return (
      <form
        style={{ display: "grid", gap: 6 }}
        onSubmit={(e) => {
          e.preventDefault();
          if (!ready) return;
          const body = mode === "edit" ? { reason: text.trim() } : { add: text.trim() };
          void run(
            () => api.patch(`/disputes/${d.id}`, body),
            mode === "edit" ? "Đã sửa phản biện; người duyệt được báo." : "Đã thêm phản biện; người duyệt được báo.",
          );
        }}
      >
        <label className="adm-field">
          <span className="small muted">
            {mode === "edit" ? "Sửa phản biện (bản cũ được giữ trong lịch sử)" : "Thêm phản biện (nối vào cuối, ghi thời điểm)"}
          </span>
          <textarea rows={4} maxLength={max} minLength={MIN} required autoFocus value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        {error && (
          <span className="small" role="alert" style={{ color: "var(--bad-text)" }}>
            {error}
          </span>
        )}
        <span className="muted small">
          {text.length}/{max} ký tự{short ? ` · ít nhất ${MIN} ký tự` : unchanged ? " · chưa thay đổi" : ""}
          {max === 0 ? " · phản biện đã đủ dài, hãy sửa thay vì thêm" : ""}
        </span>
        <span style={{ display: "flex", gap: 6 }}>
          <button type="submit" className="primary sm" disabled={busy || !ready}>
            {busy ? "Đang lưu…" : mode === "edit" ? "Lưu phản biện" : "Thêm"}
          </button>
          <button type="button" className="ghost sm" disabled={busy} onClick={() => setMode(null)}>
            Huỷ
          </button>
        </span>
      </form>
    );

  return (
    <span style={{ display: "grid", gap: 4 }}>
      <span style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {d.can_edit && (
          <>
            <button type="button" className="sm" disabled={busy} onClick={() => open("add")}>
              Thêm phản biện
            </button>
            <button type="button" className="ghost sm" disabled={busy} onClick={() => open("edit")}>
              Sửa phản biện
            </button>
          </>
        )}
        {d.can_withdraw && (
          <button
            type="button"
            className="ghost danger sm"
            disabled={busy}
            onClick={() => {
              const sure = window.confirm(
                "Rút khiếu nại này? Khiếu nại ra khỏi hàng chờ duyệt, finding trở lại trạng thái mở và vẫn tính điểm. " +
                  "Bạn vẫn có thể gửi khiếu nại mới cho finding sau.",
              );
              if (sure) void run(() => api.post(`/disputes/${d.id}/withdraw`, {}), "Đã rút khiếu nại; finding trở lại trạng thái mở.");
            }}
          >
            Rút khiếu nại
          </button>
        )}
      </span>
      {error && (
        <span className="small" role="alert" style={{ color: "var(--bad-text)" }}>
          {error}
        </span>
      )}
    </span>
  );
}

/** A rejected dispute of one's own: more evidence puts it back in the queue (docs/specs/37 §10). */
export function AddEvidence({ d, onChanged }: { d: Dispute; onChanged: (message: string) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!d.can_add_evidence) return null;
  if (!open)
    return (
      <span className="row-actions" style={{ justifyContent: "flex-start" }}>
        <button type="button" className="sm" onClick={() => setOpen(true)}>
          Bổ sung dẫn chứng
        </button>
        <span className="muted small">còn {d.rounds_left} lần xét lại</span>
      </span>
    );
  return (
    <form
      style={{ display: "grid", gap: 6 }}
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await api.post(`/disputes/${d.id}/evidence`, { add: text.trim() });
          await onChanged("Đã bổ sung dẫn chứng; khiếu nại trở lại hàng chờ duyệt.");
          setOpen(false);
          setText("");
        } catch (x) {
          setError(x instanceof ApiError ? x.message : String(x));
        } finally {
          setBusy(false);
        }
      }}
    >
      <label className="adm-field">
        <span className="small muted">{d.needed_evidence ? `Cần bổ sung: ${d.needed_evidence}` : "Dẫn chứng mới: file và dòng, commit, link tài liệu hoặc ticket"}</span>
        <textarea rows={4} minLength={10} maxLength={REASON_MAX} required autoFocus value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {error && (
        <span className="small" role="alert" style={{ color: "var(--bad-text)" }}>
          {error}
        </span>
      )}
      <span style={{ display: "flex", gap: 6 }}>
        <button type="submit" className="primary sm" disabled={busy || text.trim().length < 10}>
          {busy ? "Đang gửi…" : "Gửi xét lại"}
        </button>
        <button type="button" className="ghost sm" disabled={busy} onClick={() => setOpen(false)}>
          Huỷ
        </button>
      </span>
    </form>
  );
}

const EVENT: Record<DisputeEvent["kind"], string> = {
  raised: "Gửi khiếu nại",
  edited: "Sửa phản biện",
  added: "Thêm phản biện",
  reopened: "Bổ sung dẫn chứng, xét lại",
  accepted: "Chấp nhận",
  lowered: "Hạ mức",
  rejected: "Từ chối",
  withdrawn: "Rút khiếu nại",
};

/** What happened to a dispute, oldest first; folded unless it has more than its raising. */
export function DisputeHistory({ d }: { d: Dispute }) {
  const events = d.history ?? [];
  if (events.length < 2) return null;
  return (
    <details className="small" style={{ marginTop: 6 }}>
      <summary className="muted">Lịch sử ({events.length})</summary>
      <ol style={{ margin: "4px 0 0", paddingLeft: 18, display: "grid", gap: 4 }}>
        {events.map((e, i) => (
          <li key={`${e.kind}-${i}`}>
            <strong>{EVENT[e.kind]}</strong>
            <span className="muted">
              {e.at ? ` · ${dateTime(e.at)}` : ""}
              {e.by ? ` · ${e.by}` : ""}
            </span>
            {e.body && (
              <div className="muted" style={{ whiteSpace: "pre-wrap" }}>
                {e.kind === "edited" ? "Bản trước: " : ""}
                {e.body}
              </div>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}
