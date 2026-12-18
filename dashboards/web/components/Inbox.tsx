"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  createContext,
  type CSSProperties,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { mutate as mutateGlobal } from "swr";

import { Icon, type IconName, IconButton } from "@/components/icons";
import { Skeleton } from "@/components/ui";
import { api } from "@/lib/api";
import { relative } from "@/lib/format";
import type { InboxNote, InboxPage, InboxUnread, NoteGroup, NotificationKind } from "@/lib/types";

/*
 * In-app notifications (docs/specs/24): the bell, the toasts and the live stream.
 * The stream is Server-Sent Events on /api/v1/inbox/stream; the browser reconnects on its own
 * and the server replays what it missed (Last-Event-ID). The unread count is also re-read on
 * every (re)connect and every few minutes, so a lost push only delays the badge.
 */

const RECENT = 15;
const TOAST_MS = 6000;
const MAX_TOASTS = 3;
const POLL_MS = 3 * 60 * 1000;

export const KIND_LABEL: Record<NotificationKind, string> = {
  review_done: "Review xong",
  review_failed: "Review lỗi",
  finding_closed: "Đóng finding",
  dispute_new: "Khiếu nại mới",
  dispute_decided: "Khiếu nại đã xử lý",
  dispute_update: "Khiếu nại được cập nhật",
  "task.assigned": "Được giao task",
  "task.mentioned": "Được nhắc trong task",
  "task.commented": "Bình luận task",
  "task.status": "Task đổi trạng thái",
  "task.retest": "Cần chạy lại test",
  "task.unblocked": "Hết bị chặn",
  "task.review": "MR chờ review",
  "task.test_failed": "Testcase Failed",
  "task.remind": "Nhắc việc",
  "task.alert": "Cảnh báo task",
  "task.incident": "Sự cố",
  "task.digest": "Tóm tắt task",
  "task.summary": "Tóm tắt cuối ngày",
  "system.long_transaction": "Transaction DB chạy lâu",
  "feedback.status": "Phản ánh",
};

const KIND_ICON: Record<NotificationKind, IconName> = {
  review_done: "review",
  review_failed: "alertCircle",
  finding_closed: "checkCircle",
  dispute_new: "scale",
  dispute_decided: "scale",
  dispute_update: "scale",
  "task.assigned": "user",
  "task.mentioned": "bell",
  "task.commented": "edit",
  "task.status": "flag",
  "task.retest": "history",
  "task.unblocked": "checkCircle",
  "task.review": "review",
  "task.test_failed": "alertCircle",
  "task.remind": "calendar",
  "task.alert": "alert",
  "task.incident": "alert",
  "task.digest": "inbox",
  "task.summary": "calendar",
  "system.long_transaction": "alert",
  "feedback.status": "message",
};

/** Lists that change with an event, re-read when it arrives (SWR keys are API paths). */
const REFRESH: Record<NotificationKind, string[]> = {
  review_done: ["/reviews", "/activity"],
  review_failed: ["/reviews", "/activity"],
  finding_closed: ["/close-requests", "/reviews"],
  dispute_new: ["/disputes"],
  dispute_decided: ["/disputes", "/reviews"],
  dispute_update: ["/disputes"],
  "task.assigned": ["/tasks"],
  "task.mentioned": ["/tasks"],
  "task.commented": ["/tasks"],
  "task.status": ["/tasks"],
  "task.retest": ["/tasks"],
  "task.unblocked": ["/tasks"],
  "task.review": ["/tasks"],
  "task.test_failed": ["/tasks"],
  "task.incident": ["/tasks"],
  "task.remind": ["/tasks"],
  "task.alert": ["/tasks"],
  "task.digest": ["/tasks"],
  "task.summary": ["/tasks"],
  "system.long_transaction": ["/admin/db/transactions"],
  "feedback.status": ["/feedback"],
};

/** The bell's filter: one busy group (task updates, mostly) must not bury the others. The
 * split is the server's (`group_of` in app/notifications/inbox.py): each note carries its group. */
export type BellFilter = NoteGroup | "all";
export const GROUP_LABEL: Record<NoteGroup, string> = {
  review: "Review",
  dispute: "Khiếu nại",
  task: "Task",
  auto: "Nhắc & cảnh báo",
  other: "Khác",
};
const GROUPS = Object.keys(GROUP_LABEL) as NoteGroup[];
const NO_UNREAD: Record<NoteGroup, number> = { review: 0, dispute: 0, task: 0, auto: 0, other: 0 };

type Toast = InboxNote & { key: number };

