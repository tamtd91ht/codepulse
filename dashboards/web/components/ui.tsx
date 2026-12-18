"use client";

import Link from "next/link";
import { type KeyboardEvent, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { Line, LineChart, YAxis } from "recharts";

import { Icon, type IconName, IconButton } from "@/components/icons";
import { SEVERITY_LABEL, delta, initials, num } from "@/lib/format";
import type { Num, Severity } from "@/lib/types";

/* ---------- Page & card chrome ---------- */

/* Every card with a title folds with its own chevron. A card remembers its state per browser
   (localStorage), so a long page stays the way the reader left it. The page-wide fold-all /
   open-all pair was removed (user 2026-11-13: ugly and confusing). */
const CARD_STORE = "cp:card:";

function readFold(key: string | null): boolean | null {
  if (!key) return null;
  try {
    const v = window.localStorage.getItem(CARD_STORE + key);
    return v === "1" ? true : v === "0" ? false : null;
  } catch {
    return null;
  }
}

function writeFold(key: string | null, collapsed: boolean) {
  if (!key) return;
  try {
    window.localStorage.setItem(CARD_STORE + key, collapsed ? "1" : "0");
  } catch {
    /* private mode or blocked storage: the state just does not persist */
  }
}

export function PageHeader({
  title,
  eyebrow,
  subtitle,
  avatar,
  actions,
}: {
  title: ReactNode;
  eyebrow?: ReactNode;
  subtitle?: ReactNode;
  avatar?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div className="titles">
        {avatar}
        <div style={{ minWidth: 0 }}>
          {eyebrow && <div className="eyebrow">{eyebrow}</div>}
          <h1>{title}</h1>
          {subtitle && <div className="sub">{subtitle}</div>}
        </div>
      </div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  );
}

export function Card({
  title,
  subtitle,
  actions,
  flush,
  className,
  id,
  collapsible,
  defaultCollapsed = false,
  children,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  flush?: boolean;
  className?: string;
  /** Key the fold state is remembered under; a string title is used when absent. */
  id?: string;
  /** Default: any card with a title folds. */
  collapsible?: boolean;
  defaultCollapsed?: boolean;
  children: ReactNode;
}) {
  const key = id ?? (typeof title === "string" ? title : null);
  const canFold = collapsible ?? Boolean(title);
  const [collapsed, setCollapsed] = useState(defaultCollapsed);
  useEffect(() => {
    if (!canFold) return;
    const stored = readFold(key);
    if (stored !== null) setCollapsed(stored);
  }, [key, canFold]);
  const toggle = () => {
    const next = !collapsed;
    setCollapsed(next);
    writeFold(key, next);
  };
  const folded = canFold && collapsed;
  return (
    <section
      className={`card${flush ? " flush" : ""}${folded ? " collapsed" : ""}${className ? ` ${className}` : ""}`}
    >
      {(title || actions || canFold) && (
        <div className="card-head">
          <div
            className={canFold ? "card-title fold" : "card-title"}
            style={{ minWidth: 0 }}
            onClick={canFold ? toggle : undefined}
          >
            {title && <h2>{title}</h2>}
            {subtitle && !folded && <div className="sub">{subtitle}</div>}
          </div>
          {(actions || canFold) && (
            <div className="actions" onClick={(e) => e.stopPropagation()}>
              {!folded && actions}
              {canFold && (
                <IconButton
                  icon={folded ? "chevronDown" : "chevronUp"}
                  label={folded ? "Mở rộng" : "Thu gọn"}
                  aria-expanded={!folded}
                  onClick={toggle}
                />
              )}
            </div>
          )}
        </div>
      )}
      {!folded && children}
    </section>
  );
}

/* ---------- Numbers ---------- */

export function Kpi({
  label,
  value,
  change,
  higherIsBetter = true,
  digits = 1,
  unit,
  hint,
  href,
}: {
  label: string;
  value: Num | number | undefined;
  /** false: the page compares with nothing, so no delta row at all. */
  change?: number | null | false;
  higherIsBetter?: boolean;
  digits?: number;
  unit?: string;
  hint?: string;
  /** Where the number comes from: the tile links there. */
  href?: string;
}) {
  const has = typeof change === "number" && change !== 0;
  const good = has && change > 0 === higherIsBetter;
  const bad = has && !good;
  const trend: IconName = !has ? "minus" : change > 0 ? "trendUp" : "trendDown";
  const body = (
    <>
      <div className="label">{label}</div>
      <div className="value">
        {num(value ?? null, digits)}
        {unit && <span className="unit">{unit}</span>}
      </div>
      {change !== false && (
      <div className={`delta ${good ? "up" : bad ? "down" : ""}`}>
        {change === null || change === undefined ? (
          <span className="muted">Chưa có kỳ trước</span>
        ) : (
          <>
            <span className="chip">
              <Icon name={trend} size={12} />
              {change === 0 ? "0" : delta(change, digits)}
              {has && <span className="visually-hidden">{good ? ", tốt hơn" : ", kém hơn"}</span>}
            </span>
            <span>so với kỳ trước</span>
          </>
        )}
      </div>
      )}
      {hint && <div className="muted small">{hint}</div>}
    </>
  );
  return href ? (
    <Link href={href} className="card kpi link">
      {body}
      <span className="visually-hidden">, xem danh sách</span>
    </Link>
  ) : (
    <div className="card kpi">{body}</div>
  );
}

/**
 * One number of a stat strip: a short label, the value with its change against the previous
 * period as a small chip (the wording lives in the chip's tooltip, not on screen) and an
 * optional line or picture under it. With `href` the whole cell opens the list behind it.
 */
export function StripStat({
  label,
  value,
  digits = 0,
  unit,
  change,
  higherIsBetter = true,
  tone,
  sub,
  title,
  href,
}: {
  label: string;
  value: Num | number | undefined;
  digits?: number;
  unit?: string;
  change?: number | null;
  higherIsBetter?: boolean;
  /** Colours the value: "bad" for a count that should be zero, and is not. */
  tone?: "bad" | "warn" | "good";
  sub?: ReactNode;
  /** What the number means, on hover. */
  title?: string;
  href?: string;
}) {
  const has = typeof change === "number" && change !== 0;
  const good = has && change > 0 === higherIsBetter;
  const body = (
    <>
      <span className="kstat-label">{label}</span>
      <span className="kstat-value">
        <span className={tone ? `tone-${tone}` : undefined}>{num(value ?? null, digits)}</span>
        {unit && <span className="unit">{unit}</span>}
        {typeof change === "number" && (
          <span
            className={`kstat-delta${has ? (good ? " up" : " down") : ""}`}
            title={`So với kỳ trước: ${change === 0 ? "không đổi" : delta(change, digits)}`}
          >
            <Icon name={!has ? "minus" : change > 0 ? "trendUp" : "trendDown"} size={11} />
            {change === 0 ? "0" : delta(change, digits)}
            <span className="visually-hidden">
              {" "}
              so với kỳ trước{has ? (good ? ", tốt hơn" : ", kém hơn") : ""}
            </span>
          </span>
        )}
      </span>
      {sub && <span className="kstat-sub">{sub}</span>}
    </>
  );
  return href ? (
    <Link href={href} className="kstat link" title={title}>
      {body}
    </Link>
  ) : (
    <div className="kstat" title={title}>
      {body}
    </div>
  );
}

/** A row of numbers in one card, divided by hairlines: the page's results in one glance. */
export function StatStrip({ children, label, inline }: { children: ReactNode; label: string; inline?: boolean }) {
  return (
    <section className={inline ? "stat-strip inline" : "card stat-strip"} aria-label={label}>
      {children}
    </section>
  );
}

/** Details kept one click away: a summary line that opens the rest (native, keyboard ready). */
export function Expander({ summary, children, open }: { summary: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="expander" open={open}>
      <summary>
        <Icon name="chevronRight" size={14} />
        {summary}
      </summary>
      <div className="expander-body">{children}</div>
    </details>
  );
}

/** A thin bar split by share, e.g. APPROVE / FIX REQUIRED / BLOCK; labelled for screen readers. */
export function SplitBar({ parts, label }: { parts: { value: number; color: string; name: string }[]; label: string }) {
  const total = parts.reduce((s, p) => s + p.value, 0);
  if (total === 0) return null;
  const text = parts.map((p) => `${p.name} ${p.value}`).join(" · ");
  return (
    <span className="split-bar" role="img" aria-label={`${label}: ${text}`} title={text}>
      {parts.map((p) =>
        p.value ? <span key={p.name} style={{ flexGrow: p.value, background: p.color }} /> : null,
      )}
    </span>
  );
}

/** A count that opens the findings it counts (nothing to open at 0, or without `href`). */
export function CountLink({ n, href }: { n: number; href: string | null }) {
  return n && href ? <Link href={href}>{n}</Link> : <>{n}</>;
}

/** Copies `text`; the textarea route covers pages served without HTTPS (no Clipboard API). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to the textarea */
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    area.remove();
  }
}

