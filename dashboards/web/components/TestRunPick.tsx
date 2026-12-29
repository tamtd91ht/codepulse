"use client";

/* Test run pieces of docs/specs/30b §12: choosing the cases of a run by ticking them (tree with
 * three-state ticks on the left, the cases on the right), the ring of results, and the small
 * dialogs for a result that needs a comment and for running a run again. */

import { memo, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { useSWRConfig } from "swr";
import useSWRInfinite, { unstable_serialize } from "swr/infinite";

import { Modal } from "@/components/CriteriaParts";
import { Icon } from "@/components/icons";
import { Alert, Loading } from "@/components/ui";
import { type ApiError, api, useApi } from "@/lib/api";
import type { TcTree } from "@/lib/testboard";
import { CASE_TYPES, type CaseList, PRIORITIES, PRIORITY_LABEL, STATUS_LABEL, type TestCase, TYPE_LABEL } from "@/lib/testcases";
import { type PickNode, type Tick, arcs, casesOf, estimateOf, progressPct, rerunStatuses, setAll, tick } from "@/lib/testpick";
import { type Counts, type ResultStatus, type RunOut, type StatusDef, durationText, errorText, passedPct, statusClass, statusName } from "@/lib/testruns";

const PAGE = 500;
const PAGES_MAX = 10; // a run holds 5,000 tests at most
const SHOWN_MAX = 300;

function TickBox({ state, label, onChange, disabled }: { state: Tick; label: string; onChange: (on: boolean) => void; disabled?: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = state === "some";
  }, [state]);
  return (
    <input
      ref={ref}
      type="checkbox"
      aria-label={label}
      checked={state === "all"}
      disabled={disabled}
      onChange={(e) => onChange(e.target.checked)}
    />
  );
}

/** Tick cases one by one, by section or by suite. The cases ticked are the run's: nothing is
 *  taken "by filter" later. `exclude`: cases already in the run (shown ticked and locked). */
