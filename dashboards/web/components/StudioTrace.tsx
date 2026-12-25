"use client";

/** Which documents, cases, results and bugs stand behind each business item (docs/specs/38 §7). */

import Link from "next/link";
import { type CSSProperties, useDeferredValue, useMemo, useState } from "react";

import { EmptyKnowledge } from "@/components/StudioEmpty";
import { Icon } from "@/components/icons";
import { Card, Drawer, EmptyState, Loading, Pill } from "@/components/ui";
import { useApi } from "@/lib/api";
import { DOC_KIND, DOC_STATUS, KIND_LABEL, depth, generateRight, studioHolds, type ItemKind, type StudioProject } from "@/lib/docstudio";
import {
  type Goto,
  NO_TRACE_FILTER,
  TRACE_COLUMNS,
  TRACE_SHOWS,
  type Trace,
  type TraceCell,
  type TraceColumn,
  type TraceFilter,
  type TraceItem,
  type TraceRow,
  type TraceShow,
  makeFrom,
  traceQuery,
  traceRows,
} from "@/lib/docstudioTrace";
import { RESULT_LABEL } from "@/lib/testcases";

const PAGE = 200;
const resultName = (key: string, own: Record<string, string>) => own[key] ?? (RESULT_LABEL as Record<string, string>)[key] ?? key;
const resultTone = (key: string) => (key === "passed" ? "good" : key === "failed" ? "bad" : key === "blocked" || key === "retest" ? "warn" : undefined);
const tone = (c: TraceCell) => (c.stale ? "warn" : c.status === "approved" ? "good" : undefined);

function Cells({ row, column, project, onGo, onOpen }: { row: TraceRow; column: TraceColumn; project: StudioProject; onGo: (to: Goto) => void; onOpen: () => void }) {
  const cells = row[column];
  if (cells.length) {
    return (
      <button type="button" className="studio-cell" onClick={onOpen} aria-label={`${DOC_KIND[column]} của ${row.title}: xem ${cells.length} tài liệu`}>
        {cells.slice(0, 3).map((c) => (
          <Pill key={c.id} tone={tone(c)} icon={c.stale ? "alert" : undefined} title={`${c.title} · ${c.stale ? "Cần sinh lại" : (DOC_STATUS[c.status]?.text ?? c.status)}`}>
            #{c.id}
            {c.cases ? ` · ${c.cases} test case` : ""}
          </Pill>
        ))}
        {cells.length > 3 && <span className="small muted">+{cells.length - 3}</span>}
      </button>
    );
  }
  // A script is made from an approved set, not from an item.
  if (column === "automation" || !studioHolds(project, generateRight(column))) return <span className="muted">—</span>;
  return (
    <button type="button" className="ghost sm" aria-label={`Sinh ${DOC_KIND[column]} cho ${row.title}`} onClick={() => onGo({ to: "make", kind: column, key: makeFrom(row) })}>
      Sinh
    </button>
  );
}