interface InboxState {
  unread: number;
  unreadBy: Record<NoteGroup, number>;
  /** The bell's list and the filter it was read with. */
  recent: InboxNote[] | null;
  filter: BellFilter;
  recentError: string | null;
  /** Reads the bell's list; `filter` switches it to another group (or back to all) first. */
  loadRecent: (filter?: BellFilter) => Promise<void>;
  /** `ids`: those; `group`: every unread one of that group; neither: every unread one. */
  markRead: (ids?: number[], group?: NoteGroup) => Promise<void>;
  /** "Tạm ẩn 1 ngày" (docs/specs/31 §20.5): out of the unread list until tomorrow. */
  snooze: (id: number) => Promise<void>;
  /** Pages showing the history apply live changes too. */
  subscribe: (listener: (note: InboxNote) => void) => () => void;
  /** ... and what was marked read from elsewhere (the bell, a toast). */
  subscribeRead: (listener: (read: ReadMark) => void) => () => void;
}

/** What a mark read covered: those ids, else every unread row of the group, else every one. */
export interface ReadMark {
  ids?: number[];
  group?: NoteGroup;
}
export function isMarked(note: InboxNote, read: ReadMark): boolean {
  return read.ids ? read.ids.includes(note.id) : !read.group || note.group === read.group;
}

const InboxContext = createContext<InboxState | null>(null);

export function useInbox(): InboxState | null {
  return useContext(InboxContext);
}

