"use client";

/**
 * The items of the knowledge (docs/specs/38 §4): added, edited, moved and deleted in the tree
 * itself. Every change goes into the person's change set; the knowledge moves once it is approved.
 */

import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { mutate as mutateGlobal } from "swr";

import { ask } from "@/components/Confirm";
import { Modal } from "@/components/CriteriaParts";
import { ItemBody } from "@/components/StudioOriginal";
import { askItems, askRollback } from "@/components/StudioDelete";
import { EmptyKnowledge } from "@/components/StudioEmpty";
import { Icon, IconButton } from "@/components/icons";
import { Alert, Card, Drawer, Loading, Message, Pill } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { COMMON_KEY, KIND_LABEL, confirmed, studioHolds, RULE_PRIORITY, type Priority, type Compare, type Kb, type KbItem, type KbVersion, type StudioProject } from "@/lib/docstudio";
import {
  MARK,
  filterRows,
  inside,
  isCommon,
  rangeOf,
  reordered,
  rowsOf,
  markOf,
  searchText,
  toggleRows,
  topmost,
  type Changeset,
  type ChangesetBrief,
  type Filters,
  type Row,
  type Step,
} from "@/lib/docstudioChanges";
import type { TraceRow } from "@/lib/docstudioTrace";
import { refreshSources } from "@/components/DocStudioSources";
import { dateTime } from "@/lib/format";

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;
const NOTHING: ReadonlySet<string> = new Set();
const NO_FILTER: Filters = { q: "", kind: "", source: "", changed: false };
const PAGE = 200; // rows drawn at once; more on demand
const depthOf = (key: string) => key.split("/").length - 1;
const nameOf = (i: Pick<KbItem, "code" | "title">) => (i.code ? `${i.code} · ${i.title}` : i.title);

type StepBody =
  | { op: "add_rule"; parent: string | null; code: string | null; title: string; body: string; priority: Priority | null }
  | { op: "add_place"; parent: string | null; title: string }
  | { op: "edit"; keys: string[]; code: string | null; title: string; body: string; priority?: Priority | null }
  | { op: "move"; keys: string[]; parent: string }
  | { op: "remove" | "drop" | "order"; keys: string[] }
  | { op: "priority"; keys: string[]; priority: Priority | null };

type Form = { mode: "rule" | "place" | "edit"; parent: string | null; from?: KbItem };