function ItemDrawer({ row, project, statuses, onGo, onClose }: { row: TraceRow; project: StudioProject; statuses: Record<string, string>; onGo: (to: Goto) => void; onClose: () => void }) {
  const found = useApi<TraceItem>(`/docstudio/${project.id}/trace/item?key=${encodeURIComponent(row.key)}`);
  const open = (id: number) => onGo({ to: "doc", id, project: project.id });
  return (
    <Drawer title={row.code ? `${row.code} · ${row.title}` : row.title} onClose={onClose}>
      <div className="stack">
        <section>
          <h3>Tài liệu</h3>
          {TRACE_COLUMNS.every((c) => row[c].length === 0) && <p className="muted small">Chưa có tài liệu nào dựa vào mục này.</p>}
          <ul className="studio-activity">
            {TRACE_COLUMNS.flatMap((column) =>
              row[column].map((c) => (
                <li key={c.id}>
                  <Pill>{DOC_KIND[column]}</Pill>
                  <span>
                    <button type="button" className="link-btn" onClick={() => open(c.id)}>
                      #{c.id} {c.title}
                    </button>{" "}
                    <Pill tone={DOC_STATUS[c.status]?.tone}>{DOC_STATUS[c.status]?.text ?? c.status}</Pill>
                    {c.stale && (
                      <Pill tone="warn" icon="alert">
                        Cần sinh lại
                      </Pill>
                    )}
                  </span>
                </li>
              )),
            )}
          </ul>
        </section>
        {!found.data ? (
          <Loading error={found.error} rows={4} />
        ) : (
          <>
            <section>
              <h3>Test case trong DocStudio ({found.data.cases.length})</h3>
              {found.data.cases.length === 0 && <p className="muted small">Chưa có test case nào kiểm mục này.</p>}
              <ul className="studio-activity">
                {found.data.cases.map((c) => (
                  <li key={`${c.doc_id}-${c.id}`}>
                    <button type="button" className="link-btn" title={c.doc} onClick={() => open(c.doc_id)}>
                      #{c.doc_id}
                    </button>
                    <span>
                      TC-{c.id} · {c.title} {c.incomplete && <Pill tone="warn">Thiếu bước hoặc kết quả</Pill>}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
            {found.data.linked && (
              <section>
                <h3>Ở menu Testcase ({found.data.linked.length})</h3>
                {found.data.linked.length === 0 && <p className="muted small">Chưa có test case nào được đưa sang Testcase.</p>}
                <ul className="studio-activity">
                  {found.data.linked.map((c) => (
                    <li key={c.id}>
                      <Pill tone={resultTone(c.status)}>{resultName(c.status, statuses)}</Pill>
                      <span>
                        <Link href={`/testcases?suite=${c.suite_id}`}>{c.key}</Link> · {c.title}
                        <span className="small muted">
                          {" "}
                          · {c.suite}
                          {c.run_id && (
                            <>
                              {" · "}
                              <Link href={`/testcases?project=${project.id}&tab=runs&run=${c.run_id}`}>{c.run}</Link>
                            </>
                          )}
                        </span>{" "}
                        {c.bugs.map((b) => (
                          <Pill key={b} tone="bad">
                            {b}
                          </Pill>
                        ))}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </div>
    </Drawer>
  );
}

export function StudioTrace({ project, initial, onGo }: { project: StudioProject; initial: Partial<TraceFilter> | null; onGo: (to: Goto) => void }) {
  const trace = useApi<Trace>(`/docstudio/${project.id}/trace`);
  const [filter, setFilter] = useState<TraceFilter>({ ...NO_TRACE_FILTER, ...initial });
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState<string | null>(null);
  const set = (part: Partial<TraceFilter>) => {
    setFilter({ ...filter, ...part });
    setLimit(PAGE);
  };
  const all = trace.data?.rows;
  const deferred = useDeferredValue(filter);
  const rows = useMemo(() => traceRows(all ?? [], deferred), [all, deferred]);
  const names = useMemo(() => new Map((all ?? []).map((r) => [r.key, r.title])), [all]);
  const whole = deferred.show === "all" && !deferred.kind && !deferred.q.trim();
  const tests = (all ?? []).some((r) => r.linked !== null);
  const opened = open ? all?.find((r) => r.key === open) : undefined;
  const statuses = trace.data?.statuses ?? {};
  return (
    <Card
      title="Ma trận truy vết"
      subtitle={trace.data ? `${trace.data.covered}/${trace.data.rules} quy tắc có test case · ${trace.data.stale_docs} tài liệu cần sinh lại` : undefined}
      actions={
        trace.data?.rows.length ? (
          <>
            <a className="button sm" href={`/api/v1/docstudio/${project.id}/trace/export?${traceQuery(filter, "xlsx")}`}>
              Tải Excel
            </a>
            <a className="button sm" href={`/api/v1/docstudio/${project.id}/trace/export?${traceQuery(filter, "csv")}`}>
              CSV
            </a>
          </>
        ) : undefined
      }
      collapsible={false}
    >
      {!trace.data ? (
        <Loading error={trace.error} rows={6} />
      ) : trace.data.rows.length === 0 ? (
        <EmptyKnowledge project={project} title="Chưa có gì để truy vết">
          Kho nghiệp vụ trống: đưa tài liệu vào kho trước.
        </EmptyKnowledge>
      ) : (
        <>
          <div className="toolbar studio-options">
            <input type="search" aria-label="Tìm mục" placeholder="Tìm mã hoặc tên mục" value={filter.q} onChange={(e) => set({ q: e.target.value })} />
            <select aria-label="Module" value={filter.module} onChange={(e) => set({ module: e.target.value })}>
              <option value="">Mọi module</option>
              {trace.data.rows
                .filter((r) => r.kind === "module")
                .map((r) => (
                  <option key={r.key} value={r.key}>
                    {r.title}
                  </option>
                ))}
            </select>
            <select aria-label="Loại mục" value={filter.kind} onChange={(e) => set({ kind: e.target.value as ItemKind | "" })}>
              <option value="">Mọi loại mục</option>
              {(Object.keys(KIND_LABEL) as ItemKind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_LABEL[k]}
                </option>
              ))}
            </select>
            <select aria-label="Tình trạng" value={filter.show} onChange={(e) => set({ show: e.target.value as TraceShow })}>
              {(Object.keys(TRACE_SHOWS) as TraceShow[]).map((k) => (
                <option key={k} value={k}>
                  {TRACE_SHOWS[k].text}
                </option>
              ))}
            </select>
            <span className="small muted">{rows.length} mục</span>
          </div>
          {rows.length === 0 ? (
            <EmptyState icon="check" title="Không có mục nào khớp">
              <button type="button" className="ghost sm" onClick={() => set(NO_TRACE_FILTER)}>
                Bỏ lọc
              </button>
            </EmptyState>
          ) : (
            <div className="table-wrap scroll-y">
              <table className="studio-matrix">
                <thead>
                  <tr>
                    <th>Mục nghiệp vụ</th>
                    <th>Quy tắc, AC có test case</th>
                    <th>BRD</th>
                    <th>SRS</th>
                    <th>Test case</th>
                    <th>Automation</th>
                    <th>Đã duyệt</th>
                    {tests && <th>Kết quả gần nhất</th>}
                    {tests && <th>Bug mở</th>}
                  </tr>
                </thead>
                <tbody>
                  {rows.slice(0, limit).map((r) => {
                    const docs = TRACE_COLUMNS.flatMap((c) => r[c]);
                    const up = r.key.includes("/") ? names.get(r.key.slice(0, r.key.lastIndexOf("/"))) : undefined;
                    return (
                      <tr key={r.key}>
                        <td style={whole ? ({ "--depth": depth(r.key) } as CSSProperties) : undefined}>
                          <span className="small muted">{KIND_LABEL[r.kind]}</span>{" "}
                          <button type="button" className="link-btn" onClick={() => setOpen(r.key)}>
                            <span>
                              {r.code && <strong className="nowrap">{r.code} · </strong>}
                              {r.title}
                            </span>
                          </button>
                          {!whole && up && <div className="small muted">{up}</div>}
                        </td>
                        <td>
                          {r.rules === 0 ? (
                            <span className="muted">—</span>
                          ) : r.kind === "rule" ? (
                            <Pill tone={r.covered ? "good" : "warn"}>{r.covered ? "Đã có test case" : "Chưa có test case"}</Pill>
                          ) : (
                            <>
                              {r.covered}/{r.rules}
                              {r.ac > 0 && (
                                <div className="small muted">
                                  AC {r.ac_covered}/{r.ac}
                                </div>
                              )}
                            </>
                          )}
                        </td>
                        {TRACE_COLUMNS.map((c) => (
                          <td key={c}>
                            <Cells row={r} column={c} project={project} onGo={onGo} onOpen={() => setOpen(r.key)} />
                          </td>
                        ))}
                        <td>{docs.length ? `${docs.filter((d) => d.status === "approved").length}/${docs.length}` : <span className="muted">—</span>}</td>
                        {tests && (
                          <td>
                            {r.linked ? (
                              <button type="button" className="studio-cell" aria-label={`Kết quả của ${r.title}: xem ${r.linked} test case`} onClick={() => setOpen(r.key)}>
                                {Object.entries(r.results).map(([k, n]) => (
                                  <Pill key={k} tone={resultTone(k)}>
                                    {resultName(k, statuses)} {n}
                                  </Pill>
                                ))}
                              </button>
                            ) : (
                              <span className="muted">—</span>
                            )}
                          </td>
                        )}
                        {tests && (
                          <td>
                            {r.bugs.length ? (
                              <button type="button" className="studio-cell" aria-label={`Bug của ${r.title}: xem ${r.bugs.length}`} onClick={() => setOpen(r.key)}>
                                <Pill tone="bad" title={r.bugs.join(", ")}>
                                  <Icon name="alert" size={12} /> {r.bugs.length === 1 ? r.bugs[0] : r.bugs.length}
                                </Pill>
                              </button>
                            ) : (
                              <span className="muted">—</span>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {rows.length > limit && (
            <button type="button" className="ghost sm" onClick={() => setLimit(limit + PAGE)}>
              Xem thêm {Math.min(PAGE, rows.length - limit)} mục
            </button>
          )}
        </>
      )}
      {opened && <ItemDrawer key={opened.key} row={opened} project={project} statuses={statuses} onGo={onGo} onClose={() => setOpen(null)} />}
    </Card>
  );
}