/** `enabled`: signed in (the shell renders before /auth/me answers; nothing connects until then). */
export function InboxProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const [unread, setUnread] = useState(0);
  const [unreadBy, setUnreadBy] = useState(NO_UNREAD);
  const [recent, setRecent] = useState<InboxNote[] | null>(null);
  const [filter, setFilter] = useState<BellFilter>("all");
  const filterRef = useRef<BellFilter>("all"); // the live stream and late answers read it
  const [recentError, setRecentError] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const listeners = useRef(new Set<(note: InboxNote) => void>());
  const readListeners = useRef(new Set<(read: ReadMark) => void>());

  // Answers come back in any order. Counts are whole numbers from the server, each request
  // numbered when sent: one older than the last applied is dropped.
  const countSeq = useRef(0);
  const countApplied = useRef(0);
  const setCounts = useCallback((r: InboxUnread, ticket: number) => {
    if (ticket < countApplied.current) return;
    countApplied.current = ticket;
    setUnread(r.unread);
    setUnreadBy({ ...NO_UNREAD, ...r.unread_by });
  }, []);

  const refreshCount = useCallback(async () => {
    const ticket = ++countSeq.current;
    try {
      setCounts(await api.get<InboxUnread>("/inbox/unread-count"), ticket);
    } catch {
      /* the badge keeps its last value */
    }
  }, [setCounts]);

  // The bell's list: only the last request sent is applied, and one read while the rows
  // changed under it (a mark read, a snooze, a live note) is read again, not shown.
  const loadSeq = useRef(0);
  const changes = useRef(0);
  const writing = useRef(0); // mark read / snooze still on their way
  const reloadOwed = useRef(false);
  const loadRecent = useCallback(
    async (next?: BellFilter) => {
      if (next !== undefined && next !== filterRef.current) {
        filterRef.current = next;
        setFilter(next);
        setRecent(null); // the other group's rows are not this one's
      }
      const asked = filterRef.current;
      const seq = ++loadSeq.current;
      const before = changes.current;
      const ticket = ++countSeq.current;
      setRecentError(null);
      try {
        const page = await api.get<InboxPage>(`/inbox?limit=${RECENT}${asked === "all" ? "" : `&group=${asked}`}`);
        if (seq !== loadSeq.current) return; // a newer read is on its way
        if (changes.current !== before) {
          // Once the write has answered (its rows are saved by then), or at once for a live note.
          if (writing.current > 0) reloadOwed.current = true;
          else void loadRecent();
          return;
        }
        setRecent(page.items);
        setCounts(page, ticket);
      } catch (e) {
        if (seq !== loadSeq.current) return;
        setRecentError(e instanceof Error ? e.message : "Không tải được thông báo");
      }
    },
    [setCounts],
  );

  /** After a mark read / snooze answered: the read it overtook, or a failed write, reloads. */
  const written = useCallback(
    (failed: boolean) => {
      writing.current -= 1;
      if (writing.current > 0) return;
      if (failed || reloadOwed.current) {
        reloadOwed.current = false;
        void loadRecent(); // the rows as they are saved (also undoes a failed optimistic mark)
      }
    },
    [loadRecent],
  );

  const markRead = useCallback(
    async (ids?: number[], group?: NoteGroup) => {
      const now = new Date().toISOString();
      const read: ReadMark = { ids, group };
      setRecent((list) => list?.map((n) => (isMarked(n, read) ? { ...n, read_at: n.read_at ?? now } : n)) ?? list);
      for (const listener of readListeners.current) listener(read);
      changes.current += 1;
      writing.current += 1;
      const ticket = ++countSeq.current;
      let failed = false;
      try {
        setCounts(await api.post<InboxUnread>("/inbox/read", ids ? { ids } : group ? { group } : {}), ticket);
      } catch {
        failed = true;
      }
      written(failed);
    },
    [setCounts, written],
  );

  const snooze = useCallback(
    async (id: number) => {
      const until = new Date(Date.now() + 24 * 3600 * 1000).toISOString();
      setRecent((list) => list?.map((n) => (n.id === id ? { ...n, snoozed_until: until } : n)) ?? list);
      changes.current += 1;
      writing.current += 1;
      const ticket = ++countSeq.current;
      let failed = false;
      try {
        setCounts(await api.post<InboxUnread & { snoozed_until: string }>("/inbox/snooze", { ids: [id] }), ticket);
      } catch {
        failed = true;
      }
      written(failed);
    },
    [setCounts, written],
  );

  const dismiss = useCallback((key: number) => setToasts((list) => list.filter((t) => t.key !== key)), []);

  useEffect(() => {
    if (!enabled) return;
    void refreshCount();
    let source: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let recount: ReturnType<typeof setTimeout> | undefined;
    let closed = false;
    let lastId = 0; // the newest id known: a reconnect of ours asks for what came after it
    // A grouped task update (§20.5) comes again with the same id and a newer updated_at: shown
    // again, but the badge counts a row once.
    const seen = new Set<string>();
    const known = new Set<number>();

    const connect = () => {
      if (closed) return;
      source = new EventSource(`/api/v1/inbox/stream${lastId ? `?after=${lastId}` : ""}`);
      source.addEventListener("ready", (event) => {
        const id = Number((event as MessageEvent).lastEventId);
        if (Number.isFinite(id)) lastId = Math.max(lastId, id);
        void refreshCount();
      });
      source.addEventListener("notification", (event) => {
        let note: InboxNote;
        try {
          note = JSON.parse((event as MessageEvent<string>).data) as InboxNote;
        } catch {
          return;
        }
        const stamp = `${note.id}|${note.updated_at ?? ""}`;
        if (seen.has(stamp)) return;
        seen.add(stamp);
        lastId = Math.max(lastId, note.id);
        const again = known.has(note.id);
        known.add(note.id);
        // The counts are read again, not added to here: a count read just before or after the
        // push may or may not hold this note already (a +1 would count it twice, or lose it).
        if (!note.read_at && !again) {
          clearTimeout(recount);
          recount = setTimeout(() => void refreshCount(), 250);
        }
        changes.current += 1; // a list being read right now may miss this note: read again
        // The bell's list keeps its filter: a note of another group only moves that group's count.
        if (filterRef.current === "all" || filterRef.current === note.group)
          setRecent((list) => (list ? [note, ...list.filter((n) => n.id !== note.id)].slice(0, RECENT) : list));
        setToasts((list) => [...list, { ...note, key: note.id }].slice(-MAX_TOASTS));
        for (const listener of listeners.current) listener(note);
        const prefixes = REFRESH[note.kind] ?? [];
        void mutateGlobal((key) => typeof key === "string" && prefixes.some((p) => key.startsWith(p)));
      });
      source.onerror = () => {
        // A refused stream (signed out, server restarting) is closed by the browser: try later.
        if (source?.readyState === EventSource.CLOSED) {
          source.close();
          retry = setTimeout(connect, 30_000);
        }
      };
    };
    connect();
    const poll = setInterval(() => void refreshCount(), POLL_MS);
    return () => {
      closed = true;
      source?.close();
      clearTimeout(retry);
      clearTimeout(recount);
      clearInterval(poll);
    };
  }, [enabled, refreshCount]);

  const subscribe = useCallback((listener: (note: InboxNote) => void) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);

  const subscribeRead = useCallback((listener: (read: ReadMark) => void) => {
    readListeners.current.add(listener);
    return () => {
      readListeners.current.delete(listener);
    };
  }, []);

  const value = useMemo(
    () => ({ unread, unreadBy, recent, filter, recentError, loadRecent, markRead, snooze, subscribe, subscribeRead }),
    [unread, unreadBy, recent, filter, recentError, loadRecent, markRead, snooze, subscribe, subscribeRead],
  );
  return (
    <InboxContext.Provider value={enabled ? value : null}>
      {children}
      <Toasts toasts={toasts} onDismiss={dismiss} onOpen={(n) => void markRead([n.id])} />
    </InboxContext.Provider>
  );
}

