"use client";

/** What waits for me, how healthy the documents are, what was done (docs/specs/38 §7). Every
 * number opens the very list it was counted from. */

import { type ReactNode, useState } from "react";

import { EmptyKnowledge } from "@/components/StudioEmpty";
import { Icon, type IconName } from "@/components/icons";
import { Alert, Card, EmptyState, Loading, Pill, Segmented } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { StudioProject } from "@/lib/docstudio";
import { type Goto, type Overview, type TraceShow, type Waiting, share } from "@/lib/docstudioTrace";
import { dateTime } from "@/lib/format";

const KINDS: { kind: Waiting["kind"]; text: string; icon: IconName }[] = [
  { kind: "doc", text: "Tài liệu chờ tôi duyệt", icon: "file" },
  { kind: "import", text: "Import chờ duyệt", icon: "folder" },
  { kind: "changeset", text: "Thay đổi kho chờ duyệt", icon: "link" },
  { kind: "returned", text: "Bị trả lại, cần sửa", icon: "alert" },
  { kind: "question", text: "Câu hỏi giao cho tôi", icon: "file" },
];
const SHOWN = 5;

function MyWork({ project, onGo }: { project: StudioProject; onGo: (to: Goto) => void }) {
  const work = useApi<Waiting[]>("/docstudio/my-work", { refreshInterval: 60_000 });
  const [scope, setScope] = useState<"one" | "all">("one");
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const here = (work.data ?? []).filter((w) => w.project_id === project.id);
  const elsewhere = (work.data?.length ?? 0) - here.length;
  const list = scope === "all" ? (work.data ?? []) : here;
  const go = (w: Waiting) =>
    onGo({ to: w.what, id: w.id, project: w.project_id });
  return (
    <Card
      title="Việc của tôi"
      subtitle={work.data ? `${here.length} việc ở dự án này${elsewhere ? `, ${elsewhere} việc ở dự án khác` : ""}` : undefined}
      collapsible={false}
      actions={
        elsewhere > 0 || scope === "all" ? (
          <Segmented
            label="Phạm vi"
            value={scope}
            onChange={setScope}
            options={[
              { value: "one", label: "Dự án này" },
              { value: "all", label: "Mọi dự án" },
            ]}
          />
        ) : undefined
      }
    >
      {work.error || !work.data ? (
        <Loading error={work.error} rows={3} />
      ) : list.length === 0 ? (
        <EmptyState icon="check" title="Không có việc nào chờ bạn">
          {elsewhere ? `Còn ${elsewhere} việc ở dự án khác: chọn Mọi dự án để xem.` : "Tài liệu, import và câu hỏi cần bạn xử lý sẽ hiện ở đây."}
        </EmptyState>
      ) : (
        <div className="studio-work-list">
          {KINDS.map(({ kind, text, icon }) => {
            const found = list.filter((w) => w.kind === kind);
            if (!found.length) return null;
            const all = open.has(kind);
            return (
              <section key={kind} aria-label={text}>
                <h3>
                  <Icon name={icon} size={16} /> {text} <span className="n">{found.length}</span>
                </h3>
                <ul>
                  {(all ? found : found.slice(0, SHOWN)).map((w, n) => (
                    <li key={`${w.kind}-${w.id}-${n}`}>
                      <button type="button" className="studio-work-row" onClick={() => go(w)}>
                        <span className="grow">
                          <strong>{w.title}</strong>
                          {w.note && <span className="small muted"> · {w.note}</span>}
                        </span>
                        <span className="small muted">
                          {scope === "all" && `${w.project} · `}
                          {w.who && `${w.who} · `}
                          {w.at ? dateTime(w.at) : ""}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
                {found.length > SHOWN && !all && (
                  <button type="button" className="ghost sm" onClick={() => setOpen(new Set([...open, kind]))}>
                    Xem cả {found.length}
                  </button>
                )}
              </section>
            );
          })}
        </div>
      )}
    </Card>
  );
}

function Tile({ label, value, hint, tone, onClick }: { label: string; value: ReactNode; hint: string; tone?: "warn"; onClick?: () => void }) {
  const body = (
    <>
      <span className="label">{label}</span>
      <span className={`value${tone ? " warn" : ""}`}>{value}</span>
      <span className="muted small">{hint}</span>
    </>
  );
  return onClick ? (
    <button type="button" className="card kpi link studio-tile" onClick={onClick}>
      {body}
    </button>
  ) : (
    <div className="card kpi studio-tile">{body}</div>
  );
}

export function StudioOverview({ project, onGo }: { project: StudioProject; onGo: (to: Goto) => void }) {
  const [module, setModule] = useState("");
  const [person, setPerson] = useState("");
  const query = new URLSearchParams();
  if (module) query.set("module", module);
  if (person) query.set("person", person);
  const said = useApi<Overview>(`/docstudio/${project.id}/overview?${query}`, { keepPreviousData: true });
  const d = said.data;
  const t = d?.totals;
  // While another module is asked for, the numbers are still those of the last one.
  const old = said.isLoading || Boolean(said.error);
  const missing = (show: TraceShow) => (t?.[show] && !old ? () => onGo({ to: "trace", filter: { show, module } }) : undefined);
  const docs = (ids: number[], label: string) => (ids.length && !old ? () => onGo({ to: "docs", ids, label }) : undefined);
  const covered = t ? share(t.covered, t.rules) : null;
  const ac = t ? share(t.ac_covered, t.ac) : null;
  return (
    <>
      <MyWork project={project} onGo={onGo} />
      <Card
        title="Sức khoẻ tài liệu"
        subtitle="Dùng để điều phối công việc, không dùng để đánh giá cá nhân."
        collapsible={false}
        actions={
          <div className="toolbar studio-options">
            <select aria-label="Module" value={module} onChange={(e) => setModule(e.target.value)}>
              <option value="">Mọi module</option>
              {d?.modules.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.title}
                </option>
              ))}
            </select>
            <select aria-label="Người phụ trách" value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">Mọi người phụ trách</option>
              {d?.people.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        }
      >
        {!d || !t ? (
          <Loading error={said.error} rows={4} />
        ) : t.rules + t.functions === 0 && !module ? (
          <EmptyKnowledge project={project}>Đưa tài liệu vào kho, số liệu sẽ hiện ở đây.</EmptyKnowledge>
        ) : (
          <>
            {said.error && <Alert tone="error">Chưa tải được số liệu theo bộ lọc này: {said.error.message}. Đang hiện số cũ.</Alert>}
            <div className={`studio-tiles${old ? " eval-dim" : ""}`} aria-busy={said.isLoading}>
              <Tile label="Quy tắc có test case" value={covered === null ? "—" : `${covered}%`} tone={t.gaps ? "warn" : undefined} hint={`${t.covered}/${t.rules} quy tắc${t.gaps ? ` · xem ${t.gaps} chưa có` : ""}`} onClick={missing("gaps")} />
              {t.ac > 0 && <Tile label="AC có test case" value={`${ac}%`} tone={t.gaps_ac ? "warn" : undefined} hint={`${t.ac_covered}/${t.ac} AC${t.gaps_ac ? ` · xem ${t.gaps_ac} chưa có` : ""}`} onClick={missing("gaps_ac")} />}
              <Tile label="Chức năng chưa có BRD" value={t.no_brd} hint={`trên ${t.functions} chức năng`} onClick={missing("no_brd")} />
              <Tile label="Chức năng chưa có SRS" value={t.no_srs} hint={`trên ${t.functions} chức năng`} onClick={missing("no_srs")} />
              <Tile label="Chức năng chưa có test case" value={t.no_testcases} hint={`trên ${t.functions} chức năng`} onClick={missing("no_testcases")} />
              <Tile label="Tài liệu cần sinh lại" value={d.stale.length} tone={d.stale.length ? "warn" : undefined} hint="kho đã đổi sau khi viết" onClick={docs(d.stale, "Cần sinh lại")} />
              <Tile label="Câu hỏi mở" value={d.questions} tone={d.questions ? "warn" : undefined} hint={`trong ${d.question_docs.length} tài liệu`} onClick={docs(d.question_docs, "Còn câu hỏi mở")} />
              <Tile label="Test case thiếu bước hoặc kết quả" value={d.incomplete} tone={d.incomplete ? "warn" : undefined} hint={`trong ${d.incomplete_docs.length} bộ`} onClick={docs(d.incomplete_docs, "Có test case chưa đủ")} />
            </div>
            {person && <p className="small muted">Lọc theo người chỉ áp dụng cho ba số cuối và hoạt động; độ phủ tính trên cả nhóm.</p>}
          </>
        )}
      </Card>
      <Card title="Hoạt động 7 ngày qua" subtitle={module ? "Chỉ các tài liệu của module đang chọn" : undefined} collapsible={false}>
        {!d ? (
          <Loading error={said.error} rows={4} />
        ) : d.activity.length === 0 ? (
          <p className="muted small">Chưa có hoạt động nào trong 7 ngày qua.</p>
        ) : (
          <ul className="studio-activity">
            {d.activity.map((a, n) => {
              const to = a.doc_id ? "doc" : a.import_id ? "import" : a.changeset_id ? "changeset" : null;
              const id = a.doc_id ?? a.import_id ?? a.changeset_id;
              return (
                <li key={n}>
                  <span className="small muted">{dateTime(a.at)}</span>
                  <span>
                    <strong>{a.who ?? "Hệ thống"}</strong> {a.action}{" "}
                    {to && id ? (
                      <button type="button" className="link-btn" onClick={() => onGo({ to, id, project: project.id })}>
                        {a.title}
                      </button>
                    ) : (
                      a.title
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
        {d?.version != null && <Pill>Kho v{d.version}</Pill>}
      </Card>
    </>
  );
}