export const CasePicker = memo(function CasePicker({
  projectId,
  picked,
  onChange,
  exclude,
  initial,
}: {
  projectId: number;
  picked: ReadonlySet<number>;
  onChange: (next: Set<number>) => void;
  exclude?: ReadonlySet<number>;
  /** The suite / section the picker was opened for: shown, and ticked once its cases are in. */
  initial?: PickNode;
}) {
  const [anyStatus, setAnyStatus] = useState(false);
  const [node, setNode] = useState<PickNode | null>(initial ?? null);
  // Read anew each time the picker opens: a case approved or archived since is seen.
  const [opened] = useState(() => Date.now());
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim().toLowerCase());
  const [priority, setPriority] = useState("");
  const [type, setType] = useState("");
  const tree = useApi<TcTree>(`/testcases/tree?business_project_id=${projectId}`);
  const base = `/testcases?business_project_id=${projectId}&limit=${PAGE}&sort=section${anyStatus ? "" : "&status=approved"}&_=${opened}`;
  const pages = useSWRInfinite<CaseList, ApiError>(
    (index) => (index >= PAGES_MAX ? null : `${base}&offset=${index * PAGE}`),
    (path: string) => api.get<CaseList>(path),
    { parallel: true, revalidateFirstPage: false, revalidateOnFocus: false, keepPreviousData: true, shouldRetryOnError: (e: ApiError) => !e.status || e.status >= 500 },
  );
  const { data, size, setSize, isValidating, error } = pages;
  // The lists read for this opening are dropped when it closes (each opening reads anew).
  const { cache } = useSWRConfig();
  useEffect(
    () => () => {
      for (const status of ["", "&status=approved"]) {
        const root = `/testcases?business_project_id=${projectId}&limit=${PAGE}&sort=section${status}&_=${opened}`;
        cache.delete(unstable_serialize(() => `${root}&offset=0`));
        for (let i = 0; i < PAGES_MAX; i += 1) cache.delete(`${root}&offset=${i * PAGE}`);
      }
    },
    [cache, projectId, opened],
  );
  // The first page says how many there are; the rest are asked for together.
  const total = data?.[0]?.total ?? 0;
  const wanted = Math.max(1, Math.min(PAGES_MAX, Math.ceil(total / PAGE)));
  useEffect(() => {
    // Not while the list is changing: `total` would be that of the list before.
    if (data && !isValidating && size !== wanted) void setSize(wanted);
  }, [data, isValidating, size, wanted, setSize]);
  // Until every page is in, a tick on a suite would take only part of it: ticks wait.
  const loading = !data || isValidating || data.length < wanted;
  const cases = useMemo(() => {
    const seen = new Set<number>();
    const out: TestCase[] = [];
    for (const page of data ?? [])
      for (const c of page.items) {
        if (seen.has(c.id) || c.status === "obsolete") continue;
        seen.add(c.id);
        out.push(c);
      }
    return out;
  }, [data]);
  const cut = total > PAGE * PAGES_MAX;
  const free = useMemo(() => (exclude?.size ? cases.filter((c) => !exclude.has(c.id)) : cases), [cases, exclude]);
  const sectionsOf = useMemo(() => new Map((tree.data?.suites ?? []).map((s) => [s.id, s.sections])), [tree.data]);
  // The ids under every node, worked out once per list (not per node per render).
  const under = useMemo(() => {
    const bySuite = new Map<number, number[]>();
    const bySection = new Map<number, number[]>();
    const into = (map: Map<number, number[]>, key: number, id: number) => {
      const list = map.get(key);
      if (list) list.push(id);
      else map.set(key, [id]);
    };
    for (const c of free) {
      into(bySuite, c.suite_id, c.id);
      if (c.section_id != null) into(bySection, c.section_id, c.id);
    }
    for (const s of tree.data?.suites ?? []) {
      // Deepest first: a section hands its cases up to its parent.
      for (const sec of [...s.sections].sort((a, b) => b.depth - a.depth)) {
        const own = bySection.get(sec.id) ?? [];
        if (sec.parent_id != null && own.length) bySection.set(sec.parent_id, [...(bySection.get(sec.parent_id) ?? []), ...own]);
      }
    }
    return { bySuite, bySection };
  }, [free, tree.data]);
  const idsOf = (n: PickNode) => (n.section == null ? under.bySuite.get(n.suite) : under.bySection.get(n.section)) ?? [];
  // Opened for a suite / section: its cases are ticked once, when all of them are listed.
  const seeded = useRef(!initial);
  useEffect(() => {
    if (seeded.current || loading || !tree.data) return;
    seeded.current = true;
    const ids = idsOf(initial!);
    if (ids.length) onChange(setAll(picked, ids, true));
  });
  // A tick on a case no longer listed (the "chưa duyệt" box cleared) does not stay unseen.
  useEffect(() => {
    if (loading || !picked.size) return;
    const listed = new Set(cases.map((c) => c.id));
    if ([...picked].some((id) => !listed.has(id))) onChange(new Set([...picked].filter((id) => listed.has(id))));
  }, [loading, cases, picked, onChange]);
  const inNode = useMemo(() => casesOf(cases, node, node ? (sectionsOf.get(node.suite) ?? []) : []), [cases, node, sectionsOf]);
  const shown = useMemo(
    () => inNode.filter((c) => (!priority || c.priority === priority) && (!type || c.type === type) && (!q || `${c.key ?? ""} ${c.title} ${c.section ?? ""}`.toLowerCase().includes(q))),
    [inNode, priority, type, q],
  );
  const shownFree = shown.filter((c) => !exclude?.has(c.id)).map((c) => c.id);
  const est = estimateOf(cases, picked);
  const isNode = (n: PickNode) => node?.suite === n.suite && (node.section ?? null) === (n.section ?? null);

  if (tree.error || error)
    return (
      <Alert tone="error">
        Không tải được danh sách testcase: {(tree.error ?? error)?.message}{" "}
        <button type="button" className="link" onClick={() => (void tree.mutate(), void pages.mutate())}>
          Thử lại
        </button>
      </Alert>
    );
  if (!tree.data || !data) return <Loading rows={6} />;
  const wait = loading;

  return (
    <div className="trp">
      <div className="trp-cols">
        <div className="trp-tree" role="group" aria-label="Bộ testcase và section">
          <button type="button" className={`trp-node${node === null ? " on" : ""}`} aria-pressed={node === null} onClick={() => setNode(null)}>
            Tất cả bộ <span className="muted">({free.length})</span>
          </button>
          {tree.data.suites
            .filter((s) => !s.archived)
            .map((s) => {
              const ids = idsOf({ suite: s.id });
              return (
                <div key={s.id}>
                  <div className="trp-row">
                    <TickBox state={tick(ids, picked)} label={`Chọn cả bộ ${s.name}`} disabled={wait || !ids.length} onChange={(on) => onChange(setAll(picked, ids, on))} />
                    <button type="button" className={`trp-node strong${isNode({ suite: s.id }) ? " on" : ""}`} aria-pressed={isNode({ suite: s.id })} onClick={() => setNode({ suite: s.id })}>
                      <Icon name="folder" size={13} /> <span className="trp-name">{s.name}</span> <span className="muted">({ids.length})</span>
                    </button>
                  </div>
                  {s.sections.map((sec) => {
                    const here = { suite: s.id, section: sec.id };
                    const secIds = idsOf(here);
                    return (
                      <div key={sec.id} className="trp-row" style={{ paddingLeft: `${(sec.depth + 1) * 16}px` }}>
                        <TickBox state={tick(secIds, picked)} label={`Chọn section ${sec.path}`} disabled={wait || !secIds.length} onChange={(on) => onChange(setAll(picked, secIds, on))} />
                        <button type="button" className={`trp-node${isNode(here) ? " on" : ""}`} aria-pressed={isNode(here)} onClick={() => setNode(here)} title={sec.path}>
                          <span className="trp-name">{sec.name}</span> <span className="muted">({secIds.length})</span>
                        </button>
                      </div>
                    );
                  })}
                </div>
              );
            })}
        </div>
        <div className="trp-list">
          <div className="trp-filters">
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Tìm tên, mã C…" aria-label="Tìm testcase" />
            <select value={priority} onChange={(e) => setPriority(e.target.value)} aria-label="Ưu tiên">
              <option value="">Mọi ưu tiên</option>
              {PRIORITIES.map((p) => (
                <option key={p} value={p}>
                  {PRIORITY_LABEL[p]}
                </option>
              ))}
            </select>
            <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Type">
              <option value="">Mọi type</option>
              {CASE_TYPES.map((t) => (
                <option key={t} value={t}>
                  {TYPE_LABEL[t]}
                </option>
              ))}
            </select>
            <label className="tr-inline small">
              <input type="checkbox" checked={anyStatus} onChange={(e) => setAnyStatus(e.target.checked)} /> Cả ca chưa duyệt
            </label>
          </div>
          {loading && <p className="small muted">Đang tải testcase… ({cases.length}). Ô tick theo bộ / section dùng được khi tải xong.</p>}
          {cut && <Alert tone="info">Dự án có {total} testcase: chỉ {PAGE * PAGES_MAX} ca đầu được liệt kê. Một test run có tối đa 5.000 test.</Alert>}
          {!shown.length && !loading ? (
            <p className="small muted trp-empty">
              {cases.length
                ? "Không có testcase nào khớp."
                : anyStatus
                  ? "Dự án chưa có testcase nào."
                  : "Chưa có testcase nào Đã duyệt. Tick “Cả ca chưa duyệt” để chọn cả ca Nháp / Chờ duyệt."}
            </p>
          ) : (
            <div className="trp-scroll">
              <table className="tc-table">
                <thead>
                  <tr>
                    <th className="tc-check">
                      <TickBox state={tick(shownFree, picked)} label="Chọn mọi ca đang hiện" disabled={wait || !shownFree.length} onChange={(on) => onChange(setAll(picked, shownFree, on))} />
                    </th>
                    <th>Mã</th>
                    <th>Tiêu đề</th>
                    <th>Ưu tiên</th>
                    {anyStatus && <th>Trạng thái</th>}
                  </tr>
                </thead>
                <tbody>
                  {shown.slice(0, SHOWN_MAX).map((c) => {
                    const locked = !!exclude?.has(c.id);
                    return (
                      <tr key={c.id}>
                        <td className="tc-check">
                          <input
                            type="checkbox"
                            aria-label={`Chọn ${c.key ?? c.id}`}
                            checked={locked || picked.has(c.id)}
                            disabled={locked}
                            onChange={(e) => onChange(setAll(picked, [c.id], e.target.checked))}
                          />
                        </td>
                        <td className="num tc-code-cell">{c.key ?? `C${c.id}`}</td>
                        <td>
                          {c.title}
                          <div className="small muted">{locked ? "Đã có trong run" : c.section}</div>
                        </td>
                        <td className="small">{PRIORITY_LABEL[c.priority]}</td>
                        {anyStatus && <td className="small">{STATUS_LABEL[c.status]}</td>}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {shown.length > SHOWN_MAX && (
                <p className="small muted">
                  Hiện {SHOWN_MAX} / {shown.length} ca: chọn một section bên trái hoặc lọc để thấy phần còn lại. Ô tick ở đầu cột chọn cả {shown.length} ca.
                </p>
              )}
            </div>
          )}
        </div>
      </div>
      <p className="trp-count small">
        <span role="status">
          <strong>Đã chọn {picked.size} ca</strong>
          {picked.size > 0 && (
            <span className="muted">
              {" "}
              · ước tính {est.seconds ? durationText(est.seconds) : "chưa có"}
              {est.unknown > 0 && est.seconds > 0 ? ` (${est.unknown} ca chưa có ước tính)` : ""}
            </span>
          )}
        </span>
        {picked.size > 0 && (
          <button type="button" className="link" onClick={() => onChange(new Set())}>
            Bỏ chọn hết
          </button>
        )}
      </p>
    </div>
  );
});

const RING = ["passed", "failed", "blocked", "retest", "skipped"];
const R = 42;
const AROUND = 2 * Math.PI * R;

/** The ring of a run's results with its two numbers; a status of the legend filters the list. */
export function RunDonut({
  counts,
  statuses,
  active,
  onPick,
}: {
  counts: Counts;
  statuses?: StatusDef[] | null;
  active: string;
  onPick: (status: string) => void;
}) {
  const custom = (statuses ?? []).map((s) => s.key).filter((k) => !RING.includes(k) && k !== "untested");
  const parts = arcs(counts, [...RING, ...custom, "untested"]);
  const total = counts.total || 0;
  const text = parts.map((a) => `${statusName(a.key, statuses)} ${a.n}`).join(", ");
  return (
    <div className="trd">
      <svg className="trd-ring" viewBox="0 0 100 100" role="img" aria-label={total ? `Kết quả: ${text}` : "Run chưa có test"}>
        <circle className="trd-track" cx="50" cy="50" r={R} />
        {parts.map((a) => (
          <circle
            key={a.key}
            className={statusClass(a.key, statuses)}
            cx="50"
            cy="50"
            r={R}
            strokeDasharray={`${a.share * AROUND} ${AROUND}`}
            strokeDashoffset={-a.from * AROUND}
            transform="rotate(-90 50 50)"
          />
        ))}
        <text x="50" y="48" textAnchor="middle" className="trd-big">
          {progressPct(counts)}%
        </text>
        <text x="50" y="62" textAnchor="middle" className="trd-small">
          tiến độ
        </text>
      </svg>
      <div className="trd-side">
        <dl className="trd-nums">
          <div>
            <dt>Tiến độ</dt>
            <dd title="(tổng − Chưa test − Retest) ÷ tổng số test">{progressPct(counts)}%</dd>
          </div>
          <div>
            <dt>Tỉ lệ đạt</dt>
            <dd title="Passed ÷ tổng số test">{passedPct(counts)}%</dd>
          </div>
          <div>
            <dt>Số test</dt>
            <dd>{total}</dd>
          </div>
        </dl>
        <ul className="trd-legend small">
          {parts.map((a) => (
            <li key={a.key}>
              <button type="button" className="trd-key" aria-pressed={active === a.key} onClick={() => onPick(active === a.key ? "" : a.key)} title="Lọc danh sách theo trạng thái này">
                <span className={`tr-dot ${statusClass(a.key, statuses)}`} aria-hidden="true" />
                {statusName(a.key, statuses)} <strong>{a.n}</strong> <span className="muted">{Math.round(a.share * 100)}%</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** Failed / Blocked for several tests: one comment for all of them. */
export function CommentModal({
  title,
  status,
  busy,
  error,
  onSave,
  onClose,
}: {
  title: string;
  status: ResultStatus;
  busy: boolean;
  error: string | null;
  onSave: (comment: string) => void;
  onClose: () => void;
}) {
  const [comment, setComment] = useState("");
  return (
    <Modal
      title={title}
      onClose={onClose}
      busy={busy}
      width={480}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button type="button" className="primary ink" onClick={() => onSave(comment.trim())} disabled={busy || !comment.trim()}>
            {busy ? "Đang ghi…" : `Ghi ${statusName(status)}`}
          </button>
        </>
      }
    >
      {error && <Alert tone="error">{error}</Alert>}
      <label className="adm-field">
        <span className="small muted">Nhận xét (bắt buộc với Failed và Blocked)</span>
        <textarea rows={4} value={comment} onChange={(e) => setComment(e.target.value)} autoFocus placeholder="Sai ở đâu, hoặc vì sao không chạy được" />
      </label>
    </Modal>
  );
}

/** Run again: a new run of the same cases, or of those not passed. */
export function RerunModal({ run, statuses, onClose, onCreated }: { run: RunOut; statuses?: StatusDef[] | null; onClose: () => void; onCreated: (run: RunOut) => void }) {
  const c = run.counts;
  const taken = rerunStatuses(statuses);
  const open = taken.reduce((sum, key) => sum + (c[key] ?? 0), 0);
  const names = taken.filter((key) => key === "failed" || key === "blocked" || key === "retest" || (c[key] ?? 0) > 0).map((key) => statusName(key, statuses));
  const [scope, setScope] = useState<"all" | "unfinished">("all");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      onCreated(await api.post<RunOut>(`/testcases/runs/${run.id}/rerun`, { scope }));
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Chạy lại ${run.key}`}
      onClose={onClose}
      busy={busy}
      width={480}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy}>
            Huỷ
          </button>
          <button type="button" className="primary" onClick={() => void submit()} disabled={busy}>
            {busy ? "Đang tạo…" : "Tạo run mới"}
          </button>
        </>
      }
    >
      {error && <Alert tone="error">{error}</Alert>}
      <p className="small">
        Tạo một run mới tên “{run.name} (Rerun)”, cùng milestone và tham chiếu, mọi test ở Untested. {run.key} giữ nguyên kết quả.
      </p>
      <fieldset className="trp-scope">
        <legend className="small muted">Lấy những test nào</legend>
        <label className="tr-inline">
          <input type="radio" name="rerun-scope" checked={scope === "all"} onChange={() => setScope("all")} /> Tất cả ({c.total} test)
        </label>
        <label className="tr-inline">
          <input type="radio" name="rerun-scope" checked={scope === "unfinished"} disabled={!open} onChange={() => setScope("unfinished")} /> Chỉ test {names.join(", ")} (khoảng {open} test)
        </label>
      </fieldset>
      <p className="small muted">
        Testcase đã lưu trữ, lỗi thời hoặc đã xoá không được đưa sang run mới. Ca có bảng tham số sang đủ mọi dòng, nên số test của run mới có thể khác con số trên.
      </p>
    </Modal>
  );
}