export function Knowledge({ project, initialItem, initialChangeset }: { project: StudioProject; initialItem: string | null; initialChangeset: number | null }) {
  const [picked, setPicked] = useState<number | null>(null);
  const kbKey = `/docstudio/${project.id}/kb`;
  const kb = useApi<Kb>(picked ? `${kbKey}?version=${picked}` : kbKey, { keepPreviousData: true });
  const mine = useApi<Changeset | null>(`/docstudio/${project.id}/changeset`);
  const sent = useApi<ChangesetBrief[]>(`/docstudio/${project.id}/changesets`);
  const [filters, setFilters] = useState<Filters>({ ...NO_FILTER, q: initialItem ?? "" });
  const [ticked, setTicked] = useState<ReadonlySet<string>>(NOTHING);
  const [closed, setClosed] = useState<ReadonlySet<string>>(NOTHING);
  const [opened, setOpened] = useState<ReadonlySet<string>>(NOTHING);
  const [limit, setLimit] = useState(PAGE);
  const last = useRef<string | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [moving, setMoving] = useState(false);
  const [cover, setCover] = useState<"" | "untested" | "recent">("");
  const [ordering, setOrdering] = useState(false);
  const drag = useRef<string | null>(null);
  const [viewing, setViewing] = useState<number | null>(initialChangeset);
  const [history, setHistory] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const draft = mine.data ?? null;
  const steps = draft?.steps;
  const current = kb.data?.version ?? null;
  const latest = !picked && Boolean(kb.data) && kb.data!.version === kb.data!.current;
  // An older version is shown as it was.
  const rows = useMemo(() => rowsOf(kb.data?.items ?? [], latest ? (steps ?? []) : []), [kb.data, steps, latest]);
  const waiting = draft?.status === "review";
  const editable = latest && mine.data !== undefined && !waiting && studioHolds(project, "docstudio.use");

  const sources = useMemo(() => [...new Set(rows.map((r) => r.item.source.name).filter(Boolean))].sort(), [rows]);
  const trace = useApi<{ rows: TraceRow[] }>(latest && cover === "untested" ? `/docstudio/${project.id}/trace` : null);
  const diff = useApi<Compare>(latest && cover === "recent" && current && current > 1 ? `/docstudio/${project.id}/kb/compare?a=${current - 1}&b=${current}` : null);
  const answer = !latest ? undefined : cover === "untested" ? trace : cover === "recent" && current !== 1 ? diff : undefined;
  const only = useMemo(() => {
    if (cover === "untested" && trace.data) return new Set(trace.data.rows.filter((r) => r.kind === "rule" && !r.covered).map((r) => r.key));
    if (cover === "recent" && diff.data) return new Set(diff.data.changes.map((c) => c.key));
    return null;
  }, [cover, trace.data, diff.data]);
  const texts = useMemo(() => rows.map(searchText), [rows]);
  const q = useDeferredValue(filters.q);
  const hasChanges = rows.some((r) => r.mark);
  // Only what the bar can show filters: one gone with a version or an approved set does not.
  const active: Filters = useMemo(
    () => ({ q, kind: filters.kind, source: sources.includes(filters.source) ? filters.source : "", changed: filters.changed && hasChanges }),
    [q, filters, sources, hasChanges],
  );
  const filtering = Boolean(active.q.trim() || active.kind || active.source || active.changed || only);
  const found = useMemo(() => (filtering ? filterRows(rows, texts, active, only) : rows), [rows, texts, active, only, filtering]);
  const shown = useMemo(
    () => (filtering ? found : found.filter((r) => ![...closed].some((c) => r.item.key.startsWith(`${c}/`)))),
    [found, closed, filtering],
  );
  const live = useMemo(() => rows.filter((r) => r.mark !== "removed" && !r.stub), [rows]);
  const liveKeys = useMemo(() => live.map((r) => r.item.key), [live]);
  const counts = useMemo(() => {
    const out = new Map<string, number>();
    for (const { item } of live) {
      if (item.kind !== "rule") continue;
      for (let p = item.parent; p; p = p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : null) out.set(p, (out.get(p) ?? 0) + 1);
    }
    return out;
  }, [live]);
  // What went or moved is no longer chosen.
  const picks = useMemo(() => new Set(liveKeys.filter((k) => ticked.has(k))), [liveKeys, ticked]);
  const pickable = useMemo(() => found.filter((r) => r.mark !== "removed" && !r.stub).map((r) => r.item.key), [found]);
  useEffect(() => setLimit(PAGE), [filters, cover]);

  async function reload() {
    await Promise.all([mutateGlobal(kbKey), mine.mutate(), sent.mutate()]).catch(() => undefined);
  }
  /** After the knowledge itself moved. */
  function moved() {
    void mutateGlobal("/docstudio/projects");
    void mutateGlobal(`/docstudio/${project.id}/kb/versions`);
    void refreshSources(project.id);
  }

  /** One change into the set. The reason it was refused, or null. */
  async function step(body: StepBody): Promise<string | null> {
    setBusy(true);
    try {
      const out = await api.post<Changeset>(`/docstudio/${project.id}/changeset/steps`, { id: draft?.id ?? null, rev: draft?.rev ?? 0, ...body });
      await mine.mutate(out, { revalidate: false });
      return null;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) void reload();
      return errorText(e);
    } finally {
      setBusy(false);
    }
  }

  async function act(what: "undo" | "submit" | "discard", note?: string) {
    if (!draft) return;
    setBusy(true);
    try {
      if (what === "discard") {
        await api.post(confirmed(`/docstudio/changesets/${draft.id}/discard`));
        await mine.mutate(null, { revalidate: false });
        setMessage("Đã bỏ bản thay đổi. Kho giữ nguyên.");
      } else {
        const out = await api.post<Changeset>(`/docstudio/changesets/${draft.id}/${what}`, { rev: draft.rev, note });
        await mine.mutate(out, { revalidate: false });
        if (what === "submit") setMessage("Đã gửi duyệt. Kho đổi khi bản thay đổi được duyệt.");
        else setMessage("Đã hoàn tác. Bấm Hoàn tác lần nữa để làm lại.");
      }
      void sent.mutate();
    } catch (e) {
      setMessage(errorText(e));
      if (e instanceof ApiError && e.status === 409) void reload();
    } finally {
      setBusy(false);
    }
  }

  async function submit() {
    const said = await ask({
      title: `Gửi duyệt ${draft?.count} thay đổi?`,
      action: "Gửi duyệt",
      danger: false,
      body: <p className="small">Duyệt xong, tất cả thành một phiên bản kho mới.</p>,
      input: { label: "Ghi chú cho người duyệt (không bắt buộc)", min: 0, max: 1000, multiline: true },
    });
    if (said) await act("submit", said.text || undefined);
  }

  async function remove(keys: string[]) {
    const all = keys.flatMap((k) => inside(k, liveKeys));
    const one = keys.length === 1 ? rows.find((r) => r.item.key === keys[0])?.item : undefined;
    const count = new Set(all).size;
    const title = one ? `Xoá “${nameOf(one)}”?` : `Xoá ${count} mục đã chọn?`;
    const note = <p className="small muted">Mục được đánh dấu xoá trong bản thay đổi của bạn; kho chỉ đổi khi bản đó được duyệt.</p>;
    try {
      if (!(await askItems(project.id, all, { title, action: `Xoá ${count} mục`, body: note }))) return;
    } catch (e) {
      return setMessage(errorText(e));
    }
    const refused = await step({ op: "remove", keys });
    setMessage(refused ?? `Đã đánh dấu xoá ${count} mục. Bấm Hoàn tác nếu nhầm.`);
    if (!refused) clear();
  }

  async function order(key: string, to: { by: number } | { at: string }) {
    const keys = reordered(rows, key, to);
    if (!keys) return;
    const refused = await step({ op: "order", keys });
    if (refused) setMessage(refused);
  }

  // The buttons that acted go away: the keyboard goes on from the list.
  const list = useRef<HTMLDivElement>(null);
  const clear = () => {
    setTicked(NOTHING);
    list.current?.focus({ preventScroll: true });
  };
  const tick = (key: string, on: boolean, range: boolean) => {
    const targets = range ? rangeOf(shown.filter((r) => r.mark !== "removed" && !r.stub).map((r) => r.item.key), last.current, key) : [key];
    last.current = key;
    setTicked(toggleRows(picks, targets, on, liveKeys));
  };
  const flip = (set: ReadonlySet<string>, key: string) => {
    const next = new Set(set);
    if (!next.delete(key)) next.add(key);
    return next;
  };

  const review = (sent.data ?? []).filter((c) => c.status === "review" && !c.mine);
  const heads = topmost(picks);
  const movable = heads.every((k) => k.includes("/") && !k.endsWith("/chung"));
  const places = live.filter((r) => r.item.kind !== "rule").map((r) => r.item);

  return (
    <div className="stack">
      {review.map((c) => (
        <Alert key={c.id} tone="info">
          <span className="studio-draft">
            <span>
              {c.author ?? "Một người"} gửi bản thay đổi <strong>{c.summary}</strong>
              {c.note ? `: ${c.note}` : ""}
            </span>
            <button type="button" className="sm" onClick={() => setViewing(c.id)}>
              {c.can_decide ? "Xem và duyệt" : "Xem"}
            </button>
          </span>
        </Alert>
      ))}
      <Card
        title={kb.data?.version ? `Phiên bản ${kb.data.version}${latest ? " (hiện hành)" : ""}` : "Kho nghiệp vụ"}
        subtitle={kb.data?.note ? <span className="studio-note">{kb.data.note}</span> : undefined}
        collapsible={false}
        actions={
          <>
            {current !== null && (
              <button type="button" className="ghost sm" onClick={() => setHistory(true)}>
                <Icon name="history" size={14} /> Lịch sử
              </button>
            )}
            {editable && rows.length > 1 && (
              <button type="button" className={ordering ? "sm" : "ghost sm"} aria-pressed={ordering} disabled={filtering && !ordering} title={filtering ? "Bỏ lọc để sắp thứ tự" : undefined} onClick={() => setOrdering(!ordering)}>
                {ordering ? "Xong" : "Sắp thứ tự"}
              </button>
            )}
            {editable && (
              <>
                <button type="button" className="sm" onClick={() => setForm({ mode: "place", parent: null })}>
                  <Icon name="folder" size={14} /> Thêm module
                </button>
                <button type="button" className="primary sm" onClick={() => setForm({ mode: "rule", parent: null })}>
                  <Icon name="plus" size={14} /> Thêm quy tắc
                </button>
              </>
            )}
          </>
        }
      >
        <Message text={message} onClose={() => setMessage(null)} />
        {picked && (
          <Alert tone="warning">
            <span className="studio-draft">
              <span>Đang xem phiên bản cũ, chỉ đọc.</span>
              <button type="button" className="sm" onClick={() => setPicked(null)}>
                Về phiên bản hiện hành
              </button>
            </span>
          </Alert>
        )}
        {sent.error && <Alert tone="error">Không đọc được các bản chờ duyệt: {sent.error.message}</Alert>}
        {mine.error && <Alert tone="error">Không đọc được bản thay đổi của bạn: {mine.error.message}</Alert>}
        {latest && draft && (draft.count > 0 || draft.status !== "open" || draft.can_undo) && (
          <Alert tone={draft.conflicts.length || draft.status === "returned" ? "warning" : "info"}>
            <span className="studio-draft">
              <span>
                <strong>{waiting ? "Bản thay đổi của bạn đang chờ duyệt" : draft.status === "returned" ? "Bản thay đổi bị trả lại" : "Bản thay đổi đang soạn"}</strong> · {draft.summary}
                {!waiting && draft.decision_note ? `. Lý do trả lại: ${draft.decision_note}` : ""}
                {draft.conflicts.length > 0 && `. Kho đã đổi ở ${draft.conflicts.slice(0, 5).join(", ")} sau khi bạn soạn.`}
              </span>
              <span className="row-actions">
                {draft.count > 0 && (
                  <button type="button" className="ghost sm" onClick={() => setViewing(draft.id)}>
                    Xem thay đổi
                  </button>
                )}
                {!waiting && draft.conflict_keys.length > 0 && (
                  <button
                    type="button"
                    className="sm"
                    disabled={busy}
                    onClick={async () => {
                      const refused = await step({ op: "drop", keys: draft.conflict_keys });
                      setMessage(refused ?? "Đã bỏ thay đổi ở các mục bị trùng; các thay đổi khác giữ nguyên.");
                    }}
                  >
                    Bỏ thay đổi ở các mục đó
                  </button>
                )}
                {draft.can_undo && (
                  <button type="button" className="ghost sm" disabled={busy} onClick={() => void act("undo")}>
                    Hoàn tác
                  </button>
                )}
                {draft.count > 0 && (
                  <button
                    type="button"
                    className="ghost sm"
                    disabled={busy}
                    onClick={async () => {
                      const body = <p>{draft.count} thay đổi sẽ mất. Kho giữ nguyên.</p>;
                      if (await ask({ title: "Bỏ bản thay đổi?", action: `Bỏ ${draft.count} thay đổi`, strong: draft.count >= 10, body })) await act("discard");
                    }}
                  >
                    Bỏ
                  </button>
                )}
                {!waiting && draft.count > 0 && (
                  <button type="button" className="primary sm" disabled={busy || draft.conflicts.length > 0} onClick={() => void submit()}>
                    Gửi duyệt
                  </button>
                )}
              </span>
            </span>
          </Alert>
        )}
        {kb.error || !kb.data ? (
          <Loading error={kb.error} rows={6} />
        ) : rows.length === 0 ? (
          <EmptyKnowledge project={project}>Đưa tài liệu nghiệp vụ vào ở tab Import{editable ? ", hoặc bấm Thêm module để soạn tay" : ""}.</EmptyKnowledge>
        ) : (
          <>
            <div className="toolbar studio-filters">
              <input type="search" placeholder="Tìm mã, tên, nội dung" value={filters.q} onChange={(e) => setFilters({ ...filters, q: e.target.value })} aria-label="Tìm mục nghiệp vụ" />
              <select aria-label="Loại mục" value={filters.kind} onChange={(e) => setFilters({ ...filters, kind: e.target.value as Filters["kind"] })}>
                <option value="">Mọi loại</option>
                <option value="module">Module</option>
                <option value="function">Chức năng</option>
                <option value="rule">Quy tắc</option>
                <option value="ac">Tiêu chí (AC)</option>
              </select>
              {sources.length > 0 && (
                <select aria-label="Nguồn" value={filters.source} onChange={(e) => setFilters({ ...filters, source: e.target.value })}>
                  <option value="">Mọi nguồn</option>
                  {sources.map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              )}
              {latest && (
                <select aria-label="Tình trạng" value={cover} onChange={(e) => setCover(e.target.value as typeof cover)}>
                  <option value="">Mọi tình trạng</option>
                  <option value="untested">Chưa có test case</option>
                  <option value="recent">Mới đổi ở phiên bản này</option>
                </select>
              )}
              {hasChanges && (
                <label className="small studio-check">
                  <input type="checkbox" checked={filters.changed} onChange={(e) => setFilters({ ...filters, changed: e.target.checked })} /> Chỉ mục đang thay đổi
                </label>
              )}
              <span className="spacer" />
              {picks.size > 0 ? (
                <span className="studio-picked-bar" role="status">
                  <strong className="small">
                    {picks.size} đã chọn
                  </strong>
                  {pickable.some((k) => !picks.has(k)) && (
                    <button type="button" className="ghost sm" onClick={() => setTicked(toggleRows(picks, pickable, true, liveKeys))}>
                      Chọn tất cả {pickable.length}
                    </button>
                  )}
                  {[...picks].some((k) => rows.find((r) => r.item.key === k)?.item.kind === "rule") && (
                    <select
                      aria-label="Đặt mức ưu tiên cho quy tắc đã chọn"
                      value=""
                      disabled={busy}
                      onChange={async (e) => {
                        const refused = await step({ op: "priority", keys: [...picks], priority: e.target.value === "none" ? null : (e.target.value as Priority) });
                        setMessage(refused ?? "Đã đặt mức ưu tiên trong bản thay đổi của bạn.");
                        if (!refused) clear();
                      }}
                    >
                      <option value="" disabled>
                        Ưu tiên…
                      </option>
                      {Object.entries(RULE_PRIORITY).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                      <option value="none">Bỏ mức ưu tiên</option>
                    </select>
                  )}
                  <button type="button" className="sm" disabled={busy || !movable} title={movable ? undefined : "Module và phần quy tắc chung không chuyển được: bỏ chọn chúng trước"} onClick={() => setMoving(true)}>
                    Chuyển
                  </button>
                  <IconButton icon="remove" tone="danger" label={`Xoá ${picks.size} mục đã chọn`} disabled={busy} onClick={() => void remove(heads)} />
                  <IconButton icon="close" label="Bỏ chọn" onClick={clear} />
                </span>
              ) : (
                <span className="small muted">{filtering ? `${found.length}/${rows.length} mục` : `${rows.length} mục`}</span>
              )}
            </div>
            <div ref={list} tabIndex={-1} className="studio-list">
            {answer && !answer.data ? (
              <Loading error={answer.error} rows={4} />
            ) : found.length === 0 ? (
              <p className="muted small">
                Không có mục khớp.{" "}
                <button type="button" className="ghost sm" onClick={() => { setFilters(NO_FILTER); setCover(""); }}>
                  Bỏ lọc
                </button>
              </p>
            ) : (
              <ul className="studio-rows" aria-label="Mục nghiệp vụ">
                {shown.slice(0, limit).map((row) => (
                  <KnowledgeRow
                    key={row.item.key}
                    row={row}
                    rules={counts.get(row.item.key) ?? 0}
                    flat={filtering}
                    closed={closed.has(row.item.key)}
                    open={opened.has(row.item.key)}
                    ticked={picks.has(row.item.key)}
                    editable={editable && !row.stub}
                    busy={busy}
                    onOrder={ordering && editable && !filtering && !row.stub && row.mark !== "removed" ? (to) => void order(row.item.key, to) : undefined}
                    onDrag={(key) => {
                      drag.current = key;
                    }}
                    onDrop={() => drag.current && drag.current !== row.item.key && void order(drag.current, { at: row.item.key })}
                    onTick={tick}
                    onFold={() => setClosed(flip(closed, row.item.key))}
                    onOpen={() => setOpened(flip(opened, row.item.key))}
                    onForm={setForm}
                    onDelete={() => void remove([row.item.key])}
                  />
                ))}
              </ul>
            )}
            {shown.length > limit && (
              <button type="button" className="ghost sm" onClick={() => setLimit(limit + PAGE)}>
                Hiện thêm {Math.min(PAGE, shown.length - limit)} mục
              </button>
            )}
            </div>
          </>
        )}
      </Card>
      {form && (
        <ItemForm
          form={form}
          places={places}
          onClose={() => setForm(null)}
          onSave={async (body) => {
            const refused = await step(body);
            if (!refused) {
              setForm(null);
              setMessage("Đã thêm vào bản thay đổi. Gửi duyệt khi soạn xong.");
            }
            return refused;
          }}
        />
      )}
      {moving && (
        <MoveForm
          count={picks.size}
          rules={heads.every((k) => rows.find((r) => r.item.key === k)?.item.kind === "rule")}
          places={places.filter((p) => !picks.has(p.key))}
          onClose={() => setMoving(false)}
          onMove={async (parent) => {
            const refused = await step({ op: "move", keys: heads, parent });
            if (!refused) {
              setMoving(false);
              clear();
              setMessage("Đã chuyển trong bản thay đổi của bạn.");
            }
            return refused;
          }}
        />
      )}
      {viewing !== null && (
        <ChangesetDrawer
          id={viewing}
          onDrop={
            draft?.id === viewing && !waiting
              ? async (key) => {
                  const refused = await step({ op: "drop", keys: [key] });
                  setMessage(refused ?? "Đã bỏ thay đổi đó. Bấm Hoàn tác nếu nhầm.");
                }
              : undefined
          }
          onClose={() => setViewing(null)}
          onDecided={(text) => {
            setViewing(null);
            setMessage(text);
            void reload();
            moved();
          }}
        />
      )}
      {history && (
        <HistoryDrawer
          project={project}
          current={kb.data?.current ?? null}
          onClose={() => setHistory(false)}
          onView={(v) => {
            setPicked(v === kb.data?.current ? null : v);
            setTicked(NOTHING);
            setHistory(false);
          }}
          onRolled={(text) => {
            setPicked(null);
            setHistory(false);
            setMessage(text);
            void reload();
            moved();
          }}
        />
      )}
    </div>
  );
}

function KnowledgeRow({
  row: { item, mark },
  rules,
  flat,
  closed,
  open,
  ticked,
  editable,
  busy,
  onOrder,
  onDrag,
  onDrop,
  onTick,
  onFold,
  onOpen,
  onForm,
  onDelete,
}: {
  row: Row;
  rules: number;
  flat: boolean;
  closed: boolean;
  open: boolean;
  ticked: boolean;
  editable: boolean;
  busy: boolean;
  /** Only while ordering. */
  onOrder?: (to: { by: number }) => void;
  onDrag: (key: string) => void;
  onDrop: () => void;
  onTick: (key: string, on: boolean, range: boolean) => void;
  onFold: () => void;
  onOpen: () => void;
  onForm: (form: Form) => void;
  onDelete: () => void;
}) {
  const gone = mark === "removed";
  const can = editable && !gone;
  const place = item.kind !== "rule";
  const shared = isCommon(item.key) || item.key.endsWith("/chung");
  const name = nameOf(item);
  const range = useRef(false);
  return (
    <li
      className={`studio-row kind-${item.kind}${ticked ? " picked" : ""}${gone ? " gone" : ""}`}
      style={{ paddingLeft: flat ? undefined : 8 + depthOf(item.key) * 20 }}
      draggable={Boolean(onOrder) && !busy}
      onDragStart={() => onDrag(item.key)}
      onDragOver={(e) => onOrder && e.preventDefault()}
      onDrop={(e) => {
        if (!onOrder) return;
        e.preventDefault();
        onDrop();
      }}
      onKeyDown={(e) => {
        if (e.key === "Delete" && can && !busy && !(e.target instanceof HTMLInputElement && e.target.type !== "checkbox")) onDelete();
      }}
    >
      {editable && (
        <input
          type="checkbox"
          checked={ticked}
          disabled={gone}
          aria-label={`Chọn ${name}`}
          onClick={(e) => {
            range.current = e.shiftKey;
          }}
          onChange={(e) => {
            onTick(item.key, e.target.checked, range.current);
            range.current = false;
          }}
        />
      )}
      {place && !flat ? (
        <IconButton icon={closed ? "chevronRight" : "chevronDown"} size={14} label={closed ? `Mở ${name}` : `Thu gọn ${name}`} aria-expanded={!closed} onClick={onFold} />
      ) : (
        !flat && <span className="studio-row-gap" />
      )}
      <div className="studio-row-main">
        <button type="button" className="studio-row-name" title={item.key} aria-expanded={open} onClick={onOpen}>
          {item.kind === "rule" ? "" : <span className="small muted">{KIND_LABEL[item.kind]} </span>}
          {name}
        </button>
        {mark && <Pill tone={MARK[mark].tone}>{MARK[mark].text}</Pill>}
        {item.priority && <Pill tone={item.priority === "high" ? "warn" : undefined}>Ưu tiên {RULE_PRIORITY[item.priority].toLowerCase()}</Pill>}
        {place && <span className="small muted"> {rules} quy tắc</span>}
        {open ? (
          <div className="studio-row-open">
            {(item.body || item.original) && <ItemBody item={item} />}
            <p className="small muted">
              {item.source.name ? `Nguồn: ${item.source.name}${item.source.where ? ` · ${item.source.where}` : ""}` : "Chưa ghi nguồn"}
            </p>
          </div>
        ) : (
          item.body && <p className="studio-row-body small muted">{item.body}</p>
        )}
      </div>
      {onOrder && (
        <span className="studio-row-actions">
          <IconButton icon="arrowUp" size={16} label={`Đưa ${name} lên`} disabled={busy} onClick={() => onOrder({ by: -1 })} />
          <IconButton icon="arrowDown" size={16} label={`Đưa ${name} xuống`} disabled={busy} onClick={() => onOrder({ by: 1 })} />
        </span>
      )}
      {can && !onOrder && (
        <span className="studio-row-actions">
          {place && item.key !== COMMON_KEY && (
            <IconButton icon="plus" size={16} label={`Thêm quy tắc vào ${name}`} disabled={busy} onClick={() => onForm({ mode: "rule", parent: item.key })} />
          )}
          {item.kind === "module" && !shared && (
            <IconButton icon="folder" size={16} label={`Thêm chức năng vào ${name}`} disabled={busy} onClick={() => onForm({ mode: "place", parent: item.key })} />
          )}
          {!place && !item.original && <IconButton icon="copy" size={16} label={`Nhân bản ${name}`} disabled={busy} onClick={() => onForm({ mode: "rule", parent: item.parent, from: item })} />}
          <IconButton icon="edit" size={16} label={`Sửa ${name}`} disabled={busy} onClick={() => onForm({ mode: "edit", parent: item.parent, from: item })} />
          <IconButton icon="remove" size={16} tone="danger" label={`Xoá ${name}`} disabled={busy} onClick={onDelete} />
        </span>
      )}
    </li>
  );
}

const placeLabel = (key: string, places: KbItem[]) => {
  const own = places.find((p) => p.key === key);
  const over = own?.parent ? places.find((p) => p.key === own.parent) : undefined;
  return over ? `${over.title} › ${own!.title}` : (own?.title ?? key);
};

function PlaceSelect({ value, places, functions = true, common = true, disabled, onChange }: { value: string; places: KbItem[]; functions?: boolean; common?: boolean; disabled: boolean; onChange: (key: string) => void }) {
  return (
    <select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">Chọn nơi</option>
      {common && <option value={COMMON_KEY}>Chung toàn dự án</option>}
      {places
        .filter((p) => !isCommon(p.key) && !p.key.endsWith("/chung") && (functions || p.kind === "module"))
        .map((p) => (
          <option key={p.key} value={p.key}>
            {placeLabel(p.key, places)}
            {p.kind === "module" && functions ? " (mọi chức năng)" : ""}
          </option>
        ))}
    </select>
  );
}

const CODE = /^[A-Za-z]{1,6}[-_. ]?\d{1,4}[a-z]?$/;

function ItemForm({ form, places, onClose, onSave }: { form: Form; places: KbItem[]; onClose: () => void; onSave: (body: StepBody) => Promise<string | null> }) {
  const { mode, from } = form;
  const editing = mode === "edit";
  const rule = mode === "rule" || from?.kind === "rule";
  // The shared part of a module is chosen as the module itself.
  const [parent, setParent] = useState(() => (form.parent && isCommon(form.parent) ? COMMON_KEY : (form.parent?.replace(/\/chung$/, "") ?? "")));
  const [code, setCode] = useState(editing ? (from?.code ?? "") : "");
  const [title, setTitle] = useState(from ? (editing ? from.title : `Bản sao: ${from.title}`) : "");
  const [body, setBody] = useState(from?.body ?? "");
  const [priority, setPriority] = useState<Priority | "">(from?.priority ?? "");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fixed = editing && from?.original?.kind === "text" && !from.original.whole;
  const wrong = {
    parent: mode === "rule" && !parent ? "Chọn nơi áp dụng" : null,
    code: code.trim() && !CODE.test(code.trim()) ? "Mã gồm chữ rồi số, ví dụ R1, AC-2" : null,
    title: title.trim() ? null : "Nhập tên",
  };
  const what = editing ? KIND_LABEL[from!.kind].toLowerCase() : mode === "rule" ? "quy tắc" : form.parent ? "chức năng" : "module";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setTried(true);
    if (wrong.parent || wrong.code || wrong.title) return;
    setBusy(true);
    const said = { title: title.trim(), body: body.trim(), code: code.trim() || null };
    const refused = await onSave(
      editing
        ? { op: "edit", keys: [from!.key], ...said, body: fixed ? from!.body : said.body, ...(rule ? { priority: priority || null } : {}) }
        : mode === "rule"
          ? { op: "add_rule", parent, ...said, priority: priority || null }
          : { op: "add_place", parent: form.parent, title: said.title },
    );
    if (refused === null) return; // closed by the parent
    setError(refused);
    setBusy(false);
  }

  return (
    <Modal
      title={`${editing ? "Sửa" : from ? "Nhân bản" : "Thêm"} ${what}`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button type="submit" form="studio-item" className="primary" disabled={busy}>
            {busy ? "Đang lưu…" : "Lưu vào bản thay đổi"}
          </button>
        </>
      }
    >
      <form id="studio-item" className="stack" noValidate onSubmit={save}>
        {error && <Alert tone="error">{error}</Alert>}
        {mode === "rule" && (
          <label className="adm-field">
            <span className="small muted">Áp dụng cho *</span>
            <PlaceSelect value={parent} places={places} disabled={busy} onChange={setParent} />
            {tried && wrong.parent && <span className="small studio-wrong">{wrong.parent}</span>}
          </label>
        )}
        {mode === "place" && form.parent && <p className="small muted">Trong module {placeLabel(form.parent, places)}</p>}
        {rule && (
          <label className="adm-field">
            <span className="small muted">Mã (không bắt buộc). AC-1 cho tiêu chí nghiệm thu, R1 cho quy tắc</span>
            <input value={code} maxLength={20} disabled={busy} aria-invalid={Boolean(wrong.code)} onChange={(e) => setCode(e.target.value)} />
            {wrong.code && <span className="small studio-wrong">{wrong.code}</span>}
          </label>
        )}
        <label className="adm-field">
          <span className="small muted">Tên *</span>
          <input value={title} maxLength={300} disabled={busy} aria-invalid={tried && Boolean(wrong.title)} onChange={(e) => setTitle(e.target.value)} />
          {tried && wrong.title && <span className="small studio-wrong">{wrong.title}</span>}
        </label>
        {rule && (
          <label className="adm-field">
            <span className="small muted">Mức ưu tiên</span>
            <select value={priority} disabled={busy} onChange={(e) => setPriority(e.target.value as Priority | "")}>
              <option value="">Chưa đặt</option>
              {Object.entries(RULE_PRIORITY).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        )}
        {fixed ? (
          <Alert tone="info">Nội dung là bản gốc của nguồn “{from?.source.name}”. Muốn đổi nội dung, thay bản mới cho nguồn đó ở tab Import.</Alert>
        ) : (
          (rule || editing) && (
            <label className="adm-field">
              <span className="small muted">Nội dung</span>
              <textarea rows={7} value={body} maxLength={8000} disabled={busy} onChange={(e) => setBody(e.target.value)} />
            </label>
          )
        )}
      </form>
    </Modal>
  );
}

function MoveForm({ count, rules, places, onClose, onMove }: { count: number; rules: boolean; places: KbItem[]; onClose: () => void; onMove: (parent: string) => Promise<string | null> }) {
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <Modal
      title={`Chuyển ${count} mục`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button
            type="button"
            className="primary"
            disabled={busy || !to}
            onClick={async () => {
              setBusy(true);
              const refused = await onMove(to);
              if (refused === null) return;
              setError(refused);
              setBusy(false);
            }}
          >
            Chuyển
          </button>
        </>
      }
    >
      <div className="stack">
        {error && <Alert tone="error">{error}</Alert>}
        <label className="adm-field">
          <span className="small muted">{rules ? "Chuyển tới" : "Chuyển tới module (chức năng đi cùng các quy tắc bên trong)"}</span>
          <PlaceSelect value={to} places={places} functions={rules} common={rules} disabled={busy} onChange={setTo} />
        </label>
        <p className="small muted">Tài liệu và test case đang dựa vào các mục này vẫn giữ liên kết.</p>
      </div>
    </Modal>
  );
}