function ToneMark({ note }: { note: InboxNote }) {
  return (
    <span className={`note-mark tone-${note.tone}`} aria-hidden="true">
      <Icon name={KIND_ICON[note.kind] ?? "info"} size={14} />
    </span>
  );
}

function Toasts({
  toasts,
  onDismiss,
  onOpen,
}: {
  toasts: Toast[];
  onDismiss: (key: number) => void;
  onOpen: (note: InboxNote) => void;
}) {
  return (
    <div className="toasts" role="region" aria-label="Thông báo mới" aria-live="polite">
      {toasts.map((t) => (
        <ToastItem key={t.key} toast={t} onDismiss={onDismiss} onOpen={onOpen} />
      ))}
    </div>
  );
}

function ToastItem({
  toast,
  onDismiss,
  onOpen,
}: {
  toast: Toast;
  onDismiss: (key: number) => void;
  onOpen: (note: InboxNote) => void;
}) {
  const router = useRouter();
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = setTimeout(() => onDismiss(toast.key), TOAST_MS);
    return () => clearTimeout(timer);
  }, [paused, toast.key, onDismiss]);
  const open = () => {
    onOpen(toast);
    onDismiss(toast.key);
    if (toast.link) router.push(toast.link);
  };
  return (
    <div
      className={`toast tone-${toast.tone}`}
      role="status"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <ToneMark note={toast} />
      <button type="button" className="toast-main" onClick={open}>
        <span className="toast-kind">{KIND_LABEL[toast.kind]}</span>
        <span className="toast-title">{toast.title}</span>
        {toast.body && <span className="toast-body">{toast.body}</span>}
      </button>
      <IconButton icon="close" label="Đóng thông báo" size={14} onClick={() => onDismiss(toast.key)} />
    </div>
  );
}

export function isSnoozed(note: InboxNote, now = Date.now()): boolean {
  return !!note.snoozed_until && new Date(note.snoozed_until).getTime() > now;
}

/** One notification as a row: in the bell's panel and on the history page. `onSnooze` adds the
 * "Tạm ẩn 1 ngày" action next to an unread row (docs/specs/31 §20.5). */
export function NoteRow({
  note,
  onOpen,
  compact,
  onSnooze,
}: {
  note: InboxNote;
  onOpen: (note: InboxNote) => void;
  compact?: boolean;
  onSnooze?: (note: InboxNote) => void;
}) {
  const content = (
    <>
      <ToneMark note={note} />
      <span className="note-text">
        <span className="note-title">{note.title}</span>
        {note.body && <span className={`note-body${compact ? " clamp" : ""}`}>{note.body}</span>}
        <span className="note-meta">
          {KIND_LABEL[note.kind]}
          {note.created_at && <> · {relative(note.created_at)}</>}
        </span>
      </span>
      {!note.read_at && <span className="note-dot" role="img" aria-label="Chưa đọc" />}
    </>
  );
  const className = `note-row${note.read_at ? "" : " unread"}`;
  const row = note.link ? (
    <Link href={note.link} className={className} onClick={() => onOpen(note)}>
      {content}
    </Link>
  ) : (
    <button type="button" className={className} onClick={() => onOpen(note)}>
      {content}
    </button>
  );
  if (!onSnooze || note.read_at || isSnoozed(note)) return row;
  return (
    <div className="nr-wrap">
      {row}
      <IconButton icon="moon" label="Tạm ẩn 1 ngày" size={14} className="nr-snooze" onClick={() => onSnooze(note)} />
    </div>
  );
}

const PANEL_W = 380;