/**
 * A record's id as a small chip: quiet next to its title, a copy icon shows on hover or focus
 * (always on touch screens), a click copies the bare number and says so for a moment.
 */
export function IdChip({ id, what = "finding" }: { id: number; what?: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = window.setTimeout(() => setState("idle"), 1600);
    return () => window.clearTimeout(timer);
  }, [state]);
  const label =
    state === "copied" ? "Đã chép" : state === "failed" ? "Không chép được" : `Chép id ${what} ${id}`;
  return (
    <button
      type="button"
      className={`id-chip${state !== "idle" ? ` ${state}` : ""}`}
      title={label}
      aria-label={label}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        void copyText(String(id)).then((ok) => setState(ok ? "copied" : "failed"));
      }}
    >
      <span className="id-chip-text">#{id}</span>
      <Icon name={state === "copied" ? "check" : "copy"} size={12} className="id-chip-icon" />
      <span className="id-chip-done" aria-live="polite">
        {state === "copied" ? "Đã chép" : state === "failed" ? "Lỗi" : ""}
      </span>
    </button>
  );
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <span className={`sev ${severity}`}>{SEVERITY_LABEL[severity]}</span>;
}

export function Pill({
  tone,
  icon,
  title,
  children,
}: {
  tone?: "good" | "bad" | "warn" | "info" | "primary";
  icon?: IconName;
  title?: string;
  children: ReactNode;
}) {
  return (
    <span className={`pill${tone ? ` ${tone}` : ""}`} title={title}>
      {icon && <Icon name={icon} size={12} />}
      {children}
    </span>
  );
}

