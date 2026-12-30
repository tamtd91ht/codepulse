"use client";

import Link from "next/link";
import { use, useEffect, useRef, useState } from "react";

import { ReviewCriteriaCard } from "@/components/CriteriaScores";
import { FindingDisputeNote } from "@/components/DisputeOutcome";
import { CloseActions, ClosureNote } from "@/components/FindingClose";
import { Icon } from "@/components/icons";
import { authorLabel } from "@/components/LinkReviewAuthor";
import { BasisCard, basisSummary, changedRules, previousRun } from "@/components/ReviewBasis";
import { announceReviewQueued } from "@/components/ReviewActivity";
import { StaticFindingsCard } from "@/components/StaticFindings";
import { TaskStrip } from "@/components/tasks/TaskStrip";
import { MrImpactCard } from "@/components/TestcaseImpact";
import { Alert, Avatar, Card, EmptyState, ExternalLink, IdChip, Loading, PageHeader, Pill, SeverityBadge } from "@/components/ui";
import { ApiError, api, can, canIn, useApi } from "@/lib/api";
import { CATEGORY_LABEL, TRIGGER_LABEL, VERDICT_LABEL, date, num } from "@/lib/format";
import { aiAtWork, noRoundsLeft, standingDispute } from "@/lib/disputes";
import type { Dispute, Finding, FindingClosure, Me, MrJira, Repo, ReviewDetail, StaticBasis } from "@/lib/types";

const STATUS_LABEL: Record<string, string> = {
  open: "Đang mở",
  fixed: "Đã sửa",
  disputed: "Đang khiếu nại",
  accepted_risk: "Chấp nhận rủi ro",
  false_positive: "Không phải lỗi (đã duyệt)",
  rejected: "Kiểm chứng bác bỏ (không chấm điểm)",
};
const VERIFIED_LABEL: Record<string, { label: string; tone?: "good" | "bad" | "warn" | "info" }> = {
  confirmed: { label: "✔ đã kiểm chứng", tone: "good" },
  downgraded: { label: "↓ hạ mức sau kiểm chứng", tone: "info" },
  rejected: { label: "✘ bác bỏ", tone: "good" },
  unverified: { label: "? chưa kiểm chứng được", tone: "warn" },
};
const FINDING_TONE: Record<string, "good" | "bad" | "warn" | "info" | undefined> = {
  open: undefined,
  fixed: "good",
  disputed: "warn",
  accepted_risk: "info",
  false_positive: "good",
  rejected: "good",
};
const REVIEW_STATUS: Record<string, { label: string; tone?: "good" | "bad" | "warn" | "info" }> = {
  done: { label: "Đã review", tone: "good" },
  superseded: { label: "Đã thay bằng lần mới", tone: "info" },
  failed: { label: "Lỗi", tone: "bad" },
  skipped: { label: "Bỏ qua", tone: "warn" },
  pending: { label: "Đang chờ", tone: "info" },
  running: { label: "Đang chạy", tone: "info" },
};

/** What a response to a finding says (docs/specs/36 §3): two are disputes, two are close requests. */
type DisputeKind = "not_a_bug" | "severity" | "fixed" | "accepted_risk";
const DISPUTE_KINDS: { value: DisputeKind; label: string }[] = [
  { value: "not_a_bug", label: "Finding sai, không phải lỗi" },
  { value: "severity", label: "Lỗi có thật nhưng mức quá nặng" },
  { value: "fixed", label: "Đã sửa ở commit sau" },
  { value: "accepted_risk", label: "Rủi ro đã được chấp nhận (ADR, quyết định của team)" },
];
const LOWER_THAN: Record<string, ("high" | "medium" | "low")[]> = {
  critical: ["high", "medium", "low"],
  high: ["medium", "low"],
  medium: ["low"],
};