function StepList({ steps, onDrop }: { steps: Step[]; onDrop?: (key: string) => void }) {
  return (
    <>
      {steps.map((s, n) => {
        const mark = markOf(s);
        const item = (s.after ?? s.before)!;
        return (
          <div key={n} className="studio-change">
            <div>
              <Pill tone={MARK[mark].tone}>{MARK[mark].text}</Pill> <strong title={item.key}>{nameOf(item)}</strong>
              {onDrop && (
                <button type="button" className="ghost sm" onClick={() => onDrop(item.key)}>
                  Bỏ thay đổi này
                </button>
              )}
            </div>
            {mark === "moved" && (
              <p className="small muted">
                {s.before!.parent} → {s.after!.parent}
              </p>
            )}
            {s.before && s.after && s.before.priority !== s.after.priority && (
              <p className="small muted">
                Ưu tiên: {s.before.priority ? RULE_PRIORITY[s.before.priority] : "chưa đặt"} → {s.after.priority ? RULE_PRIORITY[s.after.priority] : "chưa đặt"}
              </p>
            )}
            {s.before && s.after ? (
              (s.before.hash !== s.after.hash || s.before.code !== s.after.code) && (
                <div className="grid two">
                  <div>
                    <p className="small muted">Trước: {nameOf(s.before)}</p>
                    <ItemBody item={s.before} muted later />
                  </div>
                  <div>
                    <p className="small muted">Sau: {nameOf(s.after)}</p>
                    <ItemBody item={s.after} later />
                  </div>
                </div>
              )
            ) : (
              <ItemBody item={item} muted={!s.after} later />
            )}
          </div>
        );
      })}
    </>
  );
}