/** A person's photo when they have one (Admin › Người & Team), else their initials. */
export function Avatar({
  name,
  email,
  size,
  src,
}: {
  name: string | null;
  email?: string | null;
  size?: "sm" | "lg" | "xl";
  src?: string | null;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const photo = src && failed !== src ? src : null;
  return (
    <span className={`avatar${size ? ` ${size}` : ""}${photo ? " photo" : ""}`} aria-hidden="true">
      {photo ? (
        <img src={photo} alt="" loading="lazy" decoding="async" onError={() => setFailed(photo)} />
      ) : (
        initials(name, email ?? null)
      )}
    </span>
  );
}

export function Sparkline({ values }: { values: Num[] }) {
  const data = values.map((v, i) => ({ i, v: v === null ? null : Number(v) }));
  const points = data.filter((d) => d.v !== null);
  if (points.length === 0) return <span className="faint">—</span>;
  const first = points[0].v ?? 0;
  const last = points[points.length - 1].v ?? 0;
  const stroke = points.length < 2 || last === first ? "var(--muted)" : last > first ? "var(--good)" : "var(--bad)";
  const label = `${points.length} tuần có dữ liệu, gần nhất ${num(last, 1)}`;
  return (
    <div style={{ width: 96, height: 28 }} role="img" aria-label={label} title={label}>
      <LineChart width={96} height={28} data={data} margin={{ top: 2, right: 2, bottom: 2, left: 2 }}>
        <YAxis hide domain={[0, 100]} />
        <Line dataKey="v" stroke={stroke} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
      </LineChart>
    </div>
  );
}

export function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  // The API builds these from an admin-validated base URL; keep the http(s) boundary explicit here too.
  if (!/^https?:\/\//i.test(href)) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noreferrer" className="ext-link">
      {children}
      <Icon name="external" size={12} />
    </a>
  );
}

/* ---------- Feedback & states ---------- */

