"use client";

import Link from "next/link";
import { useState } from "react";

import { REVIEW_MENU, ReviewTabs } from "@/components/ReviewTabs";
import { Alert, Card, EmptyState, Loading, Message, PageHeader, Pill, Segmented, SeverityBadge } from "@/components/ui";
import { AiVerdictLine, Outcome, Waiting } from "@/components/DisputeOutcome";
import { DisputeHistory } from "@/components/DisputeOwn";
import { mutate as mutateAll } from "swr";

import { ApiError, api, can, canBeyondOwn, useApi } from "@/lib/api";
import { CONFIDENCE_NOTE, NO_AI_YET, type Seen, editedSince, needsEvidence, seenNow } from "@/lib/disputes";
import { date, dateTime } from "@/lib/format";
import type { Dispute, DisputeAiDetail, Me, Severity } from "@/lib/types";

/** A rejection says why (feedback #5; the server refuses fewer characters). */
const REJECT_NOTE_MIN = 10;

/** needs: one's own rejected ones that may still be answered with evidence. */
type Status = "pending" | "needs" | "all";
/** team: what you decide or oversee; mine: what you raised yourself. */
type Scope = "team" | "mine";

/** One decision for several disputes; `needed`: the evidence that would change a rejection;
 * `seen`: when each argument was last edited as the decider read it (the list refreshes while
 * they write: a later edit must not be decided unread). */
type Bulk = { decision: "accepted" | "rejected"; note: string; needed: string; seen: Seen };
type Decision = "accepted" | "rejected" | "lowered";
const BELOW: Record<string, ("high" | "medium" | "low")[]> = {
  critical: ["high", "medium", "low"],
  high: ["medium", "low"],
  medium: ["low"],
};

/** The levels this decider may lower the finding to (critical to low: manager or admin). */
function lowerLevels(d: Dispute): ("high" | "medium" | "low")[] {
  const all = BELOW[d.finding_severity ?? ""] ?? [];
  return d.finding_severity === "critical" && !d.can_lower_far ? all.filter((s) => s !== "low") : all;
}

