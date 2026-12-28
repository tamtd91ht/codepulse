"use client";

/** "Tài liệu đã sinh": found by text, kind, place, person or being out of date, and several
 * sent, downloaded or deleted at once (docs/specs/38 §10). */

import { useMemo, useRef, useState } from "react";

import { ask } from "@/components/Confirm";
import { Icon, IconButton } from "@/components/icons";
import { WorkLine, type useStudioWork } from "@/components/StudioWork";
import { Card, EmptyState, Loading, Message, Pill } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { DOC_KIND, DOC_STATUS, DOC_WRITTEN, type DocBrief, type DocKind, type Kb, type StudioProject, confirmed, studioHolds, treeOrder } from "@/lib/docstudio";
import { type DocFind, NO_FIND, found } from "@/lib/docstudioMake";
import { unfinished } from "@/lib/docstudioWork";
import { download } from "@/lib/feedback";
import { dateTime } from "@/lib/format";

const STATES: { value: string; label: string }[] = [
  { value: "all", label: "Tất cả" },
  { value: "draft", label: "Nháp" },
  { value: "review", label: "Chờ duyệt" },
  { value: "approved", label: "Đã duyệt" },
  // What the approver sent back, on its own too: its writer has to find it (phản ánh #9).
  { value: "returned", label: "Trả lại" },
];
/** "Nháp" also holds what the approver sent back: it is the drafter's to change again. */
const inState = ({ status, replaced_by: replaced }: DocBrief, state: string) => state === "all" || (status === state && !replaced) || (state === "draft" && status === "returned");
const ZIP_MAX = 30; // GET …/docs/export
const canSend = (d: DocBrief) => d.status === "draft" || d.status === "returned";
const canExport = (d: DocBrief) => d.kind !== "automation" && DOC_WRITTEN.includes(d.status);

