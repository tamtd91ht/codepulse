"use client";

import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";

import { Icon } from "@/components/icons";
import { Alert, Loading } from "@/components/ui";
import { type ColumnKey, type TcTree, type TreeSuite, barParts, orderedColumns, rates } from "@/lib/testboard";
import { type StatusDef, statusClass, statusName } from "@/lib/testruns";

/*
 * The left pane of the tab "Testcase" (docs/specs/30b §7): one tree, "Tất cả bộ" → bộ → section,
 * each with the cases in it. The suite looked at shows its sections through `children` (the
 * editable tree of components/TestcaseSections.tsx); the others show theirs read-only.
 */

/** Cases by result, as one bar (BRD R13: Passed, Retest, Blocked, Failed, …, Untested). */
export function ProgressBar({ tally, statuses }: { tally: Record<string, number>; statuses?: StatusDef[] | null }) {
  const parts = barParts(tally);
  if (!parts.length) return null;
  const rate = rates(tally);
  const label = `${rate.passed}% passed, đã chạy ${rate.done}%; ${parts.map((p) => `${statusName(p.key, statuses)} ${p.n}`).join(", ")}`;
  return (
    <span className="tc-progress">
      <span className="tr-bar" role="img" aria-label={label} title={label}>
        {parts.map((p) => (
          <span key={p.key} className={statusClass(p.key, statuses)} style={{ width: `${p.pct}%` }} />
        ))}
      </span>
      <span className="small muted tc-progress-pct">{rate.passed}%</span>
    </span>
  );
}

const fold = (text: string) =>
  text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/đ/gi, "d")
    .toLowerCase();