export default function DisputesPage() {
  const { data: me } = useApi<Me>("/auth/me");
  // docs/specs/21: who decides disputes (dispute.decide) gets "Cần duyệt"; who sees others'
  // reviews (review.view wider than "own") gets "Trong dự án"; otherwise one's own list only.
  const isLead = can(me, "dispute.decide");
  const oversees = isLead || canBeyondOwn(me, "review.view");
  const [statusChoice, setStatus] = useState<Status>("pending");
  const [scopeChoice, setScope] = useState<Scope>("team");
  const scope: Scope = oversees ? scopeChoice : "mine";
  const mine = scope === "mine";
  const status: Status = statusChoice === "needs" && !mine ? "pending" : statusChoice;
  const { data, error, mutate } = useApi<Dispute[]>(me ? `/disputes?pending=${status === "pending"}&mine=${mine}` : null, {
    // Poll while an AI analysis is queued or running.
    refreshInterval: (latest) =>
      latest?.some((d) => d.ai_status === "queued" || d.ai_status === "running") ? 4000 : 0,
  });
  // How many of one's own were rejected and wait for evidence: they are not in the pending list.
  // The same request as "Tất cả" of one's own, so opening that list sends nothing new.
  const { data: ownAll } = useApi<Dispute[]>(me && mine ? "/disputes?pending=false&mine=true" : null);
  const needs = ownAll?.filter(needsEvidence).length ?? 0;
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  // Several analyses asked for at once (docs/specs/36 §3): the lead's own choice to spend.
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [sending, setSending] = useState(false);
  // One decision being written for the picked ones.
  const [bulk, setBulk] = useState<Bulk | null>(null);
  // The decision being written: the lead may add an answer the developer will read.
  const [deciding, setDeciding] = useState<{ id: number; decision: Decision; note: string; needed: string; severity: string; seen: string | null } | null>(null);

  /** Both lists (pending and all) and the finding's review hold this row. */
  const refreshAll = (d: Dispute) =>
    mutateAll((key) => typeof key === "string" && (key.startsWith("/disputes") || (!!d.review_id && key.startsWith(`/reviews/${d.review_id}`))));

  async function decide(dispute: Dispute, decision: Decision, note: string, severity: string, needed: string, seen: string | null) {
    if (decision === "rejected" && note.trim().length < REJECT_NOTE_MIN) {
      setMessage(`Ghi lý do từ chối (ít nhất ${REJECT_NOTE_MIN} ký tự) để người khiếu nại biết.`);
      return;
    }
    setBusy(dispute.id);
    try {
      // The argument as read: an edit since then is refused (409) instead of decided unseen.
      await api.post(`/disputes/${dispute.id}/decide`, {
        decision,
        severity: decision === "lowered" ? severity : null,
        note: note.trim() || null,
        needed_evidence: decision === "rejected" ? needed.trim() || null : null,
        seen_edited_at: seen,
      });
      setMessage(
        decision === "accepted"
          ? "Đã chấp nhận; điểm đã được tính lại."
          : decision === "lowered"
            ? `Đã hạ finding xuống ${severity}; điểm đã được tính lại.`
            : "Đã từ chối khiếu nại.",
      );
      setDeciding(null);
      // Both lists (pending and all) hold this row; revalidate whichever is cached.
      await refreshAll(dispute);
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
      if (e instanceof ApiError && e.status === 409) {
        // Withdrawn or decided meanwhile: the form goes with the refreshed row. Only edited: it
        // stays with what was written, and asks to read the new argument.
        await refreshAll(dispute);
      }
    } finally {
      setBusy(null);
    }
  }

  async function decideMany(list: Dispute[], { decision, note, needed, seen }: Bulk) {
    const what = decision === "accepted" ? "Chấp nhận" : "Từ chối";
    setSending(true);
    try {
      const out: { decided: number[]; failed: { id: number; error: string }[] } = { decided: [], failed: [] };
      // The endpoint takes 50 at a time. A part that cannot be sent leaves the others as decided.
      for (let at = 0; at < list.length; at += 50) {
        const part = list.slice(at, at + 50);
        try {
          const got = await api.post<typeof out>("/disputes/decide", {
            decision,
            note: note.trim() || null,
            needed_evidence: decision === "rejected" ? needed.trim() || null : null,
            items: part.map((d) => ({ id: d.id, seen_edited_at: seen[d.id] ?? null })),
          });
          out.decided.push(...got.decided);
          out.failed.push(...got.failed);
        } catch (e) {
          const error = e instanceof ApiError ? e.message : String(e);
          out.failed.push(...part.map((d) => ({ id: d.id, error })));
        }
      }
      const why = out.failed
        .slice(0, 5)
        .map((x) => `#${x.id}: ${x.error}`)
        .join("; ");
      setMessage(
        out.failed.length === 0
          ? `Đã ${what.toLowerCase()} ${out.decided.length} khiếu nại; điểm đã được tính lại.`
          : `Đã ${what.toLowerCase()} ${out.decided.length} khiếu nại, ${out.failed.length} không duyệt được (${why}).`,
      );
      // What was refused or not sent stays picked, with the answer as written.
      if (out.failed.length === 0) setBulk(null);
      setPicked(new Set(out.failed.map((x) => x.id)));
      await mutate();
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setSending(false);
    }
  }

  // `again`: how many of them already have an analysis, which the new run replaces.
  async function askAiMany(ids: number[], again?: number) {
    const ask =
      again === undefined
        ? `Nhờ AI phân tích ${ids.length} khiếu nại? Mỗi khiếu nại là một lần gọi model (tốn ngân sách LLM).`
        : `Phân tích lại toàn bộ ${ids.length} khiếu nại đang chờ duyệt?\n\n` +
          `Mỗi khiếu nại là một lần gọi model (tốn ngân sách LLM)` +
          (again > 0 ? `; ${again} khiếu nại đã có phân tích sẽ bị thay bằng kết quả mới.` : ".");
    if (!ids.length || !window.confirm(ask)) return;
    setSending(true);
    try {
      const out: { started: number[]; failed: { id: number; error: string }[] } = { started: [], failed: [] };
      // The endpoint takes 100 at a time.
      for (let at = 0; at < ids.length; at += 100) {
        const part = await api.post<typeof out>("/disputes/ai-check", { ids: ids.slice(at, at + 100) });
        out.started.push(...part.started);
        out.failed.push(...part.failed);
      }
      const why = out.failed
        .slice(0, 5)
        .map((x) => `#${x.id}: ${x.error}`)
        .join("; ");
      setMessage(
        out.failed.length === 0
          ? `Đã nhờ AI phân tích ${out.started.length} khiếu nại; kết quả hiện dần sau ít phút.`
          : `Đã gửi ${out.started.length} khiếu nại, ${out.failed.length} không chạy được (${why}).`,
      );
      setBulk(null);
      setPicked(new Set());
      await mutate();
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setSending(false);
    }
  }

  async function askAi(dispute: Dispute) {
    setBusy(dispute.id);
    try {
      await api.post(`/disputes/${dispute.id}/ai-check`, {});
      setMessage("Đã nhờ AI phân tích lại; kết quả hiện dưới lý do khiếu nại sau ít phút. Bạn vẫn là người quyết định.");
      await mutate();
    } catch (e) {
      setMessage(`Lỗi: ${e instanceof ApiError ? e.message : String(e)}`);
    } finally {
      setBusy(null);
    }
  }

  // "Cần duyệt" lists others' disputes; your own are under "Của tôi".
  const rows = (data ?? []).filter((d) => (mine || d.raised_by !== me?.id) && (status !== "needs" || needsEvidence(d)));
  const pickable = status === "pending" ? rows.filter((d) => d.can_ai_check || d.can_decide) : [];
  const chosen = pickable.filter((d) => picked.has(d.id));
  const forAi = chosen.filter((d) => d.can_ai_check);
  const forDecision = chosen.filter((d) => d.can_decide);
  /** Tick or untick; a row ticked while an answer is being written is read as it is now. */
  function pick(next: Set<number>) {
    setPicked(next);
    if (!bulk) return;
    if (forDecision.length === 0 || next.size === 0) return setBulk(null);
    setBulk({ ...bulk, seen: { ...bulk.seen, ...seenNow(rows.filter((d) => next.has(d.id) && !picked.has(d.id))) } });
  }
  /** Another list: what was picked in this one, and its answer, go with it. */
  function leaveList() {
    setPicked(new Set());
    setBulk(null);
  }
  const allAi = status === "pending" ? rows.filter((d) => d.can_ai_check) : [];
  const counts = data && status === "all" ? tally(rows) : null;
  const title = mine ? "Khiếu nại của tôi" : isLead ? "Duyệt khiếu nại" : "Khiếu nại trong dự án";

  return (
    <>
      <PageHeader
        eyebrow={REVIEW_MENU}
        title={title}
        subtitle={
          mine
            ? "Khiếu nại bạn đã gửi, trạng thái và kết quả duyệt kèm phản hồi của người duyệt. Bạn khiếu nại từng finding ở trang review."
            : "Khiếu nại được chấp nhận sẽ không tính vào điểm và các chỉ số liên quan được tính lại ngay."
        }
        actions={
          <span style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {oversees && (
              <Segmented
                label="Phạm vi"
                value={scope}
                onChange={(next) => {
                  setScope(next);
                  leaveList();
                }}
                options={[
                  { value: "team", label: isLead ? "Cần duyệt" : "Trong dự án" },
                  { value: "mine", label: "Của tôi" },
                ]}
              />
            )}
            <Segmented
              label="Trạng thái"
              value={status}
              onChange={(next) => {
                setStatus(next);
                leaveList();
              }}
              options={[
                { value: "pending", label: "Đang chờ duyệt" },
                ...(mine ? [{ value: "needs" as const, label: `Bị từ chối, còn bổ sung được${ownAll ? ` (${needs})` : ""}` }] : []),
                { value: "all", label: "Tất cả" },
              ]}
            />
          </span>
        }
      />
      <ReviewTabs current="/disputes" />
      <Message text={message} onClose={() => setMessage(null)} />
      {counts && (
        <p className="muted small" role="status">
          {counts.total} khiếu nại · {counts.pending} đang chờ · {counts.accepted} được chấp nhận · {counts.rejected} bị từ chối
          {counts.withdrawn ? ` · ${counts.withdrawn} đã rút` : ""}
        </p>
      )}

      {error && data && <Alert tone="error">Chưa tải lại được danh sách: {error.message}</Alert>}
      {!data ? (
        <Loading error={error} rows={4} />
      ) : rows.length === 0 ? (
        <Card>
          <EmptyState
            icon="scale"
            title={status === "pending" ? "Không có khiếu nại nào đang chờ" : status === "needs" ? "Không có khiếu nại nào cần bổ sung dẫn chứng" : mine ? "Bạn chưa gửi khiếu nại nào" : "Chưa có khiếu nại nào"}
          >
            {mine && status === "pending" && needs > 0 && `${needs} khiếu nại bị từ chối còn bổ sung dẫn chứng được. `}
            {mine && status === "pending" && "Chọn Tất cả để xem cả các khiếu nại đã được duyệt."}
          </EmptyState>
        </Card>
      ) : (
        <Card flush>
          {allAi.length > 0 && chosen.length === 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", padding: "8px 12px" }}>
              <button
                className="sm"
                disabled={sending}
                onClick={() =>
                  askAiMany(
                    allAi.map((d) => d.id),
                    allAi.filter((d) => d.ai_status === "done").length,
                  )
                }
                title="AI mở mã nguồn của repo để kiểm lại từng khiếu nại đang chờ duyệt; mỗi khiếu nại một lần gọi model."
              >
                {sending ? "Đang gửi…" : `Phân tích lại toàn bộ (${allAi.length})`}
              </button>
              <span className="muted small">Chạy AI cho mọi khiếu nại đang chờ duyệt trong danh sách; sẽ hỏi lại trước khi chạy.</span>
            </div>
          )}
          {chosen.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", padding: "8px 12px" }} role="status">
              <span>
                Đã chọn <strong>{chosen.length}</strong> / {pickable.length}
              </span>
              {forAi.length > 0 && (
                <button
                  className="primary sm"
                  disabled={sending}
                  onClick={() => askAiMany(forAi.map((d) => d.id))}
                  title="AI mở mã nguồn của repo để kiểm từng luận điểm; mỗi khiếu nại một lần gọi model."
                >
                  {sending ? "Đang gửi…" : `Nhờ AI phân tích ${forAi.length} khiếu nại`}
                </button>
              )}
              {forDecision.length > 0 && (
                <>
                  <button className="sm" disabled={sending} onClick={() => setBulk({ decision: "accepted", note: "", needed: "", seen: seenNow(forDecision) })}>
                    Chấp nhận {forDecision.length}
                  </button>
                  <button className="sm" disabled={sending} onClick={() => setBulk({ decision: "rejected", note: "", needed: "", seen: seenNow(forDecision) })}>
                    Từ chối {forDecision.length}
                  </button>
                  <span className="muted small">Một quyết định, một lý do cho các khiếu nại đã chọn; hạ mức thì duyệt từng cái.</span>
                </>
              )}
            </div>
          )}
          {bulk && forDecision.length > 0 && (
            <BulkForm
              key={bulk.decision}
              bulk={bulk}
              count={forDecision.length}
              edited={editedSince(forDecision, bulk.seen)}
              busy={sending}
              onChange={setBulk}
              onCancel={() => setBulk(null)}
              onSend={() => void decideMany(forDecision, bulk)}
            />
          )}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {pickable.length > 0 && (
                    <th style={{ width: 28 }}>
                      <input
                        type="checkbox"
                        aria-label="Chọn tất cả khiếu nại có thể nhờ AI phân tích"
                        checked={chosen.length === pickable.length}
                        onChange={() => pick(chosen.length === pickable.length ? new Set() : new Set(pickable.map((d) => d.id)))}
                      />
                    </th>
                  )}
                  <th>Gửi lúc</th>
                  <th>Finding</th>
                  {!mine && <th>Người khiếu nại</th>}
                  <th>Lý do</th>
                  <th>Trạng thái &amp; kết quả</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((d) => {
                  const canDecide = !!d.can_decide;
                  return (
                    <tr key={d.id}>
                      {pickable.length > 0 && (
                        <td>
                          {(d.can_ai_check || d.can_decide) && (
                            <input
                              type="checkbox"
                              aria-label={`Chọn khiếu nại của finding ${d.finding_title ?? d.finding_id}`}
                              checked={picked.has(d.id)}
                              onChange={() => {
                                const next = new Set(picked);
                                if (next.has(d.id)) next.delete(d.id);
                                else next.add(d.id);
                                pick(next);
                              }}
                            />
                          )}
                        </td>
                      )}
                      <td className="muted small">{d.created_at ? dateTime(d.created_at) : "—"}</td>
                      <td style={{ whiteSpace: "normal", minWidth: 220 }}>
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                          {d.finding_severity && <SeverityBadge severity={d.finding_severity} />}
                          {d.review_id ? (
                            <Link href={`/reviews/${d.review_id}#finding-${d.finding_id}`}>{d.finding_title ?? `#${d.finding_id}`}</Link>
                          ) : (
                            <span>{d.finding_title ?? `#${d.finding_id}`}</span>
                          )}
                        </div>
                        {d.finding_file_path && (
                          <code className="small muted">
                            {d.finding_file_path}
                            {d.finding_line_start ? `:${d.finding_line_start}` : ""}
                          </code>
                        )}
                      </td>
                      {!mine && <td>{d.raised_by_name ?? "—"}</td>}
                      <td style={{ whiteSpace: "normal", maxWidth: 420 }}>
                        {d.kind && (
                          <div style={{ marginBottom: 4 }}>
                            <Pill tone="info">
                              {d.kind === "severity"
                                ? `Sai mức độ${d.proposed_severity ? `: đề xuất ${d.proposed_severity}` : ""}`
                                : "Finding sai"}
                            </Pill>
                          </div>
                        )}
                        <span style={{ whiteSpace: "pre-wrap" }}>{d.reason}</span>
                        {d.missing_reference && (
                          <div>
                            <Pill tone="warn">Chưa dẫn ADR / ticket</Pill>{" "}
                            <span className="muted">
                              Lý do nói đã có ADR hoặc rủi ro đã chấp nhận nhưng không dẫn mã, link: yêu cầu bổ sung trước khi duyệt.
                            </span>
                          </div>
                        )}
                        {d.reason_edited_at && <div className="muted small">Sửa lúc {dateTime(d.reason_edited_at)}</div>}
                        {(d.earlier?.length ?? 0) > 0 && <Earlier d={d} />}
                        <AiAnalysis d={d} own={d.raised_by === me?.id} />
                        <DisputeHistory d={d} />
                      </td>
                      <td style={{ whiteSpace: "normal", minWidth: 220, maxWidth: 380 }}>
                        {d.decision ? (
                          <Outcome
                            d={d}
                            own={d.raised_by === me?.id}
                            onChanged={async (text) => {
                              setMessage(text);
                              await refreshAll(d);
                            }}
                          />
                        ) : canDecide && deciding?.id === d.id ? (
                          <form
                            style={{ display: "grid", gap: 6 }}
                            onSubmit={(e) => {
                              e.preventDefault();
                              void decide(d, deciding.decision, deciding.note, deciding.severity, deciding.needed, deciding.seen);
                            }}
                          >
                            {(d.reason_edited_at ?? null) !== deciding.seen && (
                              <Alert tone="warning">
                                Phản biện vừa được sửa. Đọc lại rồi bấm{" "}
                                <button type="button" className="sm" onClick={() => setDeciding({ ...deciding, seen: d.reason_edited_at ?? null })}>
                                  Đã đọc bản mới
                                </button>
                              </Alert>
                            )}
                            <label className="adm-field">
                              <span className="small muted">
                                {deciding.decision === "accepted"
                                  ? `Chấp nhận (finding sai, bỏ khỏi điểm): phản hồi cho ${d.raised_by_name ?? "người khiếu nại"} (tuỳ chọn)`
                                  : deciding.decision === "lowered"
                                    ? `Hạ mức (finding vẫn mở, tính điểm theo mức mới): phản hồi cho ${d.raised_by_name ?? "người khiếu nại"} (tuỳ chọn)`
                                    : `Từ chối: lý do cho ${d.raised_by_name ?? "người khiếu nại"} (bắt buộc, ít nhất ${REJECT_NOTE_MIN} ký tự)`}
                              </span>
                              <textarea
                                rows={3}
                                maxLength={2000}
                                required={deciding.decision === "rejected"}
                                minLength={deciding.decision === "rejected" ? REJECT_NOTE_MIN : undefined}
                                autoFocus
                                value={deciding.note}
                                onChange={(e) => setDeciding({ ...deciding, note: e.target.value })}
                                placeholder={deciding.decision === "rejected" ? "Vì sao finding vẫn đúng…" : "Ghi chú thêm…"}
                              />
                            </label>
                            {deciding.decision === "rejected" && (
                              <label className="adm-field">
                                <span className="small muted">Cần bổ sung dẫn chứng gì để được xét lại (nên ghi)</span>
                                <textarea
                                  rows={2}
                                  maxLength={1000}
                                  value={deciding.needed}
                                  onChange={(e) => setDeciding({ ...deciding, needed: e.target.value })}
                                  placeholder="Vd. chỉ ra dòng code kiểm tra đầu vào, hoặc mã ADR…"
                                />
                              </label>
                            )}
                            {deciding.decision === "lowered" && (
                              <label className="adm-field">
                                <span className="small muted">Mức mới</span>
                                <select value={deciding.severity} onChange={(e) => setDeciding({ ...deciding, severity: e.target.value })}>
                                  {lowerLevels(d).map((s) => (
                                    <option key={s} value={s}>
                                      {s}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}
                            <span style={{ display: "flex", gap: 6 }}>
                              <button
                                type="submit"
                                className="primary sm"
                                disabled={busy === d.id || (deciding.decision === "rejected" && deciding.note.trim().length < REJECT_NOTE_MIN)}
                              >
                                {deciding.decision === "accepted"
                                  ? "Xác nhận chấp nhận"
                                  : deciding.decision === "lowered"
                                    ? "Xác nhận hạ mức"
                                    : "Xác nhận từ chối"}
                              </button>
                              <button type="button" className="ghost sm" disabled={busy === d.id} onClick={() => setDeciding(null)}>
                                Huỷ
                              </button>
                            </span>
                          </form>
                        ) : canDecide ? (
                          <span style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                            <button
                              className={d.kind === "severity" ? "sm" : "primary sm"}
                              disabled={busy === d.id}
                              title="Finding sai: bỏ khỏi điểm."
                              onClick={() => setDeciding({ id: d.id, decision: "accepted", note: "", needed: "", severity: "", seen: d.reason_edited_at ?? null })}
                            >
                              Chấp nhận
                            </button>
                            {lowerLevels(d).length > 0 && (
                              <button
                                className={d.kind === "severity" ? "primary sm" : "sm"}
                                disabled={busy === d.id}
                                title="Finding đúng nhưng mức quá nặng: giữ finding, đổi mức, tính lại điểm."
                                onClick={() =>
                                  setDeciding({
                                    id: d.id,
                                    decision: "lowered",
                                    seen: d.reason_edited_at ?? null,
                                    note: "",
                                    needed: "",
                                    severity:
                                      lowerLevels(d).find((s) => s === d.proposed_severity) ?? lowerLevels(d)[0],
                                  })
                                }
                              >
                                Hạ mức
                              </button>
                            )}
                            <button className="sm" disabled={busy === d.id} onClick={() => setDeciding({ id: d.id, decision: "rejected", note: "", needed: "", severity: "", seen: d.reason_edited_at ?? null })}>
                              Từ chối
                            </button>
                            {(d.can_ai_check || d.ai_status === "queued" || d.ai_status === "running") && (
                              <button
                                className="sm"
                                disabled={busy === d.id || !d.can_ai_check}
                                onClick={() => askAi(d)}
                                title="AI đọc lại finding, lý do khiếu nại và mã nguồn ở commit đã review rồi nêu bên nào có lý; bạn vẫn quyết định. Tốn ngân sách LLM."
                              >
                                {d.ai_status === "queued" || d.ai_status === "running"
                                  ? "AI đang phân tích…"
                                  : d.ai_status === "done" || d.ai_status === "failed"
                                    ? "Nhờ AI phân tích lại"
                                    : "Nhờ AI phân tích"}
                              </button>
                            )}
                          </span>
                        ) : (
                          <Waiting d={d} own={d.raised_by === me?.id} onChanged={async (text) => {
                            setMessage(text);
                            await refreshAll(d);
                          }} />
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}

/** One answer sent to the raiser of each picked dispute. */
function BulkForm(props: {
  bulk: Bulk;
  count: number;
  /** The picked ones whose argument was edited since it was read. */
  edited: Dispute[];
  busy: boolean;
  onChange: (next: Bulk) => void;
  onCancel: () => void;
  onSend: () => void;
}) {
  const { bulk, count, edited, busy, onChange, onCancel, onSend } = props;
  const rejects = bulk.decision === "rejected";
  const short = rejects && bulk.note.trim().length < REJECT_NOTE_MIN;
  return (
    <form
      style={{ display: "grid", gap: 6, maxWidth: 640, padding: "0 12px 12px" }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!short) onSend();
      }}
    >
      {edited.length > 0 && (
        <Alert tone="warning">
          Phản biện vừa được sửa: {edited.map((d) => d.finding_title ?? `#${d.id}`).join("; ")}. Đọc lại rồi bấm{" "}
          <button type="button" className="sm" onClick={() => onChange({ ...bulk, seen: { ...bulk.seen, ...seenNow(edited) } })}>
            Đã đọc bản mới
          </button>
        </Alert>
      )}
      <label className="adm-field">
        <span className="small muted">
          {rejects
            ? `Từ chối ${count} khiếu nại: lý do gửi cho từng người (bắt buộc, ít nhất ${REJECT_NOTE_MIN} ký tự)`
            : `Chấp nhận ${count} khiếu nại (finding sai, bỏ khỏi điểm): phản hồi cho từng người (tuỳ chọn)`}
        </span>
        <textarea rows={3} maxLength={2000} required={rejects} autoFocus value={bulk.note} onChange={(e) => onChange({ ...bulk, note: e.target.value })} />
      </label>
      {rejects && (
        <label className="adm-field">
          <span className="small muted">Cần bổ sung dẫn chứng gì để được xét lại (nên ghi)</span>
          <textarea
            rows={2}
            maxLength={1000}
            value={bulk.needed}
            onChange={(e) => onChange({ ...bulk, needed: e.target.value })}
            placeholder="Vd. chỉ ra dòng code kiểm tra đầu vào, hoặc mã ADR…"
          />
        </label>
      )}
      <span style={{ display: "flex", gap: 6 }}>
        <button type="submit" className="primary sm" disabled={busy || short}>
          {busy ? "Đang gửi…" : rejects ? `Xác nhận từ chối ${count}` : `Xác nhận chấp nhận ${count}`}
        </button>
        <button type="button" className="ghost sm" disabled={busy} onClick={onCancel}>
          Huỷ
        </button>
      </span>
    </form>
  );
}

function tally(list: Dispute[]) {
  return {
    total: list.length,
    pending: list.filter((d) => !d.decision).length,
    accepted: list.filter((d) => d.decision === "accepted" || d.decision === "lowered").length,
    rejected: list.filter((d) => d.decision === "rejected").length,
    withdrawn: list.filter((d) => d.decision === "withdrawn").length,
  };
}

/** Earlier disputes of this finding (a new one after a rejection): their outcome and answer. */
function Earlier({ d }: { d: Dispute }) {
  const text: Record<string, string> = { accepted: "chấp nhận", rejected: "bị từ chối", withdrawn: "đã rút", lowered: "được hạ mức" };
  return (
    <ul className="muted small" style={{ margin: "6px 0 0", paddingLeft: 16 }}>
      {d.earlier!.map((e) => (
        <li key={e.id}>
          Lần trước{e.decided_at ? ` (${date(e.decided_at)})` : ""}: {text[e.decision ?? ""] ?? "chưa duyệt"}
          {e.decision_note ? ` vì: ${e.decision_note}` : ""}
        </li>
      ))}
    </ul>
  );
}

// A commit the reason names: a link, or a sha of 8+ hex characters with a digit and a letter.
const CITES_COMMIT = /\/-\/commit\/[0-9a-f]{7,40}|(?<![\w/.-])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,40}(?![\w/-])/i;

/** The AI second look at a dispute, for the lead before deciding (never a decision). */
const MECHANISM: Record<string, { label: string; tone: "good" | "bad" | "warn" | "info" }> = {
  correct: { label: "Cơ chế đúng như finding nói", tone: "bad" },
  partial: { label: "Cơ chế đúng một phần", tone: "warn" },
  wrong: { label: "Cơ chế không xảy ra", tone: "good" },
  unknown: { label: "Chưa đủ dữ liệu về cơ chế", tone: "info" },
};
const ACTION: Record<string, string> = {
  keep: "Giữ finding (từ chối khiếu nại)",
  lower: "Hạ mức finding",
  close_fixed: "Lỗi có thật, đã sửa sau: từ chối khiếu nại, tác giả gửi Yêu cầu đóng kèm commit sửa",
  close_accepted_risk: "Rủi ro đã được chấp nhận: từ chối khiếu nại, tác giả gửi Yêu cầu đóng kèm phản biện",
  drop: "Finding sai (chấp nhận khiếu nại)",
};
const CLAIM: Record<string, { label: string; tone: "good" | "bad" | "warn" }> = {
  verified: { label: "Đã kiểm: đúng", tone: "good" },
  refuted: { label: "Đã kiểm: sai", tone: "bad" },
  to_verify: { label: "Lead cần xác minh", tone: "warn" },
};

/** The structured part of the analysis (docs/specs/36 §3): what to do, and each claim's fate. */
function AiDetail({ detail, current, own }: { detail: DisputeAiDetail; current: Severity | null; own: boolean }) {
  const mechanism = detail.mechanism ? MECHANISM[detail.mechanism] : null;
  const claims = detail.claims ?? [];
  return (
    <div style={{ display: "grid", gap: 6, marginTop: 2 }}>
      <span style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        {mechanism && <Pill tone={mechanism.tone}>{mechanism.label}</Pill>}
        {detail.suggested_severity && (
          <span>
            Mức đề xuất: <SeverityBadge severity={detail.suggested_severity} />
            {current && current !== detail.suggested_severity ? <span className="muted"> (đang là {current})</span> : null}
          </span>
        )}
      </span>
      {detail.severity_reason && <span className="muted">{detail.severity_reason}</span>}
      {detail.comparison && <span className="muted">So với khiếu nại cùng lỗi: {detail.comparison}</span>}
      {detail.action && (
        <span>
          <strong>Hướng xử lý đề xuất:</strong> {ACTION[detail.action] ?? detail.action}
        </span>
      )}
      {claims.length > 0 && (
        <table className="small" style={{ width: "100%" }}>
          <thead>
            <tr>
              <th style={{ textAlign: "left" }}>Luận điểm của người gửi</th>
              <th style={{ textAlign: "left", whiteSpace: "nowrap" }}>Kết quả kiểm</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((c, i) => (
              <tr key={i}>
                <td style={{ whiteSpace: "normal", verticalAlign: "top" }}>{c.claim}</td>
                <td style={{ whiteSpace: "normal", verticalAlign: "top" }}>
                  <Pill tone={CLAIM[c.status]?.tone ?? "warn"}>{own && c.status === "to_verify" ? "Chưa chứng minh được" : (CLAIM[c.status]?.label ?? c.status)}</Pill>
                  {c.note && <div className="muted">{c.note}</div>}
                  {c.how && (
                    <div>
                      <strong>{own ? "Dẫn chứng còn thiếu:" : "Cần kiểm:"}</strong> {c.how}
                    </div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {detail.anchors?.head_sha && detail.anchors.lines && (
        <span>
          <strong>Hai mốc:</strong> review đọc commit <code>{(detail.anchors.reviewed_sha ?? "").slice(0, 8)}</code>; nhánh
          mặc định hiện ở <code>{detail.anchors.head_sha.slice(0, 8)}</code>
          {detail.anchors.lines === "not_on_branch" ? "; " : ", các dòng bị gắn cờ "}
          {detail.anchors.lines === "not_on_branch" ? (
            "thay đổi này chưa nằm trên nhánh mặc định (chưa merge) nên không so được."
          ) : detail.anchors.lines === "unchanged" ? (
            "còn nguyên."
          ) : (
            <>
              <Pill tone="warn">{detail.anchors.lines === "file_gone" ? "không còn (file đã xoá / đổi tên)" : "đã thay đổi"}</Pill>{" "}
              Nếu lỗi đã được sửa sau review: từ chối khiếu nại và hướng tác giả dùng <strong>Yêu cầu đóng</strong> kèm
              commit sửa, finding được ghi là đã sửa thay vì sai.
            </>
          )}
        </span>
      )}
      {detail.related && detail.related.length > 0 && (
        <span className="muted">
          Cùng gốc với:{" "}
          {detail.related
            .map((r) => `#${r.id}${r.suggested_severity ? ` (AI đề xuất ${r.suggested_severity})` : ""}`)
            .join(", ")}
          . AI đã được cho xem các phân tích đó để kết luận nhất quán.
        </span>
      )}
      <span className="muted">
        {detail.opened_source
          ? "AI đã tự mở mã nguồn của repo để kiểm các luận điểm."
          : "AI chỉ đọc phần mã được gửi kèm, không mở được repo: luận điểm ngoài phần đó chưa kiểm được."}
      </span>
    </div>
  );
}

function AiAnalysis({ d, own }: { d: Dispute; own: boolean }) {
  if (!d.ai_status)
    return own && d.decision !== "withdrawn" ? (
      <div className="muted small" style={{ marginTop: 8 }}>
        {NO_AI_YET}
      </div>
    ) : null;
  const box = { marginTop: 8, padding: "8px 10px", borderRadius: 8, background: "var(--surface-2)" } as const;
  if (d.ai_status === "queued" || d.ai_status === "running")
    return (
      <div className="small muted" style={box} role="status" aria-live="polite">
        {d.ai_status === "queued" ? "Đang chờ AI phân tích…" : "AI đang đọc finding và mã nguồn…"}
      </div>
    );
  if (d.ai_status === "failed")
    return (
      <div className="small" style={box} role="status">
        <Pill tone="bad">AI chưa phân tích được</Pill> <span className="muted">{d.ai_reason}</span>
      </div>
    );
  return (
    <div className="small" style={{ ...box, display: "grid", gap: 4 }} role="status">
      <span style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
        <AiVerdictLine d={d} own={own} />
        {d.ai_evidence && <code>{d.ai_evidence}</code>}
      </span>
      {d.ai_reason && <span>{d.ai_reason}</span>}
      {d.ai_detail && <AiDetail detail={d.ai_detail} current={d.finding_severity} own={own} />}
      {d.ai_stale && <span className="muted">Phản biện đã được sửa sau lần phân tích này{own ? "." : ": nên nhờ AI phân tích lại."}</span>}
      {/* Only a dispute from before the kinds: since then "already fixed" is a close request. */}
      {!own && !d.kind && d.ai_verdict !== "dispute_holds" && CITES_COMMIT.test(d.reason ?? "") && (
        <span className="muted">
          Khiếu nại dẫn một commit sửa: chấp nhận khiếu nại nghĩa là finding sai. Lỗi có thật lúc review và đã sửa
          sau đó thì thuộc luồng Đóng finding (đã sửa).
        </span>
      )}
      {d.ai_confidence != null && d.ai_verdict !== "unclear" && <span className="muted">Độ tin cậy: {CONFIDENCE_NOTE.charAt(0).toLowerCase() + CONFIDENCE_NOTE.slice(1)}</span>}
      <span className="muted">{own ? "Nhận xét của AI chỉ để tham khảo; người duyệt quyết định." : "Chỉ để tham khảo: bạn vẫn là người chấp nhận hoặc từ chối."}</span>
    </div>
  );
}
