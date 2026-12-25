"use client";

/** Taking items out of the knowledge, or going back to a version (docs/specs/38 §3): asked with
 * what goes and what rests on it. */

import { type Answer, type Question, ask, standing } from "@/components/Confirm";
import { api } from "@/lib/api";
import { type Impact, DOC_KIND, DOC_STATUS, impactText, isLarge } from "@/lib/docstudio";

export function ImpactNote({ impact, names = true }: { impact: Impact; names?: boolean }) {
  return (
    <>
      <p>
        <strong>{impactText(impact)}</strong>
      </p>
      {names && impact.names.length > 1 && (
        <details>
          <summary className="small">Xem danh sách</summary>
          <ul className="studio-picked">
            {impact.names.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </details>
      )}
      {impact.docs.length > 0 ? (
        <div className="small">
          {impact.docs.length} tài liệu{impact.cases ? ` và ${impact.cases} test case` : ""} dựa vào đây sẽ thành “Cần sinh lại”:
          <ul className="studio-picked">
            {impact.docs.map((d) => (
              <li key={d.id}>
                {DOC_KIND[d.kind]} #{d.id} · {d.title} <span className="muted">({DOC_STATUS[d.status]?.text ?? d.status})</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="small muted">Không có tài liệu nào dựa vào đây.</p>
      )}
    </>
  );
}

const effect = (projectId: number, of: { keys?: string[]; version?: number; sources?: number[]; imports?: number[]; draft?: boolean }) =>
  api.post<Impact>(`/docstudio/${projectId}/kb/impact`, of);

/** Of items as the person's change set has them. Asks with the effect worked out by the server;
 * throws when that cannot be read. */
export async function askItems(projectId: number, keys: string[], q: Pick<Question, "title"> & Partial<Question>): Promise<Answer | null> {
  const from = standing();
  const impact = await effect(projectId, { keys, draft: true });
  if (standing() !== from) return null;
  return ask({
    action: `Xoá ${impact.modules + impact.functions + impact.rules} mục`,
    strong: isLarge(impact),
    ...q,
    body: (
      <>
        <ImpactNote impact={impact} />
        {q.body}
      </>
    ),
  });
}

/** The version the person saw and agreed to leave, or null. */
export async function askRollback(projectId: number, version: number): Promise<{ seen: number | null } | null> {
  const from = standing();
  const impact = await effect(projectId, { version });
  if (standing() !== from) return null;
  const lost = impact.modules + impact.functions + impact.rules;
  const sure = await ask({
    title: `Quay kho về phiên bản ${version}?`,
    action: `Quay về phiên bản ${version}`,
    strong: true,
    body: (
      <>
        <p className="small">Một phiên bản mới được tạo, lịch sử giữ nguyên.</p>
        {impact.restored > 0 && <p className="small">{impact.restored} mục đã xoá được khôi phục.</p>}
        {lost > 0 && (
          <>
            <p className="small">Các mục mất hoặc trở lại nội dung cũ:</p>
            <ImpactNote impact={impact} />
          </>
        )}
      </>
    ),
  });
  return sure && { seen: impact.version };
}

/** The choice of taking out, too, what sources or imports put in the knowledge, with its effect
 * (docs/specs/35 §12.9). None when they put nothing there. */
export async function forgetChoice(
  projectId: number,
  of: { sources: number[] } | { imports: number[] },
  choice: { label: string; hint: string; on?: boolean },
): Promise<Question["choice"]> {
  const impact = await effect(projectId, of);
  if (!(impact.modules + impact.functions + impact.rules)) return undefined;
  return { ...choice, strong: isLarge(impact), body: <ImpactNote impact={impact} /> };
}