export function Alert({
  tone = "info",
  children,
  onClose,
}: {
  tone?: "success" | "error" | "warning" | "info";
  children: ReactNode;
  onClose?: () => void;
}) {
  const icon: IconName =
    tone === "success" ? "checkCircle" : tone === "error" ? "alertCircle" : tone === "warning" ? "alert" : "info";
  return (
    <div className={`alert ${tone}`} role={tone === "error" ? "alert" : "status"}>
      <Icon name={icon} size={16} />
      <div className="body">{children}</div>
      {onClose && <IconButton icon="close" label="Đóng" onClick={onClose} size={14} />}
    </div>
  );
}

/** An action's outcome shown inline: errors stand out, everything else is a quiet success note. */
export function Message({
  text,
  tone,
  onClose,
}: {
  text: string | null;
  tone?: "success" | "error" | "warning" | "info";
  onClose?: () => void;
}) {
  if (!text) return null;
  const failed = /^(lỗi|error|không thể|chưa đưa được)/i.test(text);
  const partial = /\b(lỗi|chưa đưa được)\b/i.test(text);
  return (
    <Alert tone={tone ?? (failed ? "error" : partial ? "warning" : "success")} onClose={onClose}>
      {text}
    </Alert>
  );
}

export function Skeleton({ width, height = 14, className }: { width?: number | string; height?: number; className?: string }) {
  return <span className={`skeleton${className ? ` ${className}` : ""}`} style={{ width: width ?? "100%", height }} />;
}

export function Loading({ error, children, rows = 3 }: { error?: Error; children?: ReactNode; rows?: number }) {
  if (error) return <Alert tone="error">Lỗi: {error.message}</Alert>;
  if (children)
    return (
      <p className="loading-line" role="status" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        {children}
      </p>
    );
  return (
    <div className="skeleton-rows" role="status" aria-live="polite" aria-label="Đang tải">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} width={`${100 - (i % 3) * 18}%`} />
      ))}
    </div>
  );
}

/** The server answered 403: the viewer lacks the right (docs/specs/21), not a failure to retry. */
export function isForbidden(error: unknown): boolean {
  return !!error && typeof error === "object" && (error as { status?: unknown }).status === 403;
}

/** A missing right as an empty state, not raw error text: what is missing and who grants it. */
export function NoAccess({ title, permission, children }: { title: string; permission?: string; children?: ReactNode }) {
  return (
    <EmptyState icon="alert" title={title}>
      {children ?? (
        <>
          {permission ? <>Cần quyền {permission}. </> : null}
          Nhờ admin cấp ở Admin › Phân quyền.
        </>
      )}
    </EmptyState>
  );
}

export function EmptyState({
  icon = "inbox",
  tone,
  title,
  children,
}: {
  icon?: IconName;
  tone?: "good";
  title: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="empty">
      <span className={`empty-icon${tone ? ` ${tone}` : ""}`}>
        <Icon name={icon} size={20} />
      </span>
      <strong>{title}</strong>
      {children && <span className="small">{children}</span>}
    </div>
  );
}

/* ---------- Controls ---------- */

