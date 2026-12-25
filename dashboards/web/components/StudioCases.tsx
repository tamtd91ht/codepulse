"use client";

/**
 * The test cases of a set (docs/specs/38 §5): read, written in place and reviewed one by one.
 * What is typed is saved by itself; Ctrl+Z takes a change back.
 */

import { type KeyboardEvent, type RefObject, memo, useDeferredValue, useEffect, useId, useMemo, useRef, useState } from "react";

import { ask } from "@/components/Confirm";
import { Icon, IconButton } from "@/components/icons";
import { Alert, EmptyState, Pill } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { CATEGORY, PRIORITY, type DocDetail, type StudioCase, type TestStep } from "@/lib/docstudio";
import {
  type CaseFilter,
  type CaseInfo,
  type CaseOrder,
  type CaseRule,
  NO_FILTER,
  answered,
  blank,
  filtering,
  incomplete,
  inserted,
  moved,
  openNotes,
  ordered,
  questionsOf,
  shownCases,
  statsOf,
  stepsOf,
  toFix,
  unfit,
} from "@/lib/docstudioCases";
import { CaseQueue, type SaveState } from "@/lib/docstudioSave";
import { dateTime } from "@/lib/format";

const SAVE_AFTER = 900;
const HISTORY = 100;
const STEPS_MAX = 40; // app/docstudio/ai.py clean_case
const REFS_MAX = 20;
const VERDICT = {
  pass: { text: "Đạt", tone: "good" },
  fix: { text: "Cần sửa", tone: "bad" },
  drop: { text: "Nên bỏ", tone: "bad" },
} as const;
const nameOf = (r?: CaseRule) => (r ? (r.code ?? r.title) : "");

const keptOf = (doc: DocDetail) => ({ hash: doc.content_hash, status: doc.status, cases: doc.result?.cases ?? [] });

/** The cases as typed, their history, and saving them. */
function useCases(doc: DocDetail, onSaved: (doc: DocDetail) => void) {
  const saved = useRef(onSaved);
  saved.current = onSaved;
  const fresh = useRef(doc);
  const own = useRef(false);
  const [save, setSave] = useState<SaveState>("saved");
  const [error, setError] = useState<string | null>(null);
  const [queue] = useState(
    () =>
      new CaseQueue(
        keptOf(doc),
        async (cases, base, status) => {
          const out = await api.patch<DocDetail>(`/docstudio/docs/${doc.id}`, { cases, base_hash: base, base_status: status });
          fresh.current = out;
          saved.current(out);
          return { hash: out.content_hash, status: out.status };
        },
        (state, failed) => {
          setSave(state);
          setError(failed ? (failed.cause instanceof ApiError ? failed.cause.message : "không kết nối được máy chủ") : null);
        },
        (cause) => cause instanceof ApiError && cause.status === 409,
        unfit,
      ),
  );
  const [cases, setCases] = useState<StudioCase[]>(queue.cases);
  const [past, setPast] = useState<StudioCase[][]>([]);
  const [future, setFuture] = useState<StudioCase[][]>([]);
  const typing = useRef({ field: "", at: 0 });

  // Saved by somebody else, or brought back by the approver: shown when nothing here is unsaved.
  useEffect(() => {
    fresh.current = doc;
    const before = queue.cases;
    if (!queue.accept(keptOf(doc))) return;
    const mine = own.current;
    own.current = false;
    setCases(queue.cases);
    setSave("saved");
    setError(null);
    setPast((p) => (mine ? [...p, before].slice(-HISTORY) : []));
    setFuture([]);
  }, [doc, queue]);

  // A pause in the typing, then saved; and whatever is left on the way out.
  useEffect(() => {
    if (!queue.dirty) return;
    const timer = setTimeout(() => void queue.flush(), SAVE_AFTER);
    return () => clearTimeout(timer);
  }, [cases, queue]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (queue.dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      void queue.flush();
    };
  }, [queue]);

  const show = (next: StudioCase[]) => {
    queue.show(next);
    setCases(next);
  };
  /** `field`: typing on in the same one is one step to take back. */
  const change = (next: StudioCase[], field = "") => {
    const before = queue.cases;
    if (next === before) return;
    const on = field !== "" && typing.current.field === field && Date.now() - typing.current.at < 1500;
    typing.current = { field, at: Date.now() };
    if (!on) setPast((p) => [...p, before].slice(-HISTORY));
    setFuture([]);
    show(next);
  };
  const travel = (from: StudioCase[][], setFrom: typeof setPast, setTo: typeof setPast) => {
    const to = from.at(-1);
    if (!to) return;
    const before = queue.cases;
    typing.current.field = "";
    setFrom(from.slice(0, -1));
    setTo((l) => [...l, before]);
    show(to);
  };
  return {
    cases,
    save,
    error,
    queue,
    /** The latest the server said of the set. */
    fresh,
    alone: async <T,>(call: () => Promise<T>) => {
      const out = await queue.alone(call);
      own.current = true;
      return out;
    },
    change,
    undo: doc.can_edit && past.length ? () => travel(past, setPast, setFuture) : undefined,
    redo: doc.can_edit && future.length ? () => travel(future, setFuture, setPast) : undefined,
  };
}

