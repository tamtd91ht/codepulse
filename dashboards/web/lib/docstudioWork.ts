/** DocStudio's background work (docs/specs/35 §11): what each piece is really doing, in words. */

export interface StudioWork {
  kind: "import" | "doc" | "source";
  id: number;
  state: "waiting" | "working" | "lost" | "unknown";
  ahead: number | null;
  beat_at: string | null;
  served: boolean | null;
  step: "queued" | "reading" | "ai" | "command";
  done: number;
  total: number;
  names: string[];
  items: number;
  since: string;
  requested_at: string;
}

export interface StudioWorkList {
  /** The server's clock: durations are counted from it, not from the browser's. */
  now: string;
  work: StudioWork[];
}

/** Statuses of an import or a document whose job has not ended. */
export const unfinished = (status: string) => ["queued", "fetching", "writing", "running"].includes(status);

const LONG_S = 180;

export function lasted(from: string, now: string): string {
  const s = Math.max(0, Math.round((Date.parse(now) - Date.parse(from)) / 1000));
  if (s < 60) return `${s} giây`;
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 && m < 10 ? `${m} phút ${s % 60} giây` : `${m} phút`;
  return m % 60 ? `${Math.floor(m / 60)} giờ ${m % 60} phút` : `${Math.floor(m / 60)} giờ`;
}

const doing = (w: StudioWork): string => {
  if (w.step === "reading") return w.total > 1 ? `Đang đọc ${w.total} nguồn` : "Đang đọc nguồn";
  if (w.step === "command") return "Command đang viết script trên repo";
  if (w.kind === "doc") return "AI đang viết";
  if (w.kind === "source") return "AI đang xem nên gắn vào đâu";
  const part = w.total > 1 ? ` (xong ${Math.min(w.done, w.total)}/${w.total} phần)` : "";
  return `AI đang phân tích${part}${w.names.length ? `: ${w.names.join(", ")}` : ""}`;
};

export interface WorkText {
  tone: "going" | "waiting" | "stopped";
  text: string;
  detail: string;
}

export function workText(w: StudioWork, now: string): WorkText {
  if (w.state === "lost")
    return {
      tone: "stopped",
      text: "Đã dừng giữa chừng",
      detail:
        w.step === "command"
          ? "Lần chạy command sẽ được dọn tự động, có thể mất hơn một giờ; cần gấp thì báo quản trị."
          : "Hệ thống sẽ ghi nhận lỗi trong vài phút, sau đó chạy lại được.",
    };
  if (w.state === "waiting" || w.step === "queued") {
    const waited = `đã chờ ${lasted(w.requested_at, now)}`;
    if (w.served === false)
      return { tone: "stopped", text: "Chưa bắt đầu: máy chủ xử lý không hoạt động", detail: `Báo quản trị kiểm tra worker · ${waited}` };
    const place = w.ahead ? `còn ${w.ahead} việc phía trước · ` : w.ahead === 0 ? "đứng đầu hàng, chờ máy rảnh · " : "";
    return { tone: "waiting", text: "Đang chờ tới lượt", detail: place + waited };
  }
  const long = w.step === "ai" && w.kind !== "source" && Date.parse(now) - Date.parse(w.since) > LONG_S * 1000;
  return {
    tone: "going",
    text: doing(w),
    detail: [
      w.items ? `đã tách ${w.items} mục` : "",
      `${w.total > 1 && w.step === "ai" ? "phần đang chạy lâu nhất:" : "đã chạy"} ${lasted(w.since, now)}`,
      long ? "mỗi lượt AI tối đa khoảng 20 phút" : "",
      w.state === "working" ? "vẫn đang hoạt động" : "chưa kiểm tra được tình trạng",
    ]
      .filter(Boolean)
      .join(" · "),
  };
}