export function BoardTree({
  projectId,
  tree,
  error,
  onRetry,
  suiteId,
  sectionId,
  onPick,
  statuses,
  empty,
  children,
}: {
  projectId: number;
  tree: TcTree | undefined;
  error?: Error;
  onRetry: () => void;
  suiteId: number | null;
  sectionId: number | null;
  onPick: (suiteId: number | null, sectionId: number | null) => void;
  statuses?: StatusDef[] | null;
  empty: string;
  /** The editable sections of the suite looked at. */
  children?: ReactNode;
}) {
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState<Set<number>>(new Set());
  useEffect(() => {
    setTerm("");
    setOpen(new Set());
  }, [projectId]);
  const needle = fold(term.trim());
  // While searching: the suites and sections whose name matches, each section with its path.
  const found = useMemo(() => {
    if (!needle || !tree) return null;
    return tree.suites
      .map((s) => ({ suite: s, self: fold(s.name).includes(needle), sections: s.sections.filter((x) => fold(x.name).includes(needle)) }))
      .filter((x) => x.self || x.sections.length);
  }, [needle, tree]);

  if (error && !tree)
    return (
      <Alert tone="error">
        Không tải được cây bộ testcase.{" "}
        <button className="link sm" onClick={onRetry}>
          Thử lại
        </button>
      </Alert>
    );
  if (!tree) return <Loading rows={6} />;

  const toggle = (id: number) => {
    const next = new Set(open);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpen(next);
  };
  const sectionRow = (s: TreeSuite, x: TreeSuite["sections"][number], label: string, depth: number) => (
    <li key={x.id}>
      <button
        type="button"
        className={`tc-node${s.id === suiteId && x.id === sectionId ? " active" : ""}`}
        style={{ paddingLeft: 26 + depth * 14 }}
        title={x.path}
        onClick={() => onPick(s.id, x.id)}
      >
        <span className="tc-suite-name">{label}</span>
        <span className="small muted">{x.total}</span>
      </button>
    </li>
  );

  return (
    <div className="tc-tree">
      <label className="tc-tree-search">
        <span className="sr-only">Tìm bộ hoặc section</span>
        <Icon name="search" size={14} />
        <input value={term} onChange={(e) => setTerm(e.target.value)} placeholder="Tìm bộ, section…" />
      </label>
      {found ? (
        found.length ? (
          <ul className="tc-suites">
            {found.map(({ suite: s, sections }) => (
              <li key={s.id}>
                <button type="button" className={`tc-node${s.id === suiteId && sectionId === null ? " active" : ""}`} onClick={() => onPick(s.id, null)} title={s.name}>
                  <span className="tc-suite-name">{s.name}</span>
                  <span className="small muted">{s.total}</span>
                </button>
                {sections.length > 0 && <ul className="tc-suites">{sections.map((x) => sectionRow(s, x, x.path, 0))}</ul>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="small muted tc-empty-nav">Không có bộ hay section nào khớp “{term.trim()}”.</p>
        )
      ) : (
        <ul className="tc-suites">
          <li>
            <button type="button" className={`tc-node${suiteId === null ? " active" : ""}`} aria-current={suiteId === null ? "true" : undefined} onClick={() => onPick(null, null)}>
              <span className="tc-suite-name">Tất cả bộ</span>
              <span className="small muted">{tree.total}</span>
            </button>
            {suiteId === null && <ProgressBar tally={tree.tally} statuses={statuses} />}
          </li>
          {tree.suites.map((s) => {
            const chosen = s.id === suiteId;
            const shown = chosen || open.has(s.id);
            return (
              <li key={s.id}>
                <span className="tc-node-line">
                  <button
                    type="button"
                    className="tc-twist"
                    aria-label={shown ? `Thu gọn ${s.name}` : `Mở ${s.name}`}
                    aria-expanded={shown}
                    disabled={chosen || !s.sections.length}
                    onClick={() => toggle(s.id)}
                  >
                    {s.sections.length > 0 && <Icon name={shown ? "chevronDown" : "chevronRight"} size={12} />}
                  </button>
                  <button
                    type="button"
                    className={`tc-node${chosen && sectionId === null ? " active" : ""}`}
                    aria-current={chosen ? "true" : undefined}
                    onClick={() => onPick(s.id, null)}
                    title={s.name}
                  >
                    <span className="tc-suite-name">{s.name}</span>
                    {!s.home && <Icon name="link" size={12} />}
                    <span className="small muted">{s.total}</span>
                  </button>
                </span>
                {chosen && <ProgressBar tally={s.tally} statuses={statuses} />}
                {chosen && children}
                {!chosen && shown && <ul className="tc-suites">{s.sections.map((x) => sectionRow(s, x, x.name, x.depth))}</ul>}
              </li>
            );
          })}
          {!tree.suites.length && <li className="small muted tc-empty-nav">{empty}</li>}
        </ul>
      )}
    </div>
  );
}

/** "Cột ▾": which columns of the list show, and in which order (kept per browser). */
export function BoardColumns({ value, onChange }: { value: ColumnKey[]; onChange: (next: ColumnKey[]) => void }) {
  const box = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const away = (e: MouseEvent | KeyboardEvent) => {
      const el = box.current;
      if (!el?.open) return;
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !el.contains(e.target as Node)) el.open = false;
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", away);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", away);
    };
  }, []);
  const move = (key: ColumnKey, step: 1 | -1) => {
    const at = value.indexOf(key);
    const to = at + step;
    if (at < 0 || to < 0 || to >= value.length) return;
    const next = [...value];
    [next[at], next[to]] = [next[to], next[at]];
    onChange(next);
  };
  return (
    <details className="llm-acc-more docs-more tc-columns" ref={box}>
      <summary className="button sm" aria-label="Chọn cột của danh sách">
        <Icon name="settings" size={14} /> Cột ({value.length}) <Icon name="chevronDown" size={12} />
      </summary>
      <div className="llm-acc-menu tc-columns-menu" role="group" aria-label="Cột của danh sách">
        <span className="small muted">Mã và Tiêu đề luôn hiện</span>
        {orderedColumns(value).map((c) => {
          const on = value.includes(c.key);
          return (
            <span key={c.key} className="tc-col-line">
              <label className="inline-check">
                <input type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked ? [...value, c.key] : value.filter((k) => k !== c.key))} />
                {c.label}
              </label>
              {on && (
                <span className="tc-col-move">
                  <button type="button" className="icon-btn" aria-label={`Đưa cột ${c.label} lên`} disabled={value.indexOf(c.key) === 0} onClick={() => move(c.key, -1)}>
                    <Icon name="arrowUp" size={12} />
                  </button>
                  <button type="button" className="icon-btn" aria-label={`Đưa cột ${c.label} xuống`} disabled={value.indexOf(c.key) === value.length - 1} onClick={() => move(c.key, 1)}>
                    <Icon name="arrowDown" size={12} />
                  </button>
                </span>
              )}
            </span>
          );
        })}
      </div>
    </details>
  );
}
