"use client";

/** The proposals of an import, looked at and corrected before they go for approval (docs/specs/38 §6):
 * rename, code, move, cut a long one, take out what a new version dropped. */

import { memo, useEffect, useMemo, useState } from "react";

import { Icon } from "@/components/icons";
import { ItemBody, SourceSpot } from "@/components/StudioOriginal";
import { Alert, Drawer, Loading, Pill, Segmented } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import {
  HELD,
  KIND_LABEL,
  LABEL,
  RESOLUTION,
  type ImportDetail,
  type KbItem,
  type Label,
  type Proposal,
  type Resolution,
} from "@/lib/docstudio";
import type { SourceTree, SourceVersion } from "@/lib/docstudioSources";

export interface Choice {
  decision?: string | null;
  label?: Label;
  resolution?: Resolution | null;
  body?: string;
}
const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : "không kết nối được máy chủ"}`;
const NEW = "\0new";

interface Place {
  key: string;
  name: string;
}
export interface Places {
  modules: Place[];
  functions: (Place & { module: string })[];
}

/** Every place a rule can go: of the source tree, and those this import proposes. */
export function usePlaces(projectId: number, items: Proposal[]): Places {
  const tree = useApi<SourceTree>(`/docstudio/${projectId}/tree`);
  return useMemo(() => {
    const modules = new Map<string, string>([["chung-toan-du-an", "Chung toàn dự án"]]);
    const functions = new Map<string, string>();
    const nodes = tree.data?.nodes ?? [];
    for (const n of nodes) (n.parent_id === null ? modules : functions).set(n.key, n.name);
    for (const i of items) if (i.kind !== "rule" && i.label !== "gone") (i.kind === "module" ? modules : functions).set(i.key, i.title);
    return {
      modules: [...modules].map(([key, name]) => ({ key, name })),
      functions: [...functions].filter(([key]) => !key.endsWith("/chung")).map(([key, name]) => ({ key, name, module: key.split("/")[0] })),
    };
  }, [tree.data, items]);
}

/** A module and a function in it, there already or new. */
export function PlacePick({ places, module, fn, onChange }: { places: Places; module: string; fn: string; onChange: (module: string, fn: string) => void }) {
  const known = places.modules.some((m) => m.key === module);
  const inside = places.functions.filter((f) => f.module === module);
  const fnKnown = fn === "" || inside.some((f) => f.key === fn);
  return (
    <div className="studio-place">
      <label className="adm-field">
        <span className="small muted">Module</span>
        <select value={known ? module : NEW} onChange={(e) => onChange(e.target.value === NEW ? "" : e.target.value, "")}>
          {places.modules.map((m) => (
            <option key={m.key} value={m.key}>
              {m.name}
            </option>
          ))}
          <option value={NEW}>+ Module mới…</option>
        </select>
      </label>
      {!known && (
        <label className="adm-field">
          <span className="small muted">Tên module mới</span>
          <input value={module} maxLength={300} autoFocus onChange={(e) => onChange(e.target.value, fn)} />
        </label>
      )}
      <label className="adm-field">
        <span className="small muted">Chức năng</span>
        <select value={fnKnown ? fn : NEW} onChange={(e) => onChange(module, e.target.value === NEW ? " " : e.target.value)}>
          <option value="">Chung của module</option>
          {inside.map((f) => (
            <option key={f.key} value={f.key}>
              {f.name}
            </option>
          ))}
          <option value={NEW}>+ Chức năng mới…</option>
        </select>
      </label>
      {!fnKnown && (
        <label className="adm-field">
          <span className="small muted">Tên chức năng mới</span>
          <input value={fn.trimStart()} maxLength={300} autoFocus onChange={(e) => onChange(module, e.target.value || " ")} />
        </label>
      )}
    </div>
  );
}
const placeReady = (module: string, fn: string) => Boolean(module.trim()) && (fn === "" || Boolean(fn.trim()));
const placeBody = (module: string, fn: string) => ({ module: module.trim(), function: fn.trim() || null });
const placeOf = (key: string): [string, string] => {
  const [module, fn] = key.split("/");
  return [module, fn === "chung" || !fn ? "" : `${module}/${fn}`];
};

function placeText(places: Places, key: string): string {
  const [module, fn] = placeOf(key);
  const top = places.modules.find((m) => m.key === module)?.name ?? module;
  return `${top} › ${fn ? (places.functions.find((f) => f.key === fn)?.name ?? fn) : "Chung"}`;
}

/** Sends one change in its turn and shows the import as it is after it; throws what was refused. */
export type Save = (call: () => Promise<ImportDetail>) => Promise<void>;

function useSend(importId: number, save: Save) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function send(call: (base: string) => Promise<ImportDetail>): Promise<boolean> {
    setSending(true);
    setError(null);
    try {
      await save(() => call(`/docstudio/imports/${importId}/items`));
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setSending(false);
    }
  }
  return { busy: sending, error, send };
}

/** What had the focus is gone: the keyboard goes on from the row, or from the first one. */
function focusRow(id: number) {
  requestAnimationFrame(() => {
    const row = document.querySelector(`[data-proposal="${id}"]`) ?? document.querySelector("[data-proposal]");
    row?.querySelector<HTMLElement>("button, input")?.focus();
  });
}

/** Moves the picked rules on show, all at once. */
export function MoveMany({ importId, ids, places, save, onClose }: { importId: number; ids: number[]; places: Places; save: Save; onClose: () => void }) {
  const [[module, fn], setPlace] = useState<[string, string]>([places.modules[0]?.key ?? "", ""]);
  const { busy, error, send } = useSend(importId, save);
  return (
    <div className="studio-change">
      <strong>Chuyển {ids.length} quy tắc đang chọn sang</strong>
      <PlacePick places={places} module={module} fn={fn} onChange={(m, f) => setPlace([m, f])} />
      {error && <Alert tone="error">{error}</Alert>}
      <div className="row-actions">
        <button
          type="button"
          className="primary sm"
          disabled={busy || !placeReady(module, fn)}
          onClick={async () => (await send((base) => api.post<ImportDetail>(`${base}/move`, { ids, ...placeBody(module, fn) }))) && (onClose(), focusRow(ids[0]))}
        >
          {busy ? "Đang chuyển…" : `Chuyển ${ids.length} mục`}
        </button>
        <button type="button" className="ghost sm" disabled={busy} onClick={onClose}>
          Đóng
        </button>
      </div>
    </div>
  );
}

function EditItem({ importId, item, places, save, onClose }: { importId: number; item: Proposal; places: Places; save: Save; onClose: () => void }) {
  const rule = item.kind === "rule";
  const [title, setTitle] = useState(item.title);
  const [code, setCode] = useState(item.code ?? "");
  const [body, setBody] = useState(item.body);
  // Where it was when the form opened: moved from elsewhere meanwhile, it stays where it was put.
  const [[wasModule, wasFn]] = useState(() => placeOf(item.key));
  const [[module, fn], setPlace] = useState<[string, string]>([wasModule, wasFn]);
  const { busy, error, send } = useSend(importId, save);
  const fixed = Boolean(item.original && !item.original.whole);
  const moved = module !== wasModule || fn !== wasFn;
  return (
    <form
      className="studio-change"
      onSubmit={async (e) => {
        e.preventDefault();
        const change = {
          ...(title.trim() !== item.title ? { title: title.trim() } : {}),
          ...(rule && code.trim() !== (item.code ?? "") ? { code: code.trim() || null } : {}),
          ...(!fixed && body !== item.body ? { body } : {}),
          ...(rule && moved ? { place: placeBody(module, fn) } : {}),
        };
        if (!Object.keys(change).length || (await send((base) => api.patch<ImportDetail>(`${base}/${item.id}`, change)))) onClose();
      }}
    >
      <div className="studio-place">
        {rule && (
          <label className="adm-field studio-code">
            <span className="small muted">Mã</span>
            <input value={code} maxLength={40} placeholder="R1, AC-2" onChange={(e) => setCode(e.target.value)} />
          </label>
        )}
        <label className="adm-field studio-wide">
          <span className="small muted">Tên</span>
          <input value={title} maxLength={300} required autoFocus onChange={(e) => setTitle(e.target.value)} />
        </label>
      </div>
      {rule && <PlacePick places={places} module={module} fn={fn} onChange={(m, f) => setPlace([m, f])} />}
      {fixed ? (
        <p className="small muted">Nội dung có ảnh hoặc quá dài nên giữ nguyên bản gốc. Muốn sửa chữ: tách mục trước.</p>
      ) : (
        <label className="adm-field">
          <span className="small muted">Nội dung</span>
          <textarea rows={5} value={body} maxLength={8000} onChange={(e) => setBody(e.target.value)} />
        </label>
      )}
      {error && <Alert tone="error">{error}</Alert>}
      <div className="row-actions">
        <button type="submit" className="primary sm" disabled={busy || !title.trim() || !placeReady(module, fn)}>
          {busy ? "Đang lưu…" : "Lưu"}
        </button>
        <button type="button" className="ghost sm" disabled={busy} onClick={onClose}>
          Đóng
        </button>
      </div>
    </form>
  );
}

const LINES_SHOWN = 400;

/** The lines of the source an item stands on; a tick starts a new item there. */
function CutItem({ importId, item, save, onClose }: { importId: number; item: Proposal; save: Save; onClose: () => void }) {
  const { at, units } = item;
  const source = useApi<SourceVersion>(units || !at ? null : `/docstudio/source-versions/${at.version}`, { fixed: true });
  const [starts, setStarts] = useState<ReadonlySet<number>>(new Set());
  const [shown, setShown] = useState(LINES_SHOWN);
  const { busy, error, send } = useSend(importId, save);
  const [first, last] = at?.lines ?? [1, 1];
  const lines = useMemo(
    () =>
      units
        ? units.map((text, k) => ({ n: k + 1, text }))
        : (source.data?.text ?? "")
            .split("\n")
            .slice(first - 1, last)
            .map((text, k) => ({ n: first + k, text }))
            .filter((l) => l.text.trim()),
    [units, source.data, first, last],
  );
  const toggle = (n: number) => {
    const next = new Set(starts);
    if (!next.delete(n)) next.add(n);
    setStarts(next);
  };
  return (
    <Drawer
      title="Tách mục"
      onClose={onClose}
      width="wide"
      actions={
        <button
          type="button"
          className="primary sm"
          disabled={busy || !starts.size}
          onClick={async () => (await send((base) => api.post<ImportDetail>(`${base}/${item.id}/cut`, { lines: [...starts].sort((a, b) => a - b) }))) && onClose()}
        >
          {busy ? "Đang tách…" : starts.size ? `Tách thành ${starts.size + 1} mục` : "Tách mục"}
        </button>
      }
    >
      <div className="stack">
        <p className="small muted">Tick những dòng bắt đầu một mục mới. Chữ và ảnh giữ nguyên như trong nguồn; tên mục lấy từ dòng đầu, sửa được sau.</p>
        {error && <Alert tone="error">{error}</Alert>}
        {!units && !source.data ? (
          <Loading error={source.error} rows={6} />
        ) : (
          <ol className="studio-cut">
            {lines.slice(0, shown).map((l, k) => (
              <li key={l.n} className={starts.has(l.n) ? "on" : undefined}>
                <label>
                  <input type="checkbox" disabled={k === 0 || busy} checked={k === 0 || starts.has(l.n)} onChange={() => toggle(l.n)} aria-label={`Bắt đầu mục mới ở dòng ${l.n}`} />
                  <span className="small muted">{l.n}</span>
                  <span>{l.text}</span>
                </label>
              </li>
            ))}
          </ol>
        )}
        {lines.length > shown && (
          <button type="button" className="sm" onClick={() => setShown(shown + LINES_SHOWN)}>
            Hiện thêm dòng ({lines.length - shown})
          </button>
        )}
      </div>
    </Drawer>
  );
}

export const ProposalRow = memo(function ProposalRow({
  importId,
  item,
  places,
  byAi,
  later,
  editable,
  busy,
  onChoose,
  onEditing,
  save,
}: {
  importId: number;
  item: Proposal;
  places: Places;
  byAi: boolean;
  /** Among many: a long original is opened when asked for. */
  later: boolean;
  editable: boolean;
  busy: boolean;
  onChoose: (id: number, c: Choice) => void;
  onEditing: (id: number, on: boolean) => void;
  save: Save;
}) {
  const [body, setBody] = useState(item.edited_body ?? item.body);
  const [asked, setAsked] = useState<"edit" | "cut" | null>(null);
  const open = editable ? asked : null;
  const setOpen = (next: "edit" | "cut" | null) => {
    setAsked(next);
    if (next === null) focusRow(item.id);
  };
  const { id } = item;
  useEffect(() => {
    if (open !== "edit") return;
    onEditing(id, true);
    return () => onEditing(id, false);
  }, [open, id, onEditing]);
  const gone = item.label === "gone";
  const existing: Pick<KbItem, "title" | "body" | "original"> | null = item.existing;
  const picked = item.decision === "approve";
  const verb = gone ? "Gỡ khỏi kho" : "Đưa vào kho";
  return (
    <div className={`studio-proposal${picked ? " picked" : ""}`} data-proposal={item.id}>
      <div className="toolbar">
        {editable ? (
          <label className="small">
            <input type="checkbox" checked={picked} disabled={busy} onChange={(e) => onChoose(item.id, { decision: e.target.checked ? "approve" : "skip" })} /> {verb}
          </label>
        ) : (
          <Pill tone={picked ? (gone ? "bad" : "good") : undefined}>{picked ? verb : gone ? "Giữ trong kho" : "Bỏ qua"}</Pill>
        )}
        <Pill tone={LABEL[item.label].tone}>{LABEL[item.label].text}</Pill>
        <Pill>{KIND_LABEL[item.kind]}</Pill>
        {item.held && <Pill tone="bad">{HELD[item.held].pill}</Pill>}
        {item.stage === "applied" && <Pill tone="good">Gói đã vào kho</Pill>}
        {item.stage === "returned" && <Pill tone="bad">Gói bị trả lại</Pill>}
        <strong>
          {item.code ? `${item.code} · ` : ""}
          {item.title}
        </strong>
        <span className="spacer" />
        {editable && !gone && (
          <>
            {(item.units || (item.at && item.at.lines[1] > item.at.lines[0])) && (
              <button type="button" className={item.held ? "sm" : "ghost sm"} disabled={busy} onClick={() => setOpen("cut")}>
                Tách mục
              </button>
            )}
            <button type="button" className="ghost sm" disabled={busy} aria-expanded={open === "edit"} onClick={() => setOpen(open === "edit" ? null : "edit")}>
              <Icon name="edit" size={14} /> Sửa
            </button>
            {byAi && (
              <select aria-label="Đổi nhãn" value={item.label} disabled={busy} onChange={(e) => onChoose(item.id, { label: e.target.value as Label })}>
                {(Object.keys(LABEL) as Label[])
                  .filter((l) => l !== "gone")
                  .map((l) => (
                    <option key={l} value={l}>
                      {LABEL[l].text}
                    </option>
                  ))}
              </select>
            )}
          </>
        )}
      </div>
      <div className="small muted">{placeText(places, item.key)}</div>
      {item.held && <div className="small">{HELD[item.held].text}</div>}
      {item.reason && <div className="small muted">{byAi && !gone ? `AI: ${item.reason}` : item.reason}</div>}
      {open === "edit" && <EditItem importId={importId} item={item} places={places} save={save} onClose={() => setOpen(null)} />}
      {open === "cut" && <CutItem importId={importId} item={item} save={save} onClose={() => setOpen(null)} />}
      {open !== "edit" && (
        <div className={existing && !gone ? "grid two" : undefined}>
          {existing && !gone && (
            <div>
              <div className="small muted">Mục trong kho</div>
              <ItemBody item={existing} muted later />
            </div>
          )}
          <div>
            {existing && !gone && <div className="small muted">Bản mới</div>}
            <ItemBody item={item} later={later} />
            <SourceSpot source={item.source} last={item.at?.lines[1]} />
          </div>
        </div>
      )}
      {item.label === "conflict" && (
        <div className="stack studio-options">
          {editable ? (
            <Segmented
              label="Xử lý mâu thuẫn"
              value={item.resolution ?? ("" as Resolution)}
              onChange={(r) => onChoose(item.id, { resolution: r, ...(r === "edited" ? { body } : {}) })}
              // The words of a source longer than an item are not retyped here: what is past them would go.
              options={(Object.keys(RESOLUTION) as Resolution[]).filter((r) => r !== "edited" || !item.original || item.original.whole).map((r) => ({ value: r, label: RESOLUTION[r] }))}
            />
          ) : (
            <span className="small">Xử lý: {item.resolution ? RESOLUTION[item.resolution] : "chưa chọn"}</span>
          )}
          {item.resolution === "edited" && editable && (
            <>
              <textarea rows={4} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Nội dung sửa tay" />
              <div>
                <button type="button" className="sm" onClick={() => onChoose(item.id, { resolution: "edited", body })}>
                  Lưu nội dung
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
});

interface Hit {
  docs: { id: number; kind: string; title: string; cases: number }[];
  cases: number;
}
/** What the picked changes and removals touch: asked for once, on a press. */
export function ImportImpact({ projectId, items }: { projectId: number; items: Proposal[] }) {
  const keys = items.filter((i) => i.decision === "approve" && i.stage !== "applied" && i.resolution !== "keep_old" && (i.label === "changed" || i.label === "conflict" || i.label === "gone")).map((i) => i.matches ?? i.key);
  const asked = keys.join("|");
  const [hit, setHit] = useState<{ asked: string; out: Hit } | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!keys.length) return null;
  const out = hit?.asked === asked ? hit.out : null;
  return (
    <div className="studio-change">
      <div className="toolbar">
        <strong>{keys.length} mục đổi hoặc gỡ khỏi kho</strong>
        <span className="spacer" />
        {!out && (
          <button
            type="button"
            className="sm"
            onClick={async () => {
              setError(null);
              try {
                setHit({ asked, out: await api.post<Hit>(`/docstudio/${projectId}/kb/impact`, { keys }) });
              } catch (e) {
                setError(errorText(e));
              }
            }}
          >
            Xem tài liệu bị ảnh hưởng
          </button>
        )}
      </div>
      {error && <Alert tone="error">{error}</Alert>}
      {out &&
        (out.docs.length ? (
          <>
            <p className="small">
              {out.docs.length} tài liệu sẽ thành “Cần sinh lại”, {out.cases} test case dựa vào các mục này:
            </p>
            <ul className="small">
              {out.docs.map((d) => (
                <li key={d.id}>
                  <a href={`/docstudio?project=${projectId}&doc=${d.id}`} target="_blank" rel="noreferrer">
                    {d.title}
                  </a>
                  {d.cases ? ` · ${d.cases} test case` : ""}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="small muted">Chưa có tài liệu hay test case nào dựa vào các mục này.</p>
        ))}
    </div>
  );
}
