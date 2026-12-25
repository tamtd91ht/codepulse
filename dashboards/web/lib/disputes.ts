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
      : "Chưa được chấp nhận: xem nhận xét của AI ở cột Lý do. Người duyệt chưa quyết định.";
  return "Chưa có nhận xét nào: khiếu nại đang chờ người duyệt xem.";
}