function DisputeForm({ finding, again, onDone }: { finding: Finding; again: boolean; onDone: () => Promise<unknown> }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [kind, setKind] = useState<DisputeKind>("not_a_bug");
  const lower = LOWER_THAN[finding.severity] ?? [];
  const [proposed, setProposed] = useState<string>(lower[0] ?? "");
  // "Already fixed" and "accepted risk" are close requests: sent with "Yêu cầu đóng" below.
  const closes = kind === "fixed" || kind === "accepted_risk";
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const fieldId = `reason-${finding.id}`;
  const close = () => {
    setOpen(false);
    // The form unmounts; keep the keyboard user on the control that opened it.
    requestAnimationFrame(() => opener.current?.focus());
  };
  if (!open)
    return (
      <button className="sm" onClick={() => setOpen(true)} style={{ marginTop: 10 }} ref={opener}>
        {again ? "Gửi khiếu nại mới" : "Khiếu nại"}
      </button>
    );
  return (
    <form
      style={{ display: "grid", gap: 8, maxWidth: 560, marginTop: 10 }}
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await api.post(`/findings/${finding.id}/dispute`, {
            reason,
            kind,
            proposed_severity: kind === "severity" ? proposed : null,
          });
          await onDone();
          setOpen(false);
        } catch (err) {
          setError(err instanceof ApiError ? err.message : String(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      <label htmlFor={`${fieldId}-kind`} style={{ fontWeight: 600 }}>
        Bạn muốn nói gì về finding này?
      </label>
      <select id={`${fieldId}-kind`} value={kind} onChange={(e) => setKind(e.target.value as DisputeKind)}>
        {DISPUTE_KINDS.filter((k) => k.value !== "severity" || lower.length > 0).map((k) => (
          <option key={k.value} value={k.value}>
            {k.label}
          </option>
        ))}
      </select>
      {kind === "severity" && (
        <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <span className="small muted">Mức đề xuất</span>
          <select value={proposed} onChange={(e) => setProposed(e.target.value)}>
            {lower.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      )}
      {closes && (
        <p className="small muted" style={{ margin: 0 }} role="note">
          {kind === "fixed"
            ? "Lỗi có thật lúc review và đã sửa sau đó không phải khiếu nại: bấm Huỷ rồi dùng “Yêu cầu đóng” ở finding này, kèm commit đã sửa. Finding được đóng, giữ mức và điểm."
            : "Chấp nhận rủi ro không phải khiếu nại: bấm Huỷ rồi dùng “Yêu cầu đóng” ở finding này, viết phản biện (ADR, file cấu hình làm bằng chứng). Được duyệt thì finding hạ xuống medium/low."}
        </p>
      )}
      <label htmlFor={fieldId} style={{ fontWeight: 600 }}>
        Lý do khiếu nại
      </label>
      <textarea
        id={fieldId}
        rows={3}
        value={reason}
        placeholder={kind === "severity" ? "Vì sao mức này quá nặng? (chỉ ảnh hưởng dev, cần quyền trong cluster…)" : "Vì sao đây không phải lỗi?"}
        disabled={closes}
        aria-describedby={`${fieldId}-help${error ? ` ${fieldId}-err` : ""}`}
        onChange={(e) => setReason(e.target.value)}
        autoFocus
      />
      <span id={`${fieldId}-help`} className="muted small">
        Ít nhất 5 ký tự. Lead của bạn sẽ duyệt.
      </span>
      <div style={{ display: "flex", gap: 8 }}>
        <button className="primary sm" type="submit" disabled={closes || reason.trim().length < 5 || busy}>
          {busy ? "Đang gửi…" : "Gửi khiếu nại"}
        </button>
        <button className="sm" type="button" onClick={close} disabled={busy}>
          Huỷ
        </button>
      </div>
      {error && (
        <span id={`${fieldId}-err`} className="error small" role="alert">
          {error}
        </span>
      )}
    </form>
  );
}

/** A rerun the page started: polled until the worker picks it up (force) or it settles. */
interface RerunState {
  force: boolean;
  pending: boolean;
  message: string;
  tone: "info" | "success" | "warning" | "error";
  startedAt: number;
}

const RERUN_POLL_MS = 5000;
const RERUN_POLL_MAX_MS = 15 * 60 * 1000;

/** Lead/admin: a deliberate new round for this commit or open MR (the old round is kept). */
function RerunBar({
  review,
  state,
  onRun,
}: {
  review: ReviewDetail;
  state: RerunState | null;
  onRun: (force: boolean, ignoreLocLimit?: boolean) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const finished = review.status === "done";
  // Queued or running past 10 minutes (can_rerun says so): perhaps stuck.
  const stuck = review.status === "queued" || review.status === "running";
  const blocked = busy || !!state?.pending || !review.can_rerun;
  // Skipped as "MR quá lớn: N LOC": a lead may run it anyway, past MAX_REVIEW_LOC, this once.
  const tooLarge = review.status === "skipped" && /^MR quá lớn/.test(review.error ?? "");
  const run = async (force: boolean, ignoreLocLimit?: boolean) => {
    setBusy(true);
    try {
      await onRun(force, ignoreLocLimit);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {/* What the button did, shown where it is seen; the hint below stays as it was. */}
      {state && <Alert tone={state.tone}>{state.message}</Alert>}
      <div className="toolbar rerun-bar" style={{ marginBottom: 12 }}>
      <span className="muted small">
        {stuck
            ? `${review.status === "queued" ? "Đang chờ" : "Đang chạy"}${
                review.waiting_since ? ` đã ${Math.floor((Date.now() - new Date(review.waiting_since).getTime()) / 60_000)} phút` : " quá 10 phút"
              } mà chưa xong. Nếu bị treo (worker dừng giữa chừng), review lại; nếu review vẫn đang chạy, hệ thống sẽ báo và không chạy trùng.`
            : finished
            ? review.target_type === "mr"
              ? "MR còn mở ở đúng head này: có thể review lại thành lần mới; lần hiện tại được giữ làm lịch sử."
              : "Có thể review lại commit này thành lần mới; lần hiện tại được giữ làm lịch sử."
            : tooLarge
              ? `${review.error}, vượt giới hạn LOC nên bị bỏ qua. Có thể chạy lại bỏ qua giới hạn này cho riêng lần review này.`
              : "Lần review này lỗi hoặc bị bỏ qua: chạy lại được."}
      </span>
      <span className="spacer" />
      {review.can_rerun && (review.can_oversize ?? true) && tooLarge && (
        <button
          type="button"
          className="primary ink"
          disabled={blocked}
          title="Chỉ áp dụng cho lần chạy này; giới hạn LOC chung không đổi"
          onClick={async () => {
            const ok = window.confirm(
              `${review.error}. Chạy lại bỏ qua giới hạn LOC sẽ review toàn bộ thay đổi này: tốn nhiều token LLM hơn và chạy lâu hơn bình thường. Tiếp tục?`,
            );
            if (ok) await run(false, true);
          }}
        >
          {busy ? "Đang gửi…" : state?.pending ? "Đang chờ worker…" : "Chạy lại, bỏ qua giới hạn LOC"}
        </button>
      )}
      {review.can_rerun && (
        <button
          type="button"
          className={finished || tooLarge ? undefined : "primary ink"}
          disabled={blocked}
          onClick={async () => {
            if (finished && !window.confirm("Review lại sẽ tốn ngân sách LLM và tạo lần review mới. Tiếp tục?")) return;
            await run(finished);
          }}
        >
          {busy ? "Đang gửi…" : state?.pending ? "Đang chờ worker…" : finished || stuck ? "↻ Review lại" : "Chạy lại"}
        </button>
      )}
      </div>
    </>
  );
}

/** Whose change it is, small beside the commit id (user 2026-11-13): the person, else the git /
 * GitLab identity of the commit or MR; the email in the tooltip. */
function ReviewAuthor({ review }: { review: ReviewDetail }) {
  const person = review.author;
  const account = review.author_account;
  const name = person ? person.full_name || person.primary_email : account ? authorLabel(account) : null;
  if (!name) return null;
  const email = person ? person.primary_email : account?.email;
  return (
    <span className="review-author" title={email && email !== name ? `${name} · ${email}` : name}>
      {person ? (
        <Avatar name={person.full_name} email={person.primary_email} size="sm" src={person.avatar_url} />
      ) : (
        <Icon name="user" size={13} />
      )}
      <span>{name}</span>
      {!person && <span className="muted">(chưa gắn người)</span>}
    </span>
  );
}

function VerificationCard({ review }: { review: ReviewDetail }) {
  const v = review.deep?.verification ?? {};
  if (v.skipped || v.error) {
    return (
      <Alert tone="info">
        Chưa kiểm chứng độc lập: {v.skipped ?? v.error}. Finding critical/high chưa kiểm chứng chỉ được chấm điểm khi
        độ tin cậy ≥ 0,7 và verdict là &quot;cần người xem&quot;.
      </Alert>
    );
  }
  return (
    <Card
      title="Kiểm chứng độc lập"
      subtitle="Mỗi finding critical/high/medium được một lượt gọi mới, không thấy lý luận của lượt review, cố chứng minh nó sai trong mã nguồn (docs/specs/19 §4.3)"
    >
      <div className="chips">
        <Pill tone="good" icon="checkCircle">{v.confirmed ?? 0} xác nhận</Pill>
        <Pill tone={v.downgraded ? "info" : undefined}>{v.downgraded ?? 0} hạ mức</Pill>
        <Pill tone={v.rejected ? "good" : undefined}>{v.rejected ?? 0} bác bỏ</Pill>
        <Pill tone={v.unverified ? "warn" : undefined}>{v.unverified ?? 0} chưa kiểm chứng được</Pill>
        {!!v.ignored_evidence && <Pill tone="warn" icon="alert">{v.ignored_evidence} bằng chứng không hợp lệ</Pill>}
        <Pill>{v.calls ?? 0} lượt gọi{v.failed_calls ? ` (${v.failed_calls} lỗi)` : ""}</Pill>
      </div>
    </Card>
  );
}

function DeepCard({ review }: { review: ReviewDetail }) {
  const d = review.deep ?? {};
  if (review.mode !== "deep") {
    const why =
      d.skipped ??
      (d.error === "checkout"
        ? "không tải được bản sao repo (quá lớn hoặc GitLab lỗi)"
        : d.error === "LLMError"
          ? "lượt gọi LLM lỗi hoặc quá giờ"
          : d.error === "ValueError"
            ? "LLM trả kết quả không đúng định dạng"
            : d.error
              ? "lỗi khi chạy lượt sâu"
              : "lượt sâu không chạy");
    return (
      <Alert tone="info">
        <span title={d.detail ?? undefined}>Chưa đối chứng trong mã nguồn: {why}.</span> Kết quả trên là của lượt review
        nhanh (chỉ diff).
      </Alert>
    );
  }
  const dropped = d.dropped ?? [];
  const downgraded = d.downgraded ?? [];
  const fit = d.project_fit ?? [];
  return (
    <Card
      title="Đối chứng trong mã nguồn"
      subtitle={`Reviewer đã mở repo${
        [d.files_seen != null && `${d.files_seen} file`, d.turns != null && `${d.turns} lượt đọc`].filter(Boolean).length
          ? ` (${[d.files_seen != null && `${d.files_seen} file`, d.turns != null && `${d.turns} lượt đọc`].filter(Boolean).join(", ")})`
          : ""
      } để kiểm tra từng finding và tìm lỗi xuyên file`}
    >
      <div className="chips" style={{ marginBottom: 12 }}>
        <Pill tone="good" icon="checkCircle">{d.kept ?? 0} giữ nguyên</Pill>
        <Pill tone={downgraded.length ? "warn" : undefined}>{downgraded.length} hạ mức</Pill>
        <Pill tone={dropped.length ? "info" : undefined}>{dropped.length} loại bỏ</Pill>
        <Pill tone={d.added ? "primary" : undefined}>{d.added ?? 0} phát hiện thêm</Pill>
        {!!d.ignored_verifications && (
          <Pill tone="warn" icon="alert">{d.ignored_verifications} đề nghị bỏ không có bằng chứng, đã giữ nguyên</Pill>
        )}
      </div>
      {fit.length > 0 && (
        <>
          <h4 style={{ margin: "6px 0" }}>Độ phù hợp với dự án</h4>
          <ul style={{ margin: "0 0 12px", paddingLeft: 20, color: "var(--text-2)" }}>
            {fit.map((c, i) => (
              <li key={`fit-${i}`}>{c}</li>
            ))}
          </ul>
        </>
      )}
      {(dropped.length > 0 || downgraded.length > 0) && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Quyết định</th>
                <th>Finding của lượt nhanh</th>
                <th>Lý do</th>
                <th>Bằng chứng</th>
              </tr>
            </thead>
            <tbody>
              {downgraded.map((n, i) => (
                <tr key={`d-${i}`}>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <SeverityBadge severity={n.severity} /> → {n.new_severity && <SeverityBadge severity={n.new_severity} />}
                  </td>
                  <td>
                    {n.title} <code>{n.file_path}:{n.line_start}</code>
                  </td>
                  <td>{n.reason}</td>
                  <td>
                    <code>{n.evidence}</code>
                  </td>
                </tr>
              ))}
              {dropped.map((n, i) => (
                <tr key={`x-${i}`} className="muted">
                  <td style={{ whiteSpace: "nowrap" }}>
                    <Pill>loại</Pill> <SeverityBadge severity={n.severity} />
                  </td>
                  <td>
                    {n.title} <code>{n.file_path}:{n.line_start}</code>
                  </td>
                  <td>{n.reason}</td>
                  <td>
                    <code>{n.evidence}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {d.instruction_sources && d.instruction_sources.length > 0 && !review.basis?.instructions && (
        <p className="muted small" style={{ marginBottom: 0 }}>
          Đã đọc hướng dẫn của repo: {d.instruction_sources.join(", ")}
        </p>
      )}
    </Card>
  );
}

export default function ReviewPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [rerun, setRerun] = useState<RerunState | null>(null);
  const { data: review, error, mutate } = useApi<ReviewDetail>(`/reviews/${id}`, {
    refreshInterval: rerun?.pending ? RERUN_POLL_MS : 0,
  });
  const { data: me } = useApi<Me>("/auth/me");
  // How findings were closed as fixed; polled while a request to close one is being checked.
  const closures = useApi<FindingClosure[]>(`/reviews/${id}/closures`, {
    refreshInterval: (latest) => (latest?.some((c) => c.status === "checking") ? 5000 : 0),
  });
  // How the findings' disputes were decided: a decision's notification leads here.
  const disputes = useApi<Dispute[]>(review?.findings.length ? `/disputes?pending=false&review_id=${id}` : null, {
    refreshInterval: (latest) => (aiAtWork(latest) ? 4000 : 0),
  });
  /** After any action on a finding: its status, its close request and its dispute move together. */
  const refresh = () => Promise.all([mutate(), closures.mutate(), disputes.mutate()]);
  // The knowledge line links to the repo's knowledge page; the detail only names the repo, so look its id up.
  const repos = useApi<Repo[]>(review?.basis?.knowledge ? "/repos" : null);
  const repoId = repos.data?.find((r) => r.path_with_namespace === review?.project)?.id ?? null;
  // A link to one finding (#finding-<id>, e.g. from MCP or a notification): the list renders after
  // the fetch, so the browser's own jump to the anchor finds nothing; scroll to it once it exists.
  const jumped = useRef(false);
  useEffect(() => {
    if (jumped.current || !review) return;
    const hash = window.location.hash;
    if (!/^#finding-\d+$/.test(hash)) return;
    const el = document.getElementById(hash.slice(1));
    if (!el) return;
    jumped.current = true;
    el.scrollIntoView({ block: "start" });
    el.focus({ preventScroll: true });
    el.classList.add("finding-target");
  }, [review]);
  // Stop polling once the worker took the rerun: a forced one supersedes this round, a plain
  // one leaves queued/running; give up after RERUN_POLL_MAX_MS either way.
  useEffect(() => {
    if (!rerun?.pending || !review) return;
    const taken = rerun.force ? review.superseded_by !== null : !["queued", "running"].includes(review.status);
    const tooLong = Date.now() - rerun.startedAt > RERUN_POLL_MAX_MS;
    if (taken || tooLong) {
      setRerun({
        ...rerun,
        pending: false,
        tone: taken ? "success" : "warning",
        message: taken
          ? rerun.force
            ? "Lần review mới đã bắt đầu; xem trong bảng Lịch sử review."
            : "Lần chạy lại đã xong."
          : "Worker chưa nhận việc sau 15 phút; tải lại trang để xem trạng thái.",
      });
    }
  }, [rerun, review]);
  if (!review) return <Loading error={error} rows={4} />;

  async function startRerun(force: boolean, ignoreLocLimit = false): Promise<void> {
    try {
      await api.post(`/reviews/${id}/rerun`, { force, ignore_loc_limit: ignoreLocLimit });
      setRerun({
        force,
        pending: true,
        startedAt: Date.now(),
        tone: "info",
        message: "Đã đưa vào hàng đợi; tiến trình hiện ở góc phải màn hình, trang này tự cập nhật khi worker nhận việc.",
      });
      // The corner pill polls slowly while idle: it looks now and follows the run closely.
      announceReviewQueued();
      await mutate();
    } catch (e) {
      setRerun({
        force,
        pending: false,
        startedAt: Date.now(),
        tone: "error",
        message: `Không chạy lại được: ${e instanceof ApiError ? e.message : String(e)}`,
      });
    }
  }
  const isAuthor = me?.id === review.author_user_id;
  // docs/specs/21 §13: a right over this review's dự án (system-wide, or through its own sets).
  const reviewBp = review.business_project_id;
  const holds = (key: string) => (reviewBp != null ? canIn(me, key, reviewBp) : can(me, key));
  // finding.close_manual: never on one's own findings (an admin excepted).
  const closesByHand = holds("finding.close_manual") && (!!me?.is_admin || !isAuthor);
  const st = REVIEW_STATUS[review.status] ?? { label: review.status };
  const newer = review.history.find((h) => h.id === review.superseded_by);
  const bySeverity = { critical: 0, high: 0, medium: 0, low: 0, info: 0 };
  let notCounted = 0;
  for (const f of review.findings) {
    if (f.status === "false_positive" || f.verified === "rejected") notCounted += 1;
    else bySeverity[f.severity] += 1;
  }

  return (
    <>
      <PageHeader
        eyebrow={`${review.project ?? "Review"} · ${review.target_type === "mr" ? "Merge request" : "Commit"}`}
        title={
          <>
            Review <code>{review.reviewed_sha.slice(0, 8)}</code>
            <ReviewAuthor review={review} />
          </>
        }
        subtitle={
          <span className="status-line">
            <Pill tone={st.tone}>{st.label}</Pill>
            <span>{date(review.finished_at)}</span>
            <span>· rubric {review.rubric_version}</span>
            <span>· {review.model ?? "—"}</span>
            {review.llm_account && <span title="Tài khoản Claude đã trả lời review này">· {review.llm_account}</span>}
            <span>· {TRIGGER_LABEL[review.trigger] ?? review.trigger}</span>
            {review.mode === "deep" && (
              <Pill tone="primary" icon="search">
                Review sâu
              </Pill>
            )}
            {review.mode === "agent" && (
              <Pill tone="primary" icon="search">
                Review sâu (trong repo)
              </Pill>
            )}
            {review.deep?.fallback && (
              <span title={review.deep.fallback.error}>
                <Pill tone="warn" icon="alert">
                  Lượt agent lỗi, dùng lượt không tool
                </Pill>
              </span>
            )}
            {review.round > 1 && <Pill tone="info">lần {review.round}</Pill>}
            {review.web_url && <ExternalLink href={review.web_url}>Mở trên GitLab</ExternalLink>}
          </span>
        }
      />

      {review.status === "superseded" && (
        <Alert tone="info">
          Lần review này đã được thay bằng lần mới hơn
          {newer ? (
            <>
              {" "}
              (<Link href={`/reviews/${newer.id}`}>lần {newer.round}</Link>)
            </>
          ) : (
            " (head mới của MR)"
          )}
          ; findings ở đây là lịch sử, không tính vào điểm nữa.
        </Alert>
      )}

      {/* can_rerun already says whether this person manages the review's dự án. */}
      {(review.can_rerun || rerun) && <RerunBar review={review} state={rerun} onRun={startRerun} />}

      {review.jira && <MrJiraCard jira={review.jira} />}

      {/* docs/specs/31 §7: the tasks linked to this commit / MR (nothing when none or not allowed). */}
      {can(me, "tasks.view") && <TaskStrip review={review} />}

      <div className="grid kpis">
        {review.status === "done" && (
          <div className="card kpi">
            <div className="label">Kết luận merge</div>
            <div className="value">
              <span className={`verdict lg ${review.verdict ?? ""}`}>{review.verdict ? VERDICT_LABEL[review.verdict] : "—"}</span>
            </div>
            <div className="delta">
              <span className="muted">
                Risk {review.risk_score ?? 0} · critical ×10, high ×3, medium ×1
              </span>
            </div>
          </div>
        )}
        <div className="card kpi">
          <div className="label">Điểm</div>
          <div className="value">
            {num(review.score, 0)}
            <span className="unit">/ 100</span>
          </div>
          {review.pending_decisions && (
            <div className="delta">
              <Pill
                tone="warn"
                title="Điểm đang tính đủ các finding này; sẽ được tính lại khi khiếu nại / yêu cầu đóng có quyết định."
              >
                Tạm tính
              </Pill>{" "}
              <span className="muted small">
                {[
                  review.pending_decisions.disputed ? `${review.pending_decisions.disputed} finding đang khiếu nại` : null,
                  review.pending_decisions.closing ? `${review.pending_decisions.closing} chờ đóng` : null,
                ]
                  .filter(Boolean)
                  .join(", ")}
              </span>
            </div>
          )}
          <div className="delta">
            <span className="muted">{bySeverity.critical ? "Có critical: tối đa 50" : "Công thức cố định theo finding"}</span>
          </div>
        </div>
        <div className="card kpi">
          <div className="label">LOC đã review</div>
          <div className="value">{review.loc_reviewed ?? "—"}</div>
          <div className="delta">
            <span className="muted">Dòng thay đổi được chấm</span>
          </div>
        </div>
        <div className="card kpi">
          <div className="label">Finding</div>
          <div className="value">{review.findings.length}</div>
          <div className="delta" style={{ gap: 6, flexWrap: "wrap" }}>
            {bySeverity.critical > 0 && <span className="sev critical">{bySeverity.critical}</span>}
            {bySeverity.high > 0 && <span className="sev high">{bySeverity.high}</span>}
            {bySeverity.medium > 0 && <span className="sev medium">{bySeverity.medium}</span>}
            {bySeverity.low > 0 && <span className="sev low">{bySeverity.low}</span>}
            {notCounted > 0 && (
              <span className="muted" title="Không phải lỗi (đã duyệt) hoặc bị kiểm chứng bác bỏ: không tính vào điểm và kết luận">
                {notCounted} không tính
              </span>
            )}
            {review.findings.length === 0 && <span className="muted">Không có vấn đề</span>}
          </div>
        </div>
      </div>

      {review.error && <Alert tone="error">Lý do: {review.error}</Alert>}

      <ReviewCriteriaCard scores={review.criteria_scores} findings={review.findings} />

      <StaticFindingsCard findings={review.static_findings} basis={(review.basis as { static?: StaticBasis } | null)?.static} />
      {review.target_type === "mr" && review.mr_id ? <MrImpactCard mrId={review.mr_id} /> : null}

      {review.intent && (review.intent.summary || review.intent.concerns.length > 0) && (
        <Card
          title="Thay đổi làm gì và có đúng hướng không"
          subtitle="Nhận xét thiết kế của reviewer, không tính vào điểm hay kết luận merge"
        >
          {review.intent.summary && <p style={{ marginTop: 0, color: "var(--text-2)" }}>{review.intent.summary}</p>}
          <div className="chips" style={{ marginBottom: review.intent.concerns.length ? 10 : 0 }}>
            {review.intent.matches_intent !== null && (
              <Pill tone={review.intent.matches_intent ? "good" : "warn"} icon={review.intent.matches_intent ? "checkCircle" : "alert"}>
                {review.intent.matches_intent ? "Đúng với mô tả" : "Lệch so với mô tả"}
              </Pill>
            )}
            {review.intent.altitude && (
              <Pill tone={review.intent.altitude === "right" ? "good" : "warn"}>
                {review.intent.altitude === "right" ? "Độ phức tạp vừa" : review.intent.altitude === "over" ? "Over-engineering" : "Under-engineering"}
              </Pill>
            )}
          </div>
          {review.intent.concerns.length > 0 && (
            <ul style={{ margin: 0, paddingLeft: 20, color: "var(--text-2)" }}>
              {review.intent.concerns.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
        </Card>
      )}

      {review.status === "done" && review.deep?.verification && <VerificationCard review={review} />}
      {review.status === "done" && review.mode === "deep" && <DeepCard review={review} />}

      {(review.status === "done" || review.status === "superseded") && (
        <BasisCard
          basis={review.basis}
          findings={review.findings}
          mode={review.mode}
          deepError={
            review.deep?.fallback
              ? `lượt agent lỗi: ${review.deep.fallback.error ?? "không rõ"}`
              : review.deep?.error === "checkout"
                ? "không tải được bản sao repo (quá lớn hoặc GitLab lỗi)"
                : review.deep?.error
                  ? `lỗi ${review.deep.error}`
                  : undefined
          }
          deepSkipped={review.deep?.skipped}
          deep={review.deep}
          history={review.history}
          reviewId={review.id}
          projectId={repoId}
        />
      )}

      {review.summary && (
        <Card title="Tóm tắt">
          <p style={{ whiteSpace: "pre-wrap", color: "var(--text-2)" }}>{review.summary}</p>
        </Card>
      )}

      {review.history.length > 1 && (
        <Card title="Lịch sử review" subtitle="Mọi lần review của MR / commit này; điểm và finding của từng lần được giữ nguyên" flush>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Lần</th>
                  <th>Commit</th>
                  <th>Kết luận</th>
                  <th className="num">Điểm</th>
                  <th>Nguồn</th>
                  <th>Căn cứ</th>
                  <th>Ngày</th>
                </tr>
              </thead>
              <tbody>
                {review.history.map((h, i) => (
                  <tr key={h.id} className={h.id === review.id ? undefined : "muted"}>
                    <td>
                      {h.id === review.id ? <strong>#{h.id} · lần {h.round}</strong> : <Link href={`/reviews/${h.id}`}>#{h.id} · lần {h.round}</Link>}
                      {h.mode === "deep" || h.mode === "agent" ? " · sâu" : ""}
                    </td>
                    <td>
                      <code>{h.reviewed_sha.slice(0, 8)}</code>
                    </td>
                    <td>
                      {h.status === "done" && h.verdict ? (
                        <span className={`verdict ${h.verdict}`}>{VERDICT_LABEL[h.verdict]}</span>
                      ) : (
                        <Pill tone={h.status === "failed" ? "bad" : h.status === "superseded" ? undefined : "warn"}>
                          {REVIEW_STATUS[h.status]?.label ?? h.status}
                        </Pill>
                      )}
                    </td>
                    <td className="num">{h.score !== null ? num(h.score, 0) : "—"}</td>
                    <td className="muted">{TRIGGER_LABEL[h.trigger] ?? h.trigger}</td>
                    <td className="muted small">
                      {basisSummary(h.basis)}
                      {(() => {
                        const before = previousRun(review.history, i);
                        const changed = before ? changedRules(h.basis, before.basis) : [];
                        return changed.length > 0 ? (
                          <>
                            {" · "}
                            <span title={`So với #${before?.id}: ${changed.join(", ")}`}>quy tắc đã đổi</span>
                          </>
                        ) : null;
                      })()}
                    </td>
                    <td className="muted">{date(h.finished_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <Card title="Findings" subtitle={review.findings.length ? "Mỗi finding kèm vị trí, độ tin cậy và trích đoạn code" : undefined}>
        {review.findings.length === 0 && (
          <EmptyState icon="checkCircle" tone="good" title="Không phát hiện vấn đề nào" />
        )}
        {disputes.error && !disputes.data && (
          <Alert tone="error">
            Chưa tải được kết quả khiếu nại: {disputes.error.message}{" "}
            <button type="button" className="sm" onClick={() => void disputes.mutate()}>
              Thử lại
            </button>
          </Alert>
        )}
        {review.findings.map((f) => {
          const dispute = standingDispute(disputes.data, f.id);
          const ownDispute = !!dispute && dispute.raised_by === me?.id;
          const status = f.status ?? "open";
          // Newest first: the latest closing (or request) of this finding.
          const closure = closures.data?.find((c) => c.finding_id === f.id);
          return (
            <article
              key={f.id}
              id={`finding-${f.id}`}
              tabIndex={-1}
              className={`finding ${f.severity}${status === "false_positive" ? " not-counted" : ""}`}
            >
              <div className="finding-head">
                <span title={status === "false_positive" ? "Mức ban đầu; finding không còn tính vào điểm" : undefined}>
                  <SeverityBadge severity={f.severity} />
                </span>
                <strong>{f.title}</strong>
                {status !== "open" && <Pill tone={FINDING_TONE[status]}>{STATUS_LABEL[status] ?? status}</Pill>}
                {f.verified && VERIFIED_LABEL[f.verified] && (
                  <span title={f.verification?.reason ?? undefined}>
                    {status === "false_positive" && f.verified === "confirmed" ? (
                      <Pill title="AI kiểm chứng từng xác nhận; sau đó lead duyệt finding là không phải lỗi">AI từng xác nhận</Pill>
                    ) : (
                      <Pill tone={VERIFIED_LABEL[f.verified].tone}>{VERIFIED_LABEL[f.verified].label}</Pill>
                    )}
                  </span>
                )}
                <IdChip id={f.id} />
              </div>
              <div className="finding-meta">
                <span>{CATEGORY_LABEL[f.category] ?? f.category}</span>
                {f.rule_id && (
                  <span className="rule-tag" title="Quy tắc của dự án/repo mà finding này vi phạm">
                    {f.rule_id}
                  </span>
                )}
                <code>
                  {f.file_path}:{f.line_start}
                </code>
                <span>độ tin cậy {num(f.confidence, 2)}</span>
              </div>
              <div className="finding-body">
                <p>{f.message}</p>
                {f.suggestion && (
                  <p>
                    <strong>Gợi ý:</strong> {f.suggestion}
                  </p>
                )}
                {f.code_excerpt && <pre className="excerpt">{f.code_excerpt}</pre>}
              </div>
              <ClosureNote closure={closure} findingStatus={status} onDone={refresh} />
              <CloseActions
                finding={f}
                closure={closure}
                isAuthor={isAuthor}
                canCloseManual={closesByHand}
                canSettle={holds("finding.close_manual") || holds("finding.close_decide")}
                onDone={refresh}
              />
              {dispute && (
                <FindingDisputeNote d={dispute} own={ownDispute} onChanged={refresh} />
              )}
              {isAuthor && status === "open" && !["pending", "checking", "proposed"].includes(closure?.status ?? "") && !(ownDispute && noRoundsLeft(dispute)) && (
                <DisputeForm finding={f} again={ownDispute} onDone={refresh} />
              )}
            </article>
          );
        })}
      </Card>
    </>
  );
}

/** The Jira task(s) this MR implements (docs/specs/27 §17): key, title, state, type, points. */
function MrJiraCard({ jira }: { jira: MrJira }) {
  const commit = jira.target === "commit";
  const others = jira.other_keys ?? [];
  const named = jira.issues.length + others.length + jira.missing_keys.length;
  if (named === 0 && !jira.expected) return null;
  return (
    <div className="card mr-jira">
      <span className="mr-jira-label">Jira</span>
      {named === 0 &&
        (commit ? (
          <span className="muted small">
            Commit chưa ghi mã Jira. Theo chuẩn: <code>fix(phạm-vi): mô tả [ABC-123]</code> và dòng <code>Fixes: ABC-123</code> khi
            commit sửa issue đó (<Link href="/guide/jira#commit">Hướng dẫn</Link>).
          </span>
        ) : (
          <span className="muted small">
            MR chưa gắn issue nào. Ghi key (ABC-123) vào tiêu đề MR hoặc tên nhánh <code>feature/ABC-123-mo-ta</code>.
          </span>
        ))}
      <ul className="mr-jira-list">
        {jira.issues.map((i) => (
          <li key={i.key}>
            {i.url ? <ExternalLink href={i.url}>{i.key}</ExternalLink> : <code>{i.key}</code>}
            <span className="mr-jira-title">{i.title ?? "—"}</span>
            {i.state && <Pill tone={i.state === "closed" ? "good" : "info"}>{i.state === "closed" ? "Đã xong" : "Đang mở"}</Pill>}
            {(i.type || i.story_points !== null) && (
              <span className="muted small">
                {[i.type, i.story_points !== null ? `${i.story_points} SP` : null].filter(Boolean).join(" · ")}
              </span>
            )}
            {commit ? (
              i.link === "closes" ? (
                <Pill tone="good" title="Message có dòng Fixes: hoặc tiêu đề fix(...) ghi mã này">
                  Commit sửa
                </Pill>
              ) : (
                <span className="muted small" title="Message có nhắc mã này nhưng không nói là sửa (Fixes:)">
                  có nhắc tới
                </span>
              )
            ) : (
              i.link === "mention" && (
                <span className="muted small" title="Key chỉ có trong mô tả MR, không ở tiêu đề hay tên nhánh">
                  chỉ nhắc trong mô tả
                </span>
              )
            )}
            <Link className="small" href={`/jira?issue=${encodeURIComponent(i.key)}`} title="Các MR và review khác của task này">
              Xem task
            </Link>
          </li>
        ))}
        {others.map((k) => (
          <li key={k}>
            <code>{k}</code>
            <span className="muted small">issue của dự án khác, không hiện chi tiết</span>
          </li>
        ))}
        {jira.missing_keys.map((k) => (
          <li key={k}>
            <code>{k}</code>
            <span className="muted small">chưa đồng bộ về CodePulse (issue mới, hoặc tài khoản Jira không xem được)</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
