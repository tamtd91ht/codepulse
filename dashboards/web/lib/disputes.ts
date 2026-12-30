/** What a dispute's page says of its confidence and latest review (docs/specs/37 §10). Pure. */

export type Level = "cao" | "vừa" | "thấp";

export const confidenceLevel = (value: number): Level => (value >= 0.8 ? "cao" : value >= 0.6 ? "vừa" : "thấp");

export const CONFIDENCE_NOTE =
  "Mức chắc chắn của AI về chính kết luận này, dựa trên phần mã nguồn nó đọc được. Đây không phải khả năng khiếu nại được chấp nhận.";

/** Why a pending dispute has no answer yet, for whoever raised it. */
export function pendingText(d: { ai_status?: string | null; ai_verdict?: string | null; ai_stale?: boolean }): string {
  if (d.ai_status === "queued" || d.ai_status === "running") return "AI đang phân tích; người duyệt quyết định sau đó.";
  if (d.ai_status === "done" && d.ai_stale) return "AI đã xem bản trước của phản biện; đang chờ người duyệt quyết định.";
  if (d.ai_status === "done")
    return d.ai_verdict === "dispute_holds"
      ? "AI thấy khiếu nại có lý; đang chờ người duyệt quyết định."
      : "Chưa được chấp nhận: xem nhận xét của AI ở trang Khiếu nại. Người duyệt chưa quyết định.";
  return "Chưa có nhận xét nào: khiếu nại đang chờ người duyệt xem.";
}

export const NO_AI_YET =
  "Chưa có đánh giá của AI nên chưa có độ tin cậy. AI chỉ phân tích khi người có quyền yêu cầu.";

/** One's own rejected dispute that more evidence puts back in the queue. */
export const needsEvidence = (d: { decision: string | null; can_add_evidence?: boolean }): boolean =>
  d.decision === "rejected" && !!d.can_add_evidence;

/** One's own rejected dispute of a finding still open that will not be looked at again. */
export const noRoundsLeft = (d: { decision: string | null; finding_status?: string | null; rounds_left?: number }): boolean =>
  d.decision === "rejected" && d.finding_status === "open" && !d.rounds_left;

/** The dispute that tells how a finding stands: its latest one not withdrawn (`list`: newest
 * first, as the API returns it). A withdrawn one decided nothing. */
export const standingDispute = <T extends { finding_id: number | null; decision: string | null }>(
  list: T[] | undefined,
  findingId: number,
): T | undefined => list?.find((d) => d.finding_id === findingId && d.decision !== "withdrawn");

/** How a dispute was decided, in the words of a log line ("chấp nhận bởi An"). */
export const DECIDED: Record<string, string> = { accepted: "chấp nhận", rejected: "từ chối", lowered: "hạ mức" };

/** Per dispute, when its argument was last edited as someone read it (null: never edited). */
export type Seen = Record<number, string | null>;
type Edited = { id: number; reason_edited_at?: string | null };

export const seenNow = (list: Edited[]): Seen => Object.fromEntries(list.map((d) => [d.id, d.reason_edited_at ?? null]));

/** Those edited since they were read. */
export const editedSince = <T extends Edited>(list: T[], seen: Seen): T[] =>
  list.filter((d) => (d.reason_edited_at ?? null) !== (seen[d.id] ?? null));

export const aiAtWork = (list: { ai_status?: string | null }[] | undefined): boolean =>
  !!list?.some((d) => d.ai_status === "queued" || d.ai_status === "running");
