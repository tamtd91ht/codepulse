"use client";

import { Icon } from "@/components/icons";
import { useApi } from "@/lib/api";
import { type StudioWork, type StudioWorkList, workText } from "@/lib/docstudioWork";

/** The dự án's work going on, asked for only while the screen shows something unfinished. */
export function useStudioWork(projectId: number, needed: boolean) {
  const list = useApi<StudioWorkList>(needed ? `/docstudio/${projectId}/work` : null, { refreshInterval: 4000 });
  return (kind: StudioWork["kind"], id: number | null) => {
    const work = needed ? list.data?.work.find((w) => w.kind === kind && w.id === id) : undefined;
    return work && list.data ? { work, now: list.data.now } : undefined;
  };
}

/** One piece of work: waiting, how far it is, or stopped. */
export function WorkLine({ found, compact = false }: { found?: { work: StudioWork; now: string }; compact?: boolean }) {
  if (!found) return null;
  const { work, now } = found;
  const said = workText(work, now);
  const parts = work.step === "ai" && work.total > 1 && said.tone !== "stopped";
  return (
    <div className={`studio-work ${said.tone}${compact ? " compact" : ""}`}>
      {said.tone === "going" ? (
        <span className="spinner" aria-hidden="true" />
      ) : (
        <Icon name={said.tone === "stopped" ? "alert" : "history"} size={14} />
      )}
      <div>
        <strong role="status">{said.text}</strong>
        <div className="small muted">{said.detail}</div>
        {parts && (
          <div
            className="ci-progress"
            role="progressbar"
            aria-label="Số phần đã phân tích"
            aria-valuemin={0}
            aria-valuemax={work.total}
            aria-valuenow={work.done}
          >
            <span style={{ width: `${(100 * work.done) / work.total}%` }} />
          </div>
        )}
      </div>
    </div>
  );
}