/** The bell: the unread count, and the latest notifications in a panel next to it. */
export function NotificationBell({ className }: { className?: string }) {
  const inbox = useInbox();
  const [open, setOpen] = useState(false);
  const [style, setStyle] = useState<CSSProperties>({});
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const place = useCallback(() => {
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(PANEL_W, vw - 24);
    // The bell lives in the top bar: the panel opens below it, right-aligned to it.
    setStyle({
      width,
      left: Math.max(12, Math.min(rect.right - width, vw - width - 12)),
      top: rect.bottom + 8,
      maxHeight: Math.min(560, vh - rect.bottom - 20),
    });
  }, []);

  useEffect(() => {
    if (!open) return;
    place();
    void inbox?.loadRecent("all"); // every opening starts on "Tất cả"
    // Focus moves into the panel (its first control); Esc returns it to the bell.
    requestAnimationFrame(() => panelRef.current?.querySelector<HTMLElement>("a, button")?.focus());
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (!panelRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false);
    };
    // Tabbing out of the panel closes it, so it never stays open behind the focus.
    const onFocus = (e: FocusEvent) => {
      const target = e.target as Node;
      if (!panelRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false);
    };
    window.addEventListener("focusin", onFocus);
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("focusin", onFocus);
      window.removeEventListener("resize", place);
    };
    // loadRecent is stable; this runs when the panel opens.
  }, [open, place]);

  if (!inbox) return null;
  const { unread, unreadBy, filter, recentError } = inbox;
  const unreadHere = filter === "all" ? unread : unreadBy[filter];
  // Snoozed rows stay on the history page, out of the bell until their time (§20.5).
  const recent = inbox.recent?.filter((n) => n.read_at || !isSnoozed(n)) ?? null;
  const label = unread ? `Thông báo, ${unread} chưa đọc` : "Thông báo";
  return (
    <>
      <span className="bell">
        <IconButton
          icon="bell"
          label={label}
          ref={buttonRef}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={className}
        />
        {unread > 0 && (
          <span className="bell-count" aria-hidden="true">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </span>
      {/* Portalled: the top bar's backdrop-filter would otherwise become the panel's containing
          block and shift its viewport coordinates by the sidebar's width. */}
      {open && createPortal(
        <div className="bell-panel" role="dialog" aria-label="Thông báo" ref={panelRef} style={style}>
          <div className="bell-head">
            <strong>Thông báo</strong>
            <span className="muted small">{unread ? `${unread} chưa đọc` : "Đã đọc hết"}</span>
            <span style={{ flex: 1 }} />
            {unreadHere > 0 && (
              <button
                type="button"
                className="link sm"
                onClick={() => {
                  void inbox.markRead(undefined, filter === "all" ? undefined : filter);
                  // This button goes away with the last unread row: the focus stays in the panel.
                  panelRef.current?.querySelector<HTMLElement>(".bell-tab.on")?.focus();
                }}
              >
                {filter === "all" ? "Đánh dấu đã đọc tất cả" : `Đánh dấu đã đọc ${GROUP_LABEL[filter]}`}
              </button>
            )}
          </div>
          <div className="bell-filter" role="group" aria-label="Lọc theo loại">
            {(["all", ...GROUPS] as BellFilter[]).map((g) => {
              const count = g === "all" ? unread : unreadBy[g];
              return (
                <button
                  key={g}
                  type="button"
                  className={`bell-tab${filter === g ? " on" : ""}`}
                  aria-pressed={filter === g}
                  onClick={() => void inbox.loadRecent(g)}
                >
                  {g === "all" ? "Tất cả" : GROUP_LABEL[g]}
                  {count > 0 && (
                    <>
                      <span className="bell-tab-count" aria-hidden="true">
                        {count > 99 ? "99+" : count}
                      </span>
                      <span className="sr-only">, {count} chưa đọc</span>
                    </>
                  )}
                </button>
              );
            })}
          </div>
          <div className="bell-list" aria-live="polite" aria-busy={recent === null && !recentError}>
            {recentError ? (
              <p className="bell-empty error">
                {recentError}{" "}
                <button type="button" className="link sm" onClick={() => void inbox.loadRecent()}>
                  Thử lại
                </button>
              </p>
            ) : recent === null ? (
              <div className="bell-loading" role="status" aria-label="Đang tải">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} height={44} />
                ))}
              </div>
            ) : recent.length === 0 ? (
              <p className="bell-empty muted small">
                {filter === "all" ? "Chưa có thông báo nào." : `Chưa có thông báo loại ${GROUP_LABEL[filter]}.`}
              </p>
            ) : (
              recent.map((n) => (
                <NoteRow
                  key={n.id}
                  note={n}
                  compact
                  onSnooze={(note) => void inbox.snooze(note.id)}
                  onOpen={(note) => {
                    if (!note.read_at) void inbox.markRead([note.id]);
                    setOpen(false);
                  }}
                />
              ))
            )}
          </div>
          <div className="bell-foot">
            <Link href="/notifications" onClick={() => setOpen(false)}>
              Xem tất cả thông báo
            </Link>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
