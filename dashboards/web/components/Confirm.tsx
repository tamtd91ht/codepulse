"use client";

/**
 * Asking before something is deleted or overwritten (docs/specs/38 §3), in the app's own dialog.
 * The way out is chosen first: Enter and Escape never do the thing asked about.
 */

import { type ReactNode, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";

import { Modal } from "@/components/CriteriaParts";

/** What a large deletion asks to be typed. */
const WORD = "XOA";
const typed = (value: string) =>
  value
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .trim()
    .toUpperCase() === WORD;

export interface Question {
  title: string;
  body?: ReactNode;
  /** On the button: what it does, with how many. */
  action: string;
  /** Default true: something goes. */
  danger?: boolean;
  /** Not possible now; `body` says why. */
  blocked?: boolean;
  /** Much goes with it: `XOA` is typed first. */
  strong?: boolean;
  input?: { label: string; value?: string; min?: number; max?: number; multiline?: boolean };
  /** `body` and `strong` hold only while it is ticked. */
  choice?: { label: string; hint?: string; on?: boolean; body?: ReactNode; strong?: boolean };
}
export interface Answer {
  text: string;
  choice: boolean;
}

export function ConfirmModal({
  question: q,
  busy,
  onClose,
  onAnswer,
}: {
  question: Question;
  busy?: boolean;
  onClose: () => void;
  onAnswer: (answer: Answer) => void;
}) {
  const [text, setText] = useState(q.input?.value ?? "");
  const [word, setWord] = useState("");
  const [choice, setChoice] = useState(q.choice?.on ?? false);
  const cancel = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const danger = q.danger ?? true;
  const strong = q.strong || (choice && q.choice?.strong);
  const id = useId();
  // After the dialog's own choice of what to focus.
  useEffect(() => {
    (field.current ?? cancel.current)?.focus();
  }, []);
  const ready = !busy && !q.blocked && (!strong || typed(word)) && text.trim().length >= (q.input?.min ?? (q.input ? 1 : 0));
  const answer = () => ready && onAnswer({ text: text.trim(), choice });
  return (
    <Modal
      title={q.title}
      onClose={onClose}
      busy={busy}
      width={480}
      footer={
        <>
          <button ref={cancel} type="button" className="ghost" disabled={busy} onClick={onClose}>
            Huỷ
          </button>
          <button type="button" className={danger ? "danger" : "primary"} disabled={!ready} onClick={answer}>
            {busy ? "Đang làm…" : q.action}
          </button>
        </>
      }
    >
      <div className="stack">
        {q.body}
        {q.input && (
          <label className="adm-field">
            <span className="small muted">{q.input.label}</span>
            {q.input.multiline ? (
              <textarea ref={field} rows={3} value={text} maxLength={q.input.max ?? 1000} disabled={busy} onChange={(e) => setText(e.target.value)} />
            ) : (
              <input
                ref={field}
                value={text}
                maxLength={q.input.max ?? 300}
                disabled={busy}
                onChange={(e) => setText(e.target.value)}
                // A name typed is saved with Enter; a deletion never is.
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !danger) answer();
                }}
              />
            )}
          </label>
        )}
        {q.choice && (
          <label className="gen-radio">
            <input type="checkbox" checked={choice} disabled={busy} onChange={(e) => setChoice(e.target.checked)} />
            <span>
              {q.choice.label}
              {q.choice.hint && <span className="small muted">{q.choice.hint}</span>}
            </span>
          </label>
        )}
        {choice && q.choice?.body}
        {strong && (
          <label className="adm-field" htmlFor={id}>
            <span className="small muted">
              Gõ <strong>{WORD}</strong> để xác nhận
            </span>
            <input id={id} value={word} maxLength={10} autoComplete="off" disabled={busy} onChange={(e) => setWord(e.target.value)} />
          </label>
        )}
      </div>
    </Modal>
  );
}

/* One question at a time, asked from anywhere under a page that shows <ConfirmHost />. */
let asked: { q: Question; settle: (answer: Answer | null) => void; at: number } | null = null;
let count = 0;
const listeners = new Set<() => void>();
const tell = () => listeners.forEach((l) => l());

/** What was answered, or null when the person thought better of it. */
export function ask(q: Question): Promise<Answer | null> {
  asked?.settle(null);
  if (!listeners.size) return Promise.resolve(null); // nobody shows it: the page was left
  return new Promise((resolve) => {
    asked = {
      q,
      at: ++count,
      settle: (answer) => {
        asked = null;
        tell();
        resolve(answer);
      },
    };
    tell();
  });
}

let where: string | null = null;
/** Where the person is; a question prepared somewhere else is not asked any more. */
export const standing = () => where;

/** `scope`: what the questions are about (the dự án and the tab). Moving on drops them. */
export function ConfirmHost({ scope }: { scope: string }) {
  const now = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
    () => null,
  );
  // Left with the page: nobody can answer it any more.
  useEffect(() => {
    where = scope;
    return () => {
      where = null;
      asked?.settle(null);
    };
  }, [scope]);
  if (!now) return null;
  // Over an open drawer, which is a layer of its own.
  return createPortal(
    <div className="confirm-layer">
      <ConfirmModal key={now.at} question={now.q} onClose={() => now.settle(null)} onAnswer={now.settle} />
    </div>,
    document.body,
  );
}