function ChangesetDrawer({ id, onDrop, onClose, onDecided }: { id: number; onDrop?: (key: string) => Promise<void>; onClose: () => void; onDecided: (text: string) => void }) {
  const row = useApi<Changeset>(`/docstudio/changesets/${id}`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const c = row.data;

  async function decide(what: "approve" | "return", note: string) {
    setBusy(true);
    try {
      const out = await api.post<Changeset>(`/docstudio/changesets/${id}/${what}`, { rev: c!.rev, note: note || undefined });
      onDecided(what === "approve" ? `Đã duyệt vào phiên bản ${out.applied_version}.` : "Đã trả lại người soạn.");
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
      void row.mutate();
    }
  }

  return (
    <Drawer
      title={c ? `Bản thay đổi ${c.summary}` : "Bản thay đổi"}
      width={860}
      onClose={onClose}
      actions={
        c?.can_decide && (
          <>
            <button
              type="button"
              className="sm"
              disabled={busy}
              onClick={async () => {
                const why = await ask({ title: "Trả lại bản thay đổi?", action: "Trả lại", danger: false, input: { label: "Lý do (ít nhất 3 ký tự)", min: 3, max: 1000, multiline: true } });
                if (why) void decide("return", why.text);
              }}
            >
              Trả lại
            </button>
            <button
              type="button"
              className="primary sm"
              disabled={busy || c.conflicts.length > 0}
              onClick={async () => {
                const reason = c.mine && c.removed >= 10;
                const sure = await ask({
                  title: `Duyệt ${c.count} thay đổi vào kho?`,
                  action: "Duyệt vào kho",
                  danger: false,
                  strong: c.removed >= 10,
                  body: c.removed > 0 ? <p>{c.removed} mục sẽ bị xoá khỏi kho.</p> : undefined,
                  input: { label: reason ? "Lý do (bản này do bạn soạn và xoá nhiều mục)" : "Ghi chú (không bắt buộc)", min: reason ? 3 : 0, max: 1000 },
                });
                if (sure) void decide("approve", sure.text);
              }}
            >
              Duyệt
            </button>
          </>
        )
      }
    >
      {row.error || !c ? (
        <Loading error={row.error} rows={5} />
      ) : (
        <div className="stack">
          {error && <Alert tone="error">{error}</Alert>}
          <p className="small muted">
            {c.author ?? "—"}
            {c.submitted_at ? ` · gửi ${dateTime(c.submitted_at)}` : ""}
            {c.note ? ` · ${c.note}` : ""}
          </p>
          {c.conflicts.length > 0 && <Alert tone="warning">Kho đã đổi ở {c.conflicts.join(", ")} sau khi soạn, nên chưa duyệt được.</Alert>}
          {c.steps.length === 0 && <p className="muted small">Không còn thay đổi nào.</p>}
          <StepList
            steps={c.steps}
            onDrop={
              onDrop &&
              (async (key) => {
                await onDrop(key);
                await row.mutate();
              })
            }
          />
        </div>
      )}
    </Drawer>
  );
}

function HistoryDrawer({
  project,
  current,
  onClose,
  onView,
  onRolled,
}: {
  project: StudioProject;
  current: number | null;
  onClose: () => void;
  onView: (version: number) => void;
  onRolled: (text: string) => void;
}) {
  const versions = useApi<KbVersion[]>(`/docstudio/${project.id}/kb/versions`);
  const list = versions.data ?? [];
  const [pair, setPair] = useState<{ a: number; b: number } | null>(null);
  const a = pair?.a ?? list[1]?.number;
  const b = pair?.b ?? list[0]?.number;
  const [comparing, setComparing] = useState(false);
  const compared = useApi<Compare>(comparing && a && b && a !== b ? `/docstudio/${project.id}/kb/compare?a=${a}&b=${b}` : null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function rollback(version: number) {
    try {
      const sure = await askRollback(project.id, version);
      if (!sure) return;
      setBusy(true);
      const out = await api.post<KbVersion>(confirmed(`/docstudio/${project.id}/kb/rollback`), { version, seen: sure.seen });
      onRolled(`Đã tạo phiên bản ${out.number} từ phiên bản ${version}.`);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
      void versions.mutate();
    }
  }
  const choose = (which: "a" | "b") => (
    <select aria-label={which === "a" ? "Từ phiên bản" : "Tới phiên bản"} value={which === "a" ? a : b} onChange={(e) => setPair({ a, b, [which]: Number(e.target.value) })}>
      {list.map((v) => (
        <option key={v.number} value={v.number}>
          v{v.number}
        </option>
      ))}
    </select>
  );

  return (
    <Drawer title="Lịch sử phiên bản" width={860} onClose={onClose}>
      {versions.error || !versions.data ? (
        <Loading error={versions.error} rows={5} />
      ) : (
        <div className="stack">
          {error && <Alert tone="error">{error}</Alert>}
          {list.length > 1 && (
            <div className="toolbar">
              <span className="small">So sánh</span>
              {choose("a")}
              <span className="small">với</span>
              {choose("b")}
              <button type="button" className="sm" disabled={a === b} onClick={() => setComparing(!comparing)}>
                {comparing ? "Đóng so sánh" : "So sánh"}
              </button>
            </div>
          )}
          {comparing &&
            a !== b &&
            (compared.error || !compared.data ? (
              <Loading error={compared.error} />
            ) : compared.data.changes.length === 0 ? (
              <p className="muted small">Hai phiên bản giống nhau.</p>
            ) : (
              <>
                <p className="small">
                  +{compared.data.added} mục mới · {compared.data.changed} mục đổi · −{compared.data.removed} mục bỏ
                </p>
                <StepList steps={compared.data.changes} />
              </>
            ))}
          {!comparing && (
            <ul className="studio-rows">
              {list.map((v) => (
                <li key={v.number} className="studio-row">
                  <div className="studio-row-main">
                    <strong>v{v.number}</strong> {v.number === current && <Pill tone="good">Hiện hành</Pill>}{" "}
                    <span className="small muted">
                      {v.item_count} mục · {v.created_by ?? "—"} · {dateTime(v.created_at)}
                    </span>
                    <p className="studio-note small">
                      {v.rollback_of ? `Quay về v${v.rollback_of}. ` : ""}
                      {v.note}
                    </p>
                  </div>
                  <span className="row-actions">
                    <button type="button" className="ghost sm" onClick={() => onView(v.number)}>
                      Xem
                    </button>
                    {v.number !== current && studioHolds(project, "docstudio.rollback") && (
                      <button type="button" className="ghost sm" disabled={busy} onClick={() => void rollback(v.number)}>
                        Quay về
                      </button>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Drawer>
  );
}