export function StudioDocList({
  project,
  docs,
  error,
  cap,
  pick,
  workOf,
  onOpen,
  onChanged,
}: {
  project: StudioProject;
  docs: DocBrief[] | undefined;
  error: Error | undefined;
  /** How many the list was asked for: there may be older ones. */
  cap: number | null;
  /** The documents behind a number of the overview. */
  pick: { label: string; count: number; onClear: () => void } | null;
  workOf: ReturnType<typeof useStudioWork>;
  onOpen: (id: number) => void;
  onChanged: () => Promise<unknown>;
}) {
  const [state, setState] = useState("all");
  const [by, setBy] = useState<DocFind>(NO_FIND);
  const [ticked, setTicked] = useState<ReadonlySet<number>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const kb = useApi<Kb>(`/docstudio/${project.id}/kb`);
  const places = useMemo(() => treeOrder((kb.data?.items ?? []).filter((i) => i.kind !== "rule")), [kb.data]);
  const all = docs ?? [];
  const fits = all.filter((d) => found(d, by));
  const rows = fits.filter((d) => inState(d, state));
  const kinds = (Object.keys(DOC_KIND) as DocKind[]).filter((k) => all.some((d) => d.kind === k));
  const people = [...new Set(all.map((d) => d.requested_by).filter((n): n is string => Boolean(n)))].sort((a, b) => a.localeCompare(b, "vi"));
  const filtered = state !== "all" || Object.values(by).some(Boolean);

  const may = { send: studioHolds(project, "docstudio.draft"), drop: studioHolds(project, "docstudio.doc_delete"), approve: studioHolds(project, "docstudio.doc_approve") };
  // An approved one, or one an approver is reading, is deleted only by somebody who approves.
  const canDrop = (d: DocBrief) => may.drop && !unfinished(d.status) && (may.approve || (d.status !== "approved" && d.status !== "review"));
  const usable = (d: DocBrief) => (may.send && canSend(d)) || canExport(d) || canDrop(d);
  const free = rows.filter(usable);
  // Only what is on show is acted on.
  const picked = free.filter((d) => ticked.has(d.id));
  const toSend = may.send ? picked.filter(canSend) : [];
  const toExport = picked.filter(canExport);
  const toDrop = picked.filter(canDrop);
  const clear = () => {
    setTicked(new Set());
    box.current?.focus({ preventScroll: true }); // the buttons go away with the ticks
  };
  const list = (some: DocBrief[]) => (
    <ul className="small">
      {some.slice(0, 6).map((d) => (
        <li key={d.id}>
          {DOC_KIND[d.kind]} #{d.id} · {d.title}
        </li>
      ))}
      {some.length > 6 && <li>và {some.length - 6} tài liệu khác</li>}
    </ul>
  );

  /** One after the other: each keeps its own checks, and one refused does not stop the rest. */
  async function each(some: DocBrief[], done: string, call: (d: DocBrief) => Promise<unknown>) {
    const refused: { id: number; why: string }[] = [];
    for (const [n, d] of some.entries()) {
      setBusy(`${n + 1}/${some.length}`);
      try {
        await call(d);
      } catch (e) {
        refused.push({ id: d.id, why: e instanceof ApiError ? e.message : String(e) });
      }
    }
    setBusy(null);
    const ok = some.length - refused.length;
    const why = refused.slice(0, 5).map((r) => `#${r.id}: ${r.why}`).join("; ");
    setMessage(refused.length ? `Lỗi: ${ok ? `${done} ${ok} tài liệu; ` : ""}${refused.length} tài liệu không thực hiện được. ${why}` : `${done} ${ok} tài liệu.`);
    // What was refused stays ticked, to look at.
    if (refused.length) setTicked(new Set(refused.map((r) => r.id)));
    else clear();
    await onChanged();
  }
  async function send() {
    const skipped = picked.length - toSend.length;
    const body = (
      <>
        {list(toSend)}
        <p className="small muted">Mọi người có quyền duyệt đều nhận được. Muốn chọn người duyệt thì mở từng tài liệu.{skipped ? ` ${skipped} tài liệu đang chọn không phải bản nháp nên được bỏ qua.` : ""}</p>
      </>
    );
    if (await ask({ title: `Gửi duyệt ${toSend.length} tài liệu?`, action: `Gửi duyệt ${toSend.length}`, danger: false, body })) await each(toSend, "Đã gửi duyệt", (d) => api.post(`/docstudio/docs/${d.id}/submit`, {}));
  }
  async function drop() {
    const approved = toDrop.filter((d) => d.status === "approved").length;
    const skipped = picked.length - toDrop.length;
    const body = (
      <>
        {list(toDrop)}
        <p className="small muted">
          {approved ? `${approved} tài liệu đã duyệt. ` : ""}Lấy lại được trong Thùng rác 30 ngày; test case đã đưa sang Testcase vẫn giữ nguyên.
          {skipped ? ` ${skipped} tài liệu bạn không xoá được nên được bỏ qua.` : ""}
        </p>
      </>
    );
    if (await ask({ title: `Xoá ${toDrop.length} tài liệu?`, action: `Xoá ${toDrop.length} tài liệu`, strong: approved > 0 || toDrop.length >= 10, body })) await each(toDrop, "Đã xoá", (d) => api.delete(confirmed(`/docstudio/docs/${d.id}`)));
  }

  return (
    <div className="studio-imports" ref={box} tabIndex={-1}>
      <Card
        title="Tài liệu đã sinh"
        collapsible={false}
        actions={
          picked.length === 0 ? (
            <div className="filter-chips">
              {STATES.map((f) => (
                <button key={f.value} type="button" className={`fchip${state === f.value ? " active" : ""}`} aria-pressed={state === f.value} onClick={() => setState(f.value)}>
                  {f.label} <span className="n">{fits.filter((d) => inState(d, f.value)).length}</span>
                </button>
              ))}
            </div>
          ) : (
            <div className="toolbar">
              <span className="small">{busy ? `Đang xử lý ${busy}…` : `Đã chọn ${picked.length}`}</span>
              {toSend.length > 0 && (
                <button type="button" className="sm" disabled={busy !== null} onClick={() => void send()}>
                  <Icon name="check" size={14} /> Gửi duyệt ({toSend.length})
                </button>
              )}
              {toExport.length > 0 && (
                <button
                  type="button"
                  className="sm"
                  disabled={busy !== null || toExport.length > ZIP_MAX}
                  title={toExport.length > ZIP_MAX ? `Tải tối đa ${ZIP_MAX} tài liệu một lần` : "Một file zip: văn bản dạng Word, test case dạng Excel"}
                  onClick={() => download(`/api/v1/docstudio/${project.id}/docs/export?ids=${toExport.map((d) => d.id).join(",")}`)}
                >
                  <Icon name="download" size={14} /> Tải về ({toExport.length})
                </button>
              )}
              {toDrop.length > 0 && <IconButton icon="remove" tone="danger" label={`Xoá ${toDrop.length} tài liệu đã chọn`} disabled={busy !== null} onClick={() => void drop()} />}
              <button type="button" className="ghost sm" disabled={busy !== null} onClick={clear}>
                Bỏ chọn
              </button>
            </div>
          )
        }
      >
        <Message text={message} onClose={() => setMessage(null)} />
        {pick && (
          <div className="toolbar">
            <button type="button" className="fchip active" onClick={pick.onClear} aria-label={`Bỏ lọc ${pick.label}`}>
              {pick.label} <span className="n">{pick.count}</span> <Icon name="close" size={12} />
            </button>
            <span className="small muted">từ tab Tổng quan</span>
          </div>
        )}
        {all.length > 0 && (
          <div className="toolbar studio-options">
            <input type="search" value={by.text} placeholder="Tìm theo tên hoặc số" aria-label="Tìm tài liệu theo tên hoặc số" onChange={(e) => setBy({ ...by, text: e.target.value })} />
            <select aria-label="Lọc theo loại" value={by.kind} onChange={(e) => setBy({ ...by, kind: e.target.value })}>
              <option value="">Mọi loại</option>
              {kinds.map((k) => (
                <option key={k} value={k}>
                  {DOC_KIND[k]}
                </option>
              ))}
            </select>
            <select aria-label="Lọc theo chức năng" value={by.place} onChange={(e) => setBy({ ...by, place: e.target.value })}>
              <option value="">Mọi chức năng</option>
              {places.map((i) => (
                <option key={i.key} value={i.key}>
                  {i.kind === "module" ? i.title : `\u00a0\u00a0\u00a0${i.title}`}
                </option>
              ))}
            </select>
            <select aria-label="Lọc theo người tạo" value={by.person} onChange={(e) => setBy({ ...by, person: e.target.value })}>
              <option value="">Mọi người tạo</option>
              {people.map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
            <button type="button" className={`fchip${by.stale ? " active" : ""}`} aria-pressed={by.stale} onClick={() => setBy({ ...by, stale: !by.stale })}>
              Cần sinh lại <span className="n">{all.filter((d) => d.stale).length}</span>
            </button>
          </div>
        )}
        {error || !docs ? (
          <Loading error={error} />
        ) : all.length === 0 ? (
          <EmptyState icon="file" title="Chưa có tài liệu nào">
            {project.can_use ? "Chọn định dạng và chức năng ở trên để sinh." : "Tài liệu sinh từ kho sẽ hiện ở đây."}
          </EmptyState>
        ) : rows.length === 0 ? (
          <p className="muted small">
            Không có tài liệu nào khớp bộ lọc.{" "}
            {filtered && (
              <button
                type="button"
                className="ghost sm"
                onClick={() => {
                  setBy(NO_FIND);
                  setState("all");
                }}
              >
                Bỏ lọc
              </button>
            )}
          </p>
        ) : (
          <div className="table-wrap scroll-y">
            <table className={picked.length ? "picking" : undefined}>
              <thead>
                <tr>
                  <th>
                    <span className="studio-pick">
                      <input
                        type="checkbox"
                        disabled={!free.length || busy !== null}
                        checked={free.length > 0 && picked.length === free.length}
                        aria-label="Chọn mọi tài liệu đang hiện"
                        onChange={() => setTicked(picked.length === free.length ? new Set() : new Set(free.map((d) => d.id)))}
                      />
                      <span>Tài liệu</span>
                    </span>
                  </th>
                  <th>Trạng thái</th>
                  <th>Kho</th>
                  <th>Người tạo</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((d) => (
                  <tr key={d.id} className="clickable" onClick={() => onOpen(d.id)}>
                    <td>
                      <span className="studio-pick">
                        <input
                          type="checkbox"
                          checked={ticked.has(d.id) && usable(d)}
                          disabled={!usable(d) || busy !== null}
                          aria-label={`Chọn ${DOC_KIND[d.kind]} #${d.id}`}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => {
                            const next = new Set(picked.map((p) => p.id));
                            if (!next.delete(d.id)) next.add(d.id);
                            setTicked(next);
                          }}
                        />
                        <span>
                          <Pill>{DOC_KIND[d.kind]}</Pill>{" "}
                          <button
                            type="button"
                            className="ghost sm studio-doc-name"
                            onClick={(e) => {
                              e.stopPropagation(); // the row opens it too
                              onOpen(d.id);
                            }}
                          >
                            {d.title}
                          </button>
                          <span className="small muted studio-doc-more">
                            #{d.id}
                            {d.imported ? " · Tải lên" : d.by_ai ? "" : " · Khung không dùng AI"}
                            {d.cases !== null ? ` · ${d.cases} test case` : ""}
                            {d.files !== null ? ` · ${d.files} file` : ""}
                            {d.mr_url ? " · đã có MR" : ""}
                            {d.suite_id ? " · đã vào Testcase" : ""}
                          </span>
                        </span>
                      </span>
                    </td>
                    <td>
                      <Pill tone={DOC_STATUS[d.status]?.tone}>{DOC_STATUS[d.status]?.text ?? d.status}</Pill>
                      {d.replaced_by && <Pill>Đã có bản mới</Pill>}
                      {d.revision_of && d.status !== "approved" && <Pill>Bản sửa đổi</Pill>}
                      {d.stale && (
                        <Pill tone="warn" icon="alert" title={`Mục đã đổi: ${d.stale_keys.join(", ")}`}>
                          Cần sinh lại
                        </Pill>
                      )}
                      {d.error && <div className="small muted">{d.error}</div>}
                      {unfinished(d.status) && <WorkLine found={workOf("doc", d.id)} compact />}
                    </td>
                    <td className="small">{d.base_version ? `v${d.base_version}` : "—"}</td>
                    <td className="small">
                      {d.requested_by ?? "—"}
                      <div className="muted">{dateTime(d.requested_at)}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {cap !== null && all.length >= cap && <p className="small muted">Chỉ hiện {cap} tài liệu mới nhất của dự án.</p>}
      </Card>
    </div>
  );
}
