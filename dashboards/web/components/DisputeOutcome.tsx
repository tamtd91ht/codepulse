"use client";

import Link from "next/link";

import { AddEvidence, OwnDisputeActions } from "@/components/DisputeOwn";
import { CLOSED_AS } from "@/components/FindingClose";
import { Pill } from "@/components/ui";
import { CONFIDENCE_NOTE, NO_AI_YET, confidenceLevel, noRoundsLeft, pendingText } from "@/lib/disputes";
import { date, dateTime } from "@/lib/format";
import type { Dispute, DisputeAiVerdict } from "@/lib/types";

/** The finding now, in words the developer reads (its status after the decision). */
const FINDING_NOW: Record<string, string> = {
  open: "Finding vẫn mở, vẫn tính điểm",
  disputed: "Finding đang chờ duyệt khiếu nại",
  ...Object.fromEntries(Object.entries(CLOSED_AS).map(([k, v]) => [k, `Finding đã đóng: ${v.toLowerCase()}`])),
};

const DAY_MS = 24 * 60 * 60 * 1000;
const startOfDay = (t: Date) => new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime();

/** Pending: how long, who decides it (for its raiser), and the raiser's own actions. */
export function Waiting({ d, own, onChanged }: { d: Dispute; own: boolean; onChanged: (message: string) => Promise<void> }) {
  // Calendar days, not 24-hour periods: sent at 23:00 yesterday is "1 ngày" this morning.
  const days = d.created_at ? Math.round((startOfDay(new Date()) - startOfDay(new Date(d.created_at))) / DAY_MS) : null;
  return (
    <div style={{ display: "grid", gap: 6 }}>
      <span style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <Pill tone="warn">Chờ lead duyệt</Pill>
        {days !== null && <span className="muted small">{days < 1 ? "gửi hôm nay" : `đã chờ ${days} ngày`}</span>}
      </span>
      {(d.deciders?.length ?? 0) > 0 && (
        <span className="muted small">Người duyệt được: {d.deciders!.join(", ")}</span>
      )}
      {own && <span className="small">{pendingText(d)}</span>}
      <Reviewed d={d} />
      <OwnDisputeActions d={d} onChanged={onChanged} />
    </div>
  );
}

/** The latest look at it, or that nobody looked yet (docs/specs/37 §10). */
function Reviewed({ d }: { d: Dispute }) {
  const last = d.last_review;
  return (
    <span className="muted small">
      {last ? `Xem xét lần cuối: ${dateTime(last.at)} · ${last.by === "ai" ? "AI" : (last.name ?? "người duyệt")}` : "Chưa được xem xét lần nào"}
    </span>
  );
}

/** A decided dispute: the decision, who and when, their answer, and the finding now. */
export function Outcome({ d, own, onChanged }: { d: Dispute; own: boolean; onChanged: (message: string) => Promise<void> }) {
  if (d.decision === "withdrawn")
    return (
      <div style={{ display: "grid", gap: 4 }}>
        <span style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <Pill icon="history">Đã rút</Pill>
          <span className="muted small">
            {d.decided_at ? date(d.decided_at) : ""}
            {d.decided_by_name ? ` · ${d.decided_by_name}` : ""}
          </span>
        </span>
        <span className="muted small">Người gửi đã rút; finding trở lại trạng thái mở.</span>
      </div>
    );
  const accepted = d.decision === "accepted";
  const lowered = d.decision === "lowered";
  return (
    <div style={{ display: "grid", gap: 4 }}>
      <span style={{ display: "inline-flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <Pill tone={accepted || lowered ? "good" : "bad"} icon={accepted || lowered ? "check" : "close"}>
          {accepted ? "Chấp nhận" : lowered ? `Hạ mức: ${d.severity_before} → ${d.severity_after}` : "Từ chối"}
        </Pill>
        <span className="muted small">
          {d.decided_at ? date(d.decided_at) : ""}
          {d.decided_by_name ? ` · ${d.decided_by_name}` : ""}
        </span>
      </span>
      {d.decision_note && (
        <blockquote className="small" style={{ margin: 0, paddingLeft: 8, borderLeft: "2px solid var(--border)", whiteSpace: "pre-wrap" }}>
          {d.decision_note}
        </blockquote>
      )}
      {d.decision === "rejected" && !d.decision_note && <span className="small">Người duyệt chưa ghi lý do.</span>}
      {d.decision === "rejected" && (d.needed_evidence || own) && (
        <span className="small">
          <strong>Cần bổ sung:</strong> {d.needed_evidence ?? "người duyệt chưa nêu dẫn chứng cụ thể."}
        </span>
      )}
      <Reviewed d={d} />
      {own && <AddEvidence d={d} onChanged={onChanged} />}
      {own && noRoundsLeft(d) && (
        <span className="small">Đã hết lượt xét lại cho finding này: hãy trao đổi trực tiếp với lead.</span>
      )}
      <span className="muted small">
        {accepted ? "Không tính vào điểm; điểm đã được tính lại." : null}
        {lowered ? "Tính điểm theo mức mới; " : null}
        {!accepted && d.finding_status ? (FINDING_NOW[d.finding_status] ?? d.finding_status) : null}
      </span>
    </div>
  );
}

export const VERDICT: Record<DisputeAiVerdict, { label: string; tone: "good" | "bad" | "warn" }> = {
  finding_holds: { label: "AI: finding đúng", tone: "bad" },
  dispute_holds: { label: "AI: khiếu nại có lý", tone: "good" },
  unclear: { label: "AI: chưa đủ để kết luận", tone: "warn" },
};

/** The AI's conclusion and how sure it is of it, or (for the raiser) that nobody asked for one. */
export function AiVerdictLine({ d, own }: { d: Dispute; own: boolean }) {
  if (!d.ai_status) return own && d.decision !== "withdrawn" ? <span className="muted small">{NO_AI_YET}</span> : null;
  const v = d.ai_status === "done" && d.ai_verdict ? VERDICT[d.ai_verdict] : null;
  if (!v) return null;
  return (
    <span style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
      <Pill tone={v.tone}>{v.label}</Pill>
      {/* "Not enough to conclude" has no side to be confident about: the number would mislead. */}
      {d.ai_confidence != null && d.ai_verdict !== "unclear" && (
        <span className="muted small" title={`${Math.round(d.ai_confidence * 100)}%. ${CONFIDENCE_NOTE}`}>
          độ tin cậy {confidenceLevel(d.ai_confidence)}
        </span>
      )}
    </span>
  );
}

/** Under a finding on its review's page, where the notification of a decision leads: how its
 * dispute stands, why, and what the raiser can still do (docs/specs/37 §10). */
export function FindingDisputeNote({ d, own, onChanged }: { d: Dispute; own: boolean; onChanged: () => Promise<unknown> }) {
  const changed = async () => {
    await onChanged();
  };
  return (
    <section className="small" aria-label="Kết quả khiếu nại" style={{ marginTop: 10, padding: "8px 10px", borderRadius: 8, background: "var(--surface-2)", display: "grid", gap: 6, maxWidth: 720 }}>
      <strong>Khiếu nại {own ? "của bạn" : `của ${d.raised_by_name ?? "tác giả"}`}</strong>
      {d.decision ? <Outcome d={d} own={own} onChanged={changed} /> : <Waiting d={d} own={own} onChanged={changed} />}
      <AiVerdictLine d={d} own={own} />
      {d.ai_status === "done" && d.ai_stale && <span className="muted">Phản biện đã được sửa sau lần phân tích này.</span>}
      <Link href="/disputes">Xem đầy đủ ở trang Khiếu nại</Link>
    </section>
  );
}