export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
}: {
  value: T;
  onChange: (value: T) => void;
  options: { value: T; label: ReactNode }[];
  label: string;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={o.value === value ? "active" : undefined}
          aria-pressed={o.value === value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/* ---------- Pagination for server-paged tables ---------- */

export const PAGE_SIZES = [10, 20, 50, 100];

/** Page numbers to show: the first, the last, the current one and its neighbours; "gap" between. */
export function pageItems(page: number, pages: number): (number | "gap")[] {
  const keep = new Set([1, pages, page - 1, page, page + 1].filter((p) => p >= 1 && p <= pages));
  const sorted = [...keep].sort((a, b) => a - b);
  const out: (number | "gap")[] = [];
  sorted.forEach((p, i) => {
    // A single hidden page is shown rather than a gap of one.
    if (i && p - sorted[i - 1] > 1) out.push(p - sorted[i - 1] === 2 ? p - 1 : "gap");
    out.push(p);
  });
  return out;
}

/**
 * "Hiển thị a–b / tổng", rows per page, and first / previous / page numbers / next / last for a
 * table the server pages (`total` rows, `shown` on this page).
 */
export function Pagination({
  page,
  pageSize,
  total,
  shown,
  onPage,
  onPageSize,
  sizes = PAGE_SIZES,
  label = "dòng",
}: {
  page: number;
  pageSize: number;
  total: number;
  shown: number;
  onPage: (page: number) => void;
  onPageSize?: (size: number) => void;
  sizes?: number[];
  label?: string;
}) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = shown ? (page - 1) * pageSize + 1 : 0;
  const to = shown ? from + shown - 1 : 0;
  const fmt = (n: number) => n.toLocaleString("vi-VN");
  const go = (p: number) => onPage(Math.min(pages, Math.max(1, p)));
  return (
    <nav className="pagination" aria-label="Phân trang">
      <span className="pagination-info muted small">
        Hiển thị {fmt(from)}–{fmt(to)} / {fmt(total)} {label}
      </span>
      <div className="pagination-controls">
        {onPageSize && (
          <label className="pagination-size small muted">
            <span>Số dòng / trang</span>
            <select className="compact" value={pageSize} onChange={(e) => onPageSize(Number(e.target.value))} aria-label="Số dòng mỗi trang">
              {sizes.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="pagination-pages">
          <IconButton icon="chevronsLeft" label="Trang đầu" onClick={() => go(1)} disabled={page <= 1} />
          <IconButton icon="chevronLeft" label="Trang trước" onClick={() => go(page - 1)} disabled={page <= 1} />
          {pageItems(page, pages).map((p, i) =>
            p === "gap" ? (
              <span key={`gap-${i}`} className="pagination-gap" aria-hidden="true">
                …
              </span>
            ) : (
              <button
                key={p}
                type="button"
                className={`pagination-page${p === page ? " active" : ""}`}
                aria-current={p === page ? "page" : undefined}
                aria-label={`Trang ${p}`}
                onClick={() => go(p)}
              >
                {p}
              </button>
            ),
          )}
          <IconButton icon="chevronRight" label="Trang sau" onClick={() => go(page + 1)} disabled={page >= pages} />
          <IconButton icon="chevronsRight" label="Trang cuối" onClick={() => go(pages)} disabled={page >= pages} />
        </div>
      </div>
    </nav>
  );
}

/** Previous / label / next, e.g. for stepping through weeks. */
export function Pager({
  label,
  onPrev,
  onNext,
  nextDisabled,
  prevDisabled,
}: {
  label: ReactNode;
  onPrev: () => void;
  onNext: () => void;
  nextDisabled?: boolean;
  prevDisabled?: boolean;
}) {
  return (
    <div className="pager">
      <IconButton icon="chevronLeft" label="Kỳ trước" onClick={onPrev} disabled={prevDisabled} />
      <span className="current">{label}</span>
      <IconButton icon="chevronRight" label="Kỳ sau" onClick={onNext} disabled={nextDisabled} />
    </div>
  );
}

/* ---------- Sorting for tables ---------- */

export function useSort<T>(rows: T[], initial: { key: string; dir: "asc" | "desc" }, get: (row: T, key: string) => number | string | null) {
  const [sort, setSort] = useState(initial);
  const sorted = useMemo(() => {
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const x = get(a, sort.key);
      const y = get(b, sort.key);
      if (x === null && y === null) return 0;
      if (x === null) return 1; // nulls last regardless of direction
      if (y === null) return -1;
      if (typeof x === "string" || typeof y === "string") return dir * String(x).localeCompare(String(y), "vi");
      return dir * (x - y);
    });
  }, [rows, sort, get]);
  const toggle = (key: string) =>
    setSort((s) => (s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: "desc" }));
  return { sorted, sort, toggle };
}

export function SortTh({
  id,
  sort,
  onSort,
  num: numeric,
  children,
}: {
  id: string;
  sort: { key: string; dir: "asc" | "desc" };
  onSort: (key: string) => void;
  num?: boolean;
  children: ReactNode;
}) {
  const active = sort.key === id;
  return (
    <th className={`sortable${numeric ? " num" : ""}`} aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" className="sort-btn" onClick={() => onSort(id)}>
        {children}
        <span className="sort-ind" aria-hidden="true">
          {active ? (sort.dir === "asc" ? "↑" : "↓") : ""}
        </span>
      </button>
    </th>
  );
}

/* ---------- Charts ---------- */

type TipItem = { name?: string | number; value?: number | string | null; color?: string; dataKey?: string | number };

/** Recharts tooltip drawn with the theme tokens. */
export function ChartTip({
  active,
  payload,
  label,
  digits = 1,
}: {
  active?: boolean;
  payload?: ReadonlyArray<TipItem>;
  label?: string | number;
  digits?: number;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="chart-tip">
      {label !== undefined && <div className="tip-title">{label}</div>}
      {payload.map((p, i) => (
        <div key={i} className="tip-row">
          <span>
            <span className="dot" style={{ background: p.color }} />
            {p.name}
          </span>
          <strong>{typeof p.value === "number" ? num(p.value, digits) : (p.value ?? "—")}</strong>
        </div>
      ))}
    </div>
  );
}

/** Link to a person's page with avatar and name. */
export function PersonLink({
  id,
  name,
  email,
  search = "",
  avatar,
}: {
  id: number;
  name: string | null;
  email?: string | null;
  /** The person's uploaded photo (Person.avatar_url); initials without it. */
  avatar?: string | null;
  /** Query string carried to the person's page (e.g. the period being looked at). */
  search?: string;
}) {
  return (
    <div className="cell-main">
      <Avatar name={name} email={email} size="sm" src={avatar} />
      <div className="who">
        <Link href={`/members/${id}${search}`}>{name ?? email ?? `#${id}`}</Link>
      </div>
    </div>
  );
}

/* ---------- Side drawer ---------- */

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * A panel sliding in from the right for "details of one thing" (a dự án, a bot). Escape (inside
 * the panel) and a click on the backdrop close it; Tab stays inside; the page behind stops
 * scrolling; focus goes to the close button on open and back to the opener on close.
 *
 * `modal={false}` (Stetho): a panel docked beside the page instead — no backdrop, the page keeps
 * scrolling and stays clickable, Tab may leave the panel; the close button closes it, and Escape
 * does while focus is inside the panel.
 */
export function Drawer({
  title,
  onClose,
  width = 720,
  actions,
  modal = true,
  children,
}: {
  title: ReactNode;
  onClose: () => void;
  /** px, or "wide": most of the screen (tables with many columns), a strip of page left visible. */
  width?: number | "wide";
  /** Buttons shown next to the title, always in view (not scrolled away with the body). */
  actions?: ReactNode;
  /** false: docked beside the page, which stays usable (see above). */
  modal?: boolean;
  children: ReactNode;
}) {
  const closeButton = useRef<HTMLButtonElement>(null);
  const aside = useRef<HTMLElement>(null);
  const pressedBackdrop = useRef(false);
  // The latest onClose without re-running the mount effect (callers pass inline arrows).
  const close = useRef(onClose);
  close.current = onClose;
  // Fixed for the drawer's life: switching it while open would leave the page locked or not.
  const isModal = useRef(modal);
  // Unique: a page drawer can now be open beside the docked Stetho panel.
  const titleId = useId();
  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButton.current?.focus();
    const previous = document.body.style.overflow;
    if (isModal.current) document.body.style.overflow = "hidden";
    return () => {
      if (isModal.current) document.body.style.overflow = previous;
      opener?.focus();
    };
  }, []);
  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      close.current();
      return;
    }
    if (!isModal.current || e.key !== "Tab" || !aside.current) return;
    const focusable = [...aside.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  return (
    <div
      className={modal ? "side-drawer-backdrop" : "side-drawer-backdrop docked"}
      onMouseDown={(e) => {
        pressedBackdrop.current = isModal.current && e.target === e.currentTarget;
      }}
      onClick={(e) => {
        // Only a press that started on the backdrop closes: a text selection that ends there must not.
        if (pressedBackdrop.current && e.target === e.currentTarget) close.current();
        pressedBackdrop.current = false;
      }}
    >
      <aside
        ref={aside}
        className="side-drawer"
        // A docked panel is a region beside the page, not a dialog over it.
        role={modal ? "dialog" : "complementary"}
        aria-modal={modal ? "true" : undefined}
        aria-labelledby={titleId}
        style={{ width: width === "wide" ? "min(1360px, max(calc(100vw - 64px), min(100vw, 480px)))" : `min(${width}px, 100%)` }}
        onKeyDown={onKeyDown}
      >
        <div className="side-drawer-head">
          <h2 id={titleId}>{title}</h2>
          <div className="side-drawer-actions">
            {actions}
            <IconButton ref={closeButton} icon="close" label="Đóng" onClick={onClose} />
          </div>
        </div>
        <div className="side-drawer-body">{children}</div>
      </aside>
    </div>
  );
}