/** What the drawer asks of the editor before it sends, exports or leaves. */
export interface CaseEditor {
  /** Saves what is typed; false when something cannot be. */
  flush: () => Promise<boolean>;
  /** A remark typed and not sent. */
  remark: () => boolean;
  /** The content the server has, by its hash. */
  base: () => string;
  /** A change made on the server: no save runs meanwhile, and it can be undone here. */
  alone: <T>(call: () => Promise<T>) => Promise<T>;
  discard: () => void;
}

interface RowActs {
  patch: (id: number, over: Partial<StudioCase>, field?: string) => void;
  duplicate: (c: StudioCase) => void;
  reorder: (id: number, to: number, focus: string) => void;
  drop: (ids: number[]) => void;
  toggle: (id: number) => void;
  pick: (id: number) => void;
  review: (id: number, body: Record<string, unknown>) => Promise<boolean>;
  drag: (id: number | null) => void;
  dropAt: (at: number) => void;
}

export function StudioCases({
  doc,
  editor,
  onSaved,
}: {
  doc: DocDetail;
  editor: RefObject<CaseEditor | null>;
  onSaved: (doc: DocDetail) => void;
}) {
  const { cases, save, error, queue, fresh, alone, change: put, undo, redo } = useCases(doc, onSaved);
  const latest = () => queue.cases;
  const [filter, setFilter] = useState<CaseFilter>(NO_FILTER);
  const [order, setOrder] = useState<CaseOrder>("own");
  const [open, setOpen] = useState<number | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [drag, setDrag] = useState<number | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const list = useRef<HTMLUListElement>(null);
  /** Where to after the next render: in this row, or the list. */
  const focus = useRef<{ id: number | null; to: string } | null>(null);
  /** Remarks typed and not sent, by case. */
  const remarks = useRef(new Map<number, string>());
  const edit = doc.can_edit;
  const info = doc.case_info;
  const rules = useMemo(() => new Map(doc.rules.map((r) => [r.key, r])), [doc.rules]);
  const settled = useDeferredValue(cases);
  const stats = useMemo(() => statsOf(settled, doc.scope_rules), [settled, doc.scope_rules]);
  // While a case is open it stays, and where it is, even once it no longer fits the filter.
  const ids = cases.map((c) => c.id).join();
  const free = open === null;
  const seen = useMemo(
    () => {
      const fit = new Set(shownCases(cases, info, filter).map((c) => c.id));
      return ordered(cases.filter((c) => fit.has(c.id) || c.id === open), order).map((c) => c.id);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ids, filter, order, open, free && cases, free && info],
  );
  const shown = useMemo(() => {
    const by = new Map(cases.map((c) => [c.id, c]));
    return seen.flatMap((id) => by.get(id) ?? []);
  }, [cases, seen]);
  const full = cases.length >= doc.cases_max;
  const chosen = shown.filter((c) => picked.has(c.id));
  const arranged = order !== "own" || filtering(filter);
  const wrong = edit ? cases.find(unfit) : undefined;

  useEffect(() => {
    editor.current = {
      flush: () => queue.flush(),
      remark: () => [...remarks.current.values()].some((t) => t.trim()),
      base: () => queue.base,
      alone,
      discard: () => queue.discard(),
    };
    return () => {
      editor.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `alone` only reaches refs
  }, [editor, queue]);
  useEffect(() => {
    const at = focus.current;
    if (!at) return;
    focus.current = null;
    const row = at.id === null ? null : list.current?.querySelector<HTMLElement>(`[data-case="${at.id}"]`);
    const found = [...(row?.querySelectorAll<HTMLButtonElement>(at.to) ?? [])].find((e) => !e.disabled);
    (found ?? row?.querySelector<HTMLElement>(".studio-row-name") ?? list.current)?.focus();
  });

  const change = (next: StudioCase[], field?: string) => {
    setSaid(null);
    put(next, field);
  };
  const nextId = () => Math.max(doc.next_case_id, ...latest().map((c) => c.id + 1));
  const patch = (id: number, over: Partial<StudioCase>, field?: string) =>
    change(latest().map((c) => (c.id === id ? { ...c, ...over } : c)), field && `${id}.${field}`);
  const add = (made: StudioCase, after?: number) => {
    if (latest().length >= doc.cases_max) return setSaid(`Một bộ chứa tối đa ${doc.cases_max} ca. Tạo thêm bộ khác cho phần còn lại.`);
    change(inserted(latest(), made, after));
    if (filtering(filter)) setFilter(NO_FILTER);
    setOpen(made.id);
    focus.current = { id: made.id, to: "[data-title]" };
  };
  const addBlank = (refs: string[]) => add(blank(nextId(), refs), open ?? undefined);
  const duplicate = (c: StudioCase) => add({ ...c, id: nextId(), title: `${c.title} (bản sao)`.slice(0, 300), steps: c.steps.map((s) => ({ ...s })) }, c.id);
  const reorder = (id: number, to: number, on: string) => {
    const now = latest();
    const next = moved(now, now.findIndex((c) => c.id === id), to);
    if (next === now) return;
    focus.current = { id, to: on };
    change(next);
  };
  const drop = async (ids: number[]) => {
    const now = latest();
    if (ids.length >= now.length) return setSaid("Bộ test case cần giữ lại ít nhất một ca. Muốn bỏ cả bộ thì xoá tài liệu.");
    const names = now.filter((c) => ids.includes(c.id));
    const sure = await ask({
      title: ids.length === 1 ? `Bỏ TC-${ids[0]}?` : `Bỏ ${ids.length} test case?`,
      action: ids.length === 1 ? "Bỏ test case" : `Bỏ ${ids.length} test case`,
      strong: ids.length >= 10,
      body: (
        <>
          <ul className="small">
            {names.slice(0, 5).map((c) => (
              <li key={c.id}>
                TC-{c.id} {c.title}
              </li>
            ))}
          </ul>
          {names.length > 5 && <p className="small muted">và {names.length - 5} test case khác.</p>}
          <p className="small muted">Bấm Hoàn tác hoặc Ctrl+Z để lấy lại khi còn mở tài liệu này.</p>
        </>
      ),
    });
    if (!sure) return;
    const at = shown.findIndex((c) => ids.includes(c.id));
    const rest = shown.filter((c) => !ids.includes(c.id));
    focus.current = { id: (rest[at] ?? rest.at(-1))?.id ?? null, to: ".studio-row-name" };
    change(latest().filter((c) => !ids.includes(c.id)));
    setPicked(new Set());
    setOpen((o) => (o !== null && ids.includes(o) ? null : o));
    setSaid(ids.length === 1 ? `Đã bỏ TC-${ids[0]}.` : `Đã bỏ ${ids.length} ca.`);
  };
  const review = async (id: number, body: Record<string, unknown>): Promise<boolean> => {
    setProblem(null);
    const dirty = queue.dirty;
    if (!(await queue.flush()) && latest().some((c) => c.id === id && unfit(c))) {
      setProblem(`Lưu TC-${id} trước rồi mới nhận xét được.`);
      return false;
    }
    try {
      // Of what the reader saw; their own change of it has just been saved.
      const digest = (body.verdict && dirty ? fresh.current : doc).case_info[id]?.digest;
      onSaved(await queue.alone(() => api.post<DocDetail>(`/docstudio/docs/${doc.id}/cases/${id}/review`, { ...body, digest })));
      return true;
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Không kết nối được máy chủ.");
      return false;
    }
  };

  const reviewing = ["draft", "review", "returned"].includes(doc.status);
  // The same object for every render, so that typing in one case draws that row alone.
  const acts: RowActs = {
    patch,
    duplicate,
    reorder,
    drop: (which) => void drop(which),
    toggle: (id) => setOpen(open === id ? null : id),
    pick: (id) => {
      const next = new Set(picked);
      if (!next.delete(id)) next.add(id);
      setPicked(next);
    },
    review,
    drag: setDrag,
    dropAt: (at) => {
      if (drag !== null) reorder(drag, at, ".studio-row-name");
      setDrag(null);
    },
  };
  const now = useRef(acts);
  now.current = acts;
  const act = useMemo<RowActs>(
    () => ({
      patch: (...a) => now.current.patch(...a),
      duplicate: (...a) => now.current.duplicate(...a),
      reorder: (...a) => now.current.reorder(...a),
      drop: (...a) => now.current.drop(...a),
      toggle: (...a) => now.current.toggle(...a),
      pick: (...a) => now.current.pick(...a),
      review: (...a) => now.current.review(...a),
      drag: (...a) => now.current.drag(...a),
      dropAt: (...a) => now.current.dropAt(...a),
    }),
    [],
  );

  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    const from = e.target as HTMLElement;
    const inField = from.matches("input:not([type=checkbox]), textarea, select");
    const id = Number(from.closest<HTMLElement>("[data-case]")?.dataset.case) || null;
    const mod = (e.ctrlKey || e.metaKey) && !from.closest(".studio-case-review");
    const key = e.key.toLowerCase();
    if (e.repeat && mod) return e.preventDefault();
    if (mod && key === "z" && !inField) {
      e.preventDefault();
      (e.shiftKey ? redo : undo)?.();
    } else if (mod && key === "d" && id && edit) {
      e.preventDefault();
      const c = latest().find((x) => x.id === id);
      if (c) duplicate(c);
    } else if (mod && key === "enter" && id && edit) {
      e.preventDefault();
      const c = latest().find((x) => x.id === id);
      if (!c || c.steps.length >= STEPS_MAX) return;
      const at = Number(from.closest<HTMLElement>("[data-step]")?.dataset.step ?? c.steps.length - 1);
      setOpen(id);
      patch(id, { steps: [...c.steps.slice(0, at + 1), { action: "", expected: "" }, ...c.steps.slice(at + 1)] });
      requestAnimationFrame(() => list.current?.querySelector<HTMLElement>(`[data-case="${id}"] [data-step="${at + 1}"] textarea`)?.focus());
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !inField && !mod && id) {
      e.preventDefault();
      const at = shown.findIndex((c) => c.id === id);
      const to = at + (e.key === "ArrowDown" ? 1 : -1);
      if (e.altKey && edit && !arranged) reorder(id, to, ".studio-row-name");
      else if (shown[to]) list.current?.querySelector<HTMLElement>(`[data-case="${shown[to].id}"] .studio-row-name`)?.focus();
    }
  }

  const flag = (value: CaseFilter["flag"], label: string, n: number) =>
    n > 0 || filter.flag === value ? (
      <button type="button" className={`fchip${filter.flag === value ? " active" : ""}`} aria-pressed={filter.flag === value} onClick={() => setFilter({ ...filter, flag: filter.flag === value ? "" : value })}>
        {label} <span className="n">{n}</span>
      </button>
    ) : null;
  const says = (names: Record<string, string>, counts: Record<string, number>) =>
    Object.keys(names)
      .filter((k) => counts[k])
      .map((k) => `${names[k]} ${counts[k]}`)
      .join(" · ");

  return (
    <div className="stack" onKeyDown={onKey}>
      <div className="studio-case-stats">
        <div>
          <strong>{cases.length} test case</strong>
          <span className="small muted">{says(CATEGORY, stats.category)}</span>
        </div>
        <div>
          <strong>Ưu tiên</strong>
          <span className="small muted">{says(PRIORITY, stats.priority)}</span>
        </div>
        {doc.scope_rules.length > 0 && (
          <div>
            <strong>
              {Math.round((stats.covered / doc.scope_rules.length) * 100)}% quy tắc có test case
            </strong>
            <span className="small muted">
              {stats.covered} / {doc.scope_rules.length} quy tắc
            </span>
          </div>
        )}
      </div>
      {stats.left.length > 0 && (
        <details>
          <summary className="small">{stats.left.length} quy tắc chưa có test case</summary>
          <ul className="studio-rows">
            {stats.left.map((k) => (
              <li key={k} className="studio-row">
                <span className="studio-row-main small">
                  <strong>{rules.get(k)?.code}</strong> {rules.get(k)?.title}
                </span>
                {edit && (
                  <button type="button" className="ghost sm" onClick={() => addBlank([k])}>
                    Thêm test case
                  </button>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="toolbar">
        <input type="search" value={filter.text} placeholder="Tìm trong test case" aria-label="Tìm trong test case" onChange={(e) => setFilter({ ...filter, text: e.target.value })} />
        <select aria-label="Lọc theo loại" value={filter.category} onChange={(e) => setFilter({ ...filter, category: e.target.value })}>
          <option value="">Mọi loại</option>
          {Object.entries(CATEGORY).map(([v, t]) => (
            <option key={v} value={v}>
              {t}
            </option>
          ))}
        </select>
        <select aria-label="Lọc theo ưu tiên" value={filter.priority} onChange={(e) => setFilter({ ...filter, priority: e.target.value })}>
          <option value="">Mọi ưu tiên</option>
          {Object.entries(PRIORITY).map(([v, t]) => (
            <option key={v} value={v}>
              {t}
            </option>
          ))}
        </select>
        <select aria-label="Lọc theo quy tắc" className="studio-case-rule" value={filter.rule} onChange={(e) => setFilter({ ...filter, rule: e.target.value })}>
          <option value="">Mọi quy tắc</option>
          {doc.rules.map((r) => (
            <option key={r.key} value={r.key}>
              {r.code ? `${r.code} · ${r.title}` : r.title}
            </option>
          ))}
        </select>
        <select aria-label="Sắp xếp" value={order} onChange={(e) => setOrder(e.target.value as CaseOrder)}>
          <option value="own">Thứ tự của bộ</option>
          <option value="priority">Theo ưu tiên</option>
          <option value="category">Theo loại</option>
        </select>
        <div className="filter-chips">
          {flag("questions", "Câu hỏi mở", stats.questions)}
          {flag("incomplete", "Thiếu bước / kết quả", stats.incomplete)}
          {flag("fix", "Cần xử lý", cases.filter((c) => toFix(info[c.id])).length)}
          {flag("edited", "Đã sửa tay", cases.filter((c) => info[c.id]?.edited || info[c.id]?.added).length)}
        </div>
        {filtering(filter) && (
          <button type="button" className="ghost sm" onClick={() => setFilter(NO_FILTER)}>
            Bỏ lọc
          </button>
        )}
      </div>
      {edit && (
        <div className="toolbar studio-case-bar">
          <button type="button" className="sm" disabled={full} title={full ? `Một bộ chứa tối đa ${doc.cases_max} test case` : undefined} onClick={() => addBlank(filter.rule ? [filter.rule] : (cases.find((c) => c.id === open)?.refs.slice(0, 1) ?? stats.left.slice(0, 1)))}>
            <Icon name="plus" size={14} /> Thêm test case
          </button>
          <button type="button" className="ghost sm" disabled={!undo} title="Ctrl+Z" onClick={undo}>
            Hoàn tác
          </button>
          <button type="button" className="ghost sm" disabled={!redo} title="Ctrl+Shift+Z" onClick={redo}>
            Làm lại
          </button>
          {chosen.length > 0 && (
            <>
              <strong className="small">{chosen.length} đã chọn</strong>
              {(
                [
                  ["category", "Đổi loại", CATEGORY],
                  ["priority", "Đổi ưu tiên", PRIORITY],
                ] as const
              ).map(([field, label, names]) => (
                <select
                  key={field}
                  aria-label={`${label} của các test case đã chọn`}
                  value=""
                  onChange={(e) => {
                    const ids = new Set(chosen.map((c) => c.id));
                    change(latest().map((c) => (ids.has(c.id) ? { ...c, [field]: e.target.value } : c)));
                    setSaid(`Đã đổi ${ids.size} ca.`);
                  }}
                >
                  <option value="" disabled>
                    {label}
                  </option>
                  {Object.entries(names).map(([v, t]) => (
                    <option key={v} value={v}>
                      {t}
                    </option>
                  ))}
                </select>
              ))}
              <IconButton icon="remove" tone="danger" label={`Bỏ ${chosen.length} test case đã chọn`} onClick={() => void drop(chosen.map((c) => c.id))} />
              <button type="button" className="ghost sm" onClick={() => setPicked(new Set())}>
                Bỏ chọn
              </button>
            </>
          )}
          <span className="spacer" />
          <span className="small muted" role="status">
            {wrong && save !== "refused" && save !== "failed"
              ? `TC-${wrong.id} chưa lưu: ${unfit(wrong)}`
              : { saved: "Đã lưu", waiting: "Chưa lưu…", saving: "Đang lưu…", partial: "Chưa lưu…", refused: "Đã ngừng lưu", failed: "Lưu lỗi" }[save]}
          </span>
        </div>
      )}
      {error && (
        <Alert tone="error">
          {save === "refused" ? `Không lưu được: ${error}. Các thay đổi chưa lưu vẫn hiện ở đây: chép lại phần cần giữ rồi mở lại tài liệu.` : `Không lưu được: ${error}.`}{" "}
          {save === "failed" && (
            <button type="button" className="sm" onClick={() => void queue.flush()}>
              Lưu lại
            </button>
          )}
        </Alert>
      )}
      {problem && (
        <Alert tone="error" onClose={() => setProblem(null)}>
          {problem}
        </Alert>
      )}
      {said && (
        <Alert tone="success" onClose={() => setSaid(null)}>
          {said}{" "}
          {undo && (
            <button
              type="button"
              className="ghost sm"
              onClick={() => {
                undo();
                setSaid(null);
              }}
            >
              Hoàn tác
            </button>
          )}
        </Alert>
      )}
      {shown.length === 0 ? (
        <EmptyState icon="search" title="Không có test case nào khớp bộ lọc">
          Bấm Bỏ lọc để xem cả bộ.
        </EmptyState>
      ) : (
        <ul className="studio-rows studio-list" ref={list} tabIndex={-1}>
          {shown.map((c) => {
            const at = cases.indexOf(c);
            return (
              <CaseRow
                key={c.id}
                c={c}
                at={at}
                last={at === cases.length - 1}
                info={info[c.id]}
                rules={doc.rules}
                known={rules}
                open={open === c.id}
                picked={picked.has(c.id)}
                dragged={drag === c.id}
                dragging={drag !== null}
                edit={edit}
                full={full}
                arranged={arranged}
                judge={reviewing && doc.can_judge}
                talk={reviewing && doc.can_comment}
                remarks={remarks.current}
                act={act}
              />
            );
          })}
        </ul>
      )}
    </div>
  );
}

const CaseRow = memo(function CaseRow({
  c,
  at,
  last,
  info,
  rules,
  known,
  open,
  picked,
  dragged,
  dragging,
  edit,
  full,
  arranged,
  judge,
  talk,
  remarks,
  act,
}: {
  c: StudioCase;
  at: number;
  last: boolean;
  info?: CaseInfo;
  rules: CaseRule[];
  known: Map<string, CaseRule>;
  open: boolean;
  picked: boolean;
  dragged: boolean;
  dragging: boolean;
  edit: boolean;
  full: boolean;
  arranged: boolean;
  judge: boolean;
  talk: boolean;
  remarks: Map<number, string>;
  act: RowActs;
}) {
  return (
    <li
      data-case={c.id}
      className={`studio-row studio-case${picked ? " picked" : ""}${dragged ? " dragged" : ""}`}
      onDragOver={(e) => dragging && e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        act.dropAt(at);
      }}
    >
      {edit && <input type="checkbox" aria-label={`Chọn TC-${c.id}`} checked={picked} onChange={() => act.pick(c.id)} />}
      <div className="studio-row-main">
        <CaseHead c={c} info={info} rules={known} open={open} onToggle={() => act.toggle(c.id)} />
        {open && (
          <>
            {edit ? <CaseForm c={c} rules={rules} known={known} onPatch={(over, field) => act.patch(c.id, over, field)} /> : <CaseText c={c} />}
            <CaseReview c={c} info={info} judge={judge} talk={talk} remarks={remarks} onReview={(body) => act.review(c.id, body)} />
          </>
        )}
      </div>
      {edit && (
        <div className="studio-row-actions">
          {!arranged && (
            <>
              <span
                className="icon-btn studio-grip"
                draggable
                aria-hidden="true"
                title="Kéo để đổi thứ tự"
                onDragStart={(e) => {
                  e.dataTransfer.effectAllowed = "move";
                  e.dataTransfer.setData("text/plain", String(c.id));
                  act.drag(c.id);
                }}
                onDragEnd={() => act.drag(null)}
              >
                ⠿
              </span>
              <IconButton data-up icon="chevronUp" label={`Đưa TC-${c.id} lên (Alt+↑)`} disabled={at === 0} onClick={() => act.reorder(c.id, at - 1, "[data-up]")} />
              <IconButton data-down icon="chevronDown" label={`Đưa TC-${c.id} xuống (Alt+↓)`} disabled={last} onClick={() => act.reorder(c.id, at + 1, "[data-down]")} />
            </>
          )}
          <IconButton icon="copy" label={`Nhân bản TC-${c.id} (Ctrl+D)`} disabled={full} onClick={() => act.duplicate(c)} />
          <IconButton icon="remove" tone="danger" label={`Bỏ TC-${c.id}`} onClick={() => act.drop([c.id])} />
        </div>
      )}
    </li>
  );
});

function CaseHead({ c, info, rules, open, onToggle }: { c: StudioCase; info?: CaseInfo; rules: Map<string, CaseRule>; open: boolean; onToggle: () => void }) {
  const asks = questionsOf(c).length;
  const left = openNotes(info);
  return (
    <>
      <button type="button" className="studio-row-name" aria-expanded={open} onClick={onToggle}>
        <span className="mono small muted">TC-{c.id}</span> {c.title || <em className="muted">Chưa có tiêu đề</em>}
      </button>
      <div className="studio-case-marks small">
        <span className="muted">
          {CATEGORY[c.category] ?? c.category} · {PRIORITY[c.priority] ?? c.priority} · {stepsOf(c).length} bước
        </span>
        {c.refs.map((k) => (
          <Pill key={k} title={rules.get(k)?.title ?? "Không còn trong kho"} tone={rules.has(k) ? undefined : "warn"}>
            {nameOf(rules.get(k)) || k.split("/").pop()}
          </Pill>
        ))}
        {incomplete(c) && <Pill tone="warn">Thiếu bước / kết quả</Pill>}
        {asks > 0 && <Pill tone="warn">{asks} câu hỏi mở</Pill>}
        {info?.verdict && <Pill tone={info.again ? "info" : VERDICT[info.verdict].tone}>{info.again ? "Đã sửa, cần xem lại" : VERDICT[info.verdict].text}</Pill>}
        {left > 0 && <Pill tone="bad">{left} nhận xét chưa xử lý</Pill>}
        {info?.added ? <Pill>Thêm tay</Pill> : info?.edited ? <Pill>Đã sửa tay</Pill> : null}
      </div>
    </>
  );
}

function CaseText({ c }: { c: StudioCase }) {
  return (
    <div className="stack small studio-case-text">
      {c.preconditions && (
        <div>
          <strong>Tiền điều kiện:</strong> {c.preconditions}
        </div>
      )}
      {c.test_data && (
        <div>
          <strong>Dữ liệu test:</strong> {c.test_data}
        </div>
      )}
      <ol>
        {c.steps.map((s, i) => (
          <li key={i}>
            {s.action}
            {s.expected && <div className="muted">→ {s.expected}</div>}
          </li>
        ))}
      </ol>
    </div>
  );
}

function CaseForm({ c, rules, known, onPatch }: { c: StudioCase; rules: CaseRule[]; known: Map<string, CaseRule>; onPatch: (over: Partial<StudioCase>, field?: string) => void }) {
  const steps = (next: TestStep[], field?: string) => onPatch({ steps: next }, field);
  const asks = questionsOf(c);
  const form = useRef<HTMLDivElement>(null);
  return (
    <div className="stack studio-case-form studio-list" ref={form} tabIndex={-1}>
      <label>
        Tiêu đề
        <input data-title value={c.title} maxLength={300} onChange={(e) => onPatch({ title: e.target.value }, "title")} />
      </label>
      <div className="studio-case-pair">
        <label>
          Loại
          <select value={c.category} onChange={(e) => onPatch({ category: e.target.value })}>
            {Object.entries(CATEGORY).map(([v, t]) => (
              <option key={v} value={v}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label>
          Ưu tiên
          <select value={c.priority} onChange={(e) => onPatch({ priority: e.target.value })}>
            {Object.entries(PRIORITY).map(([v, t]) => (
              <option key={v} value={v}>
                {t}
              </option>
            ))}
          </select>
        </label>
      </div>
      <RulePicker refs={c.refs} rules={rules} known={known} onChange={(refs) => onPatch({ refs })} />
      <div className="studio-case-pair">
        <label>
          Tiền điều kiện
          <textarea rows={2} value={c.preconditions} maxLength={4000} onChange={(e) => onPatch({ preconditions: e.target.value }, "preconditions")} />
        </label>
        <label>
          Dữ liệu test
          <textarea rows={2} value={c.test_data} maxLength={4000} onChange={(e) => onPatch({ test_data: e.target.value }, "test_data")} />
        </label>
      </div>
      <div role="group" aria-label="Các bước" className="stack">
        {c.steps.map((s, i) => (
          <div key={i} data-step={i} className="studio-step">
            <span className="mono small muted">{i + 1}</span>
            <textarea rows={2} value={s.action} maxLength={2000} placeholder="Bước thực hiện" aria-label={`Bước ${i + 1}`} onChange={(e) => steps(c.steps.map((x, n) => (n === i ? { ...x, action: e.target.value } : x)), `a${i}`)} />
            <textarea rows={2} value={s.expected} maxLength={2000} placeholder="Kết quả mong đợi" aria-label={`Kết quả mong đợi của bước ${i + 1}`} onChange={(e) => steps(c.steps.map((x, n) => (n === i ? { ...x, expected: e.target.value } : x)), `e${i}`)} />
            <div className="studio-row-actions">
              <IconButton icon="chevronUp" label={`Đưa bước ${i + 1} lên`} disabled={i === 0} onClick={() => steps(moved(c.steps, i, i - 1))} />
              <IconButton icon="chevronDown" label={`Đưa bước ${i + 1} xuống`} disabled={i === c.steps.length - 1} onClick={() => steps(moved(c.steps, i, i + 1))} />
              <IconButton icon="remove" tone="danger" label={`Bỏ bước ${i + 1}`} onClick={() => {
                  steps(c.steps.filter((_, n) => n !== i));
                  form.current?.focus(); // the button goes with its row; the shortcuts stay
                }} />
            </div>
          </div>
        ))}
        <div>
          <button type="button" className="ghost sm" title="Ctrl+Enter" disabled={c.steps.length >= STEPS_MAX} onClick={() => steps([...c.steps, { action: "", expected: "" }])}>
            <Icon name="plus" size={14} /> Thêm bước
          </button>
        </div>
      </div>
      {asks.map((q, i) => (
        // Not its place among the others: answering one leaves what is typed for the next.
        <Answer key={`${q.field}.${q.text}.${asks.slice(i).filter((x) => x.field === q.field && x.text === q.text).length}`} label={`${q.where}: ${q.text}`} onAnswer={(text) => onPatch(answered(c, q, text))} />
      ))}
    </div>
  );
}

function Answer({ label, onAnswer }: { label: string; onAnswer: (text: string) => void }) {
  const [text, setText] = useState("");
  return (
    <form
      className="studio-answer"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) onAnswer(text);
      }}
    >
      <label className="small">
        Cần bổ sung · {label}
        <input value={text} maxLength={1000} placeholder="Câu trả lời điền vào đúng chỗ này" onChange={(e) => setText(e.target.value)} />
      </label>
      <button type="submit" className="sm" disabled={!text.trim()}>
        Điền
      </button>
    </form>
  );
}

function RulePicker({ refs, rules, known, onChange }: { refs: string[]; rules: CaseRule[]; known: Map<string, CaseRule>; onChange: (refs: string[]) => void }) {
  const [text, setText] = useState("");
  const id = useId();
  const wanted = text.trim().toLowerCase();
  const found = wanted ? rules.filter((r) => !refs.includes(r.key) && `${r.code ?? ""} ${r.title} ${r.place ?? ""}`.toLowerCase().includes(wanted)).slice(0, 8) : [];
  const field = useRef<HTMLInputElement>(null);
  const full = refs.length >= REFS_MAX;
  const link = (next: string[]) => {
    onChange(next);
    field.current?.focus();
  };
  const take = (key: string) => {
    link([...refs, key]);
    setText("");
  };
  return (
    <div className="studio-picker">
      <label htmlFor={id}>Quy tắc / AC được kiểm</label>
      <div className="studio-case-marks">
        {refs.map((k) => (
          <span key={k} className="pill">
            {nameOf(known.get(k)) || k.split("/").pop()}
            <button type="button" className="studio-unlink" aria-label={`Bỏ liên kết ${nameOf(known.get(k)) || k}`} onClick={() => link(refs.filter((r) => r !== k))}>
              ×
            </button>
          </span>
        ))}
        {refs.length === 0 && <span className="small studio-wrong">Chưa gắn quy tắc nào</span>}
      </div>
      <input
        ref={field}
        id={id}
        value={text}
        readOnly={full}
        placeholder={full ? `Tối đa ${REFS_MAX} quy tắc một test case` : "Tìm theo mã hoặc tên để gắn thêm"}
        autoComplete="off"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape" && text) {
            e.stopPropagation(); // closes the results, not the document
            setText("");
          }
          if (e.key === "Enter" && !e.ctrlKey && !e.metaKey && found[0]) {
            e.preventDefault();
            take(found[0].key);
          }
        }}
      />
      {wanted && (
        <ul className="studio-found">
          {found.map((r) => (
            <li key={r.key}>
              <button type="button" className="ghost sm" onClick={() => take(r.key)}>
                <strong>{r.code}</strong> {r.title} {r.place && <span className="muted">· {r.place}</span>}
              </button>
            </li>
          ))}
          {found.length === 0 && <li className="small muted">Không có quy tắc nào khớp trong phạm vi của bộ.</li>}
        </ul>
      )}
    </div>
  );
}

function CaseReview({
  c,
  info,
  judge,
  talk,
  remarks,
  onReview,
}: {
  c: StudioCase;
  info?: CaseInfo;
  judge: boolean;
  talk: boolean;
  remarks: Map<number, string>;
  onReview: (body: Record<string, unknown>) => Promise<boolean>;
}) {
  const [note, setNote] = useState(remarks.get(c.id) ?? "");
  const [step, setStep] = useState("");
  const [busy, setBusy] = useState(false);
  const write = (text: string) => {
    setNote(text);
    if (text) remarks.set(c.id, text);
    else remarks.delete(c.id);
  };
  const send = async (body: Record<string, unknown>) => {
    setBusy(true);
    const ok = await onReview(body);
    setBusy(false);
    return ok;
  };
  if (!info?.notes.length && !judge && !talk) return null;
  return (
    <section className="stack studio-case-review" aria-label={`Rà soát TC-${c.id}`}>
      {judge && (
        <div className="toolbar">
          <span className="small">Rà soát test case này</span>
          {(Object.keys(VERDICT) as (keyof typeof VERDICT)[]).map((v) => {
            const on = info?.verdict === v && !info.again;
            return (
              <button key={v} type="button" className={`fchip${on ? " active" : ""}`} aria-pressed={on} disabled={busy} onClick={() => void send({ verdict: on ? "" : v })}>
                {VERDICT[v].text}
              </button>
            );
          })}
        </div>
      )}
      {info?.notes.map((n) => (
        <div key={n.id} className="small studio-case-note">
          <div>
            <strong>{n.by ?? "—"}</strong>{" "}
            <span className="muted">
              {dateTime(n.at)}
              {n.step ? ` · bước ${n.step}` : ""}
            </span>
            <div className={n.done ? "muted" : undefined}>{n.text}</div>
          </div>
          {talk ? (
            <button type="button" className="ghost sm" disabled={busy} onClick={() => void send({ note_id: n.id, done: !n.done })}>
              {n.done ? "Mở lại" : "Đánh dấu đã xử lý"}
            </button>
          ) : (
            n.done && <Pill tone="good">Đã xử lý</Pill>
          )}
        </div>
      ))}
      {talk && (
        <form
          className="toolbar"
          onSubmit={async (e) => {
            e.preventDefault();
            if (note.trim() && (await send({ note: note.trim(), step: step ? Number(step) : null }))) write("");
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              e.currentTarget.requestSubmit();
            }
          }}
        >
          <select aria-label="Nhận xét về" value={step} onChange={(e) => setStep(e.target.value)}>
            <option value="">Cả test case</option>
            {stepsOf(c).map((_, i) => (
              <option key={i} value={i + 1}>
                Bước {i + 1}
              </option>
            ))}
          </select>
          <input value={note} readOnly={busy} maxLength={2000} placeholder="Nhận xét về test case này" aria-label="Nhận xét về test case này" onChange={(e) => write(e.target.value)} />
          <button type="submit" className="sm" disabled={busy || !note.trim()}>
            Gửi
          </button>
        </form>
      )}
    </section>
  );
}
