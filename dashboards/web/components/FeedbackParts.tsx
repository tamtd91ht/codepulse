"use client";

import { useState } from "react";

import { Icon, IconButton } from "@/components/icons";
import { StatusDot } from "@/components/FeedbackStatusMenu";
import { Alert } from "@/components/ui";
import {
  type FeedbackDetail,
  type FeedbackMeta,
  RELATION_LABEL,
  type RelationKind,
  STATUS_LABEL,
  linkProblem,
  questionsOf,
  relationText,
  splitLinks,
} from "@/lib/feedback";
import { relative } from "@/lib/format";

/*
 * Parts of a report added by docs/specs/32 §12: its links, the answers to the questions the
 * analysis asks, the reports it is tied to, and opening a finished one again.
 */

/** What is wrong with the typed links, or null. */
export function linksProblem(meta: FeedbackMeta, text: string): string | null {
  const links = splitLinks(text);
  if (links.length > meta.links_max) return `Tối đa ${meta.links_max} link`;
  return links.map(linkProblem).find(Boolean) ?? null;
}

export function LinksField({ meta, value, onChange, disabled }: { meta: FeedbackMeta; value: string; onChange: (v: string) => void; disabled?: boolean }) {
  const problem = linksProblem(meta, value);
  const count = splitLinks(value).length;
  return (
    <label className="adm-field">
      <span className="small muted">
        Link liên quan (mỗi dòng một link{count ? `, ${count}/${meta.links_max}` : ""})
      </span>
      <textarea value={value} onChange={(e) => onChange(e.target.value)} rows={2} placeholder="https://…" disabled={disabled} aria-invalid={problem ? true : undefined} />
      {problem && <span className="small error">{problem}</span>}
    </label>
  );
}

export function LinkList({ links }: { links: string[] }) {
  if (!links.length) return null;
  return (
    <section className="fbk-links" aria-label="Link liên quan">
      <span className="eyebrow">Link ({links.length})</span>
      <ul>
        {links.map((u) => (
          <li key={u}>
            {/^https?:\/\//i.test(u) ? (
              <a href={u} target="_blank" rel="noopener noreferrer nofollow">
                {u}
              </a>
            ) : (
              u
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Questions({
  item,
  busy,
  onAnswer,
}: {
  item: FeedbackDetail;
  busy: boolean;
  onAnswer: (question: string, answer: string) => Promise<boolean>;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const [text, setText] = useState("");
  const list = questionsOf(item.result?.questions ?? [], item.answers);
  if (!list.length) return null;
  const left = list.filter((q) => !q.answer).length;
  return (
    <section className="fbk-questions" aria-label="Câu hỏi cần làm rõ">
      <span className="eyebrow">Câu hỏi cần làm rõ{left ? ` (${left} chưa trả lời)` : ""}</span>
      <ul>
        {list.map(({ question, answer }) => (
          <li key={question}>
            <strong>{question}</strong>
            {answer && open !== question && (
              <>
                <p>{answer.answer}</p>
                <span className="small muted">
                  {answer.by ?? "(không rõ)"} · {relative(answer.at)}
                </span>
              </>
            )}
            {item.can_answer && open !== question && (
              <button
                type="button"
                className="sm ghost"
                disabled={busy}
                onClick={() => {
                  setText(answer?.answer ?? "");
                  setOpen(question);
                }}
              >
                {answer ? "Sửa câu trả lời" : "Trả lời"}
              </button>
            )}
            {open === question && (
              <div className="fbk-answer">
                <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={2000} aria-label={`Trả lời: ${question}`} autoFocus />
                <div className="fbk-form-foot">
                  <button type="button" className="sm ghost" disabled={busy} onClick={() => setOpen(null)}>
                    Huỷ
                  </button>
                  <button
                    type="button"
                    className="sm"
                    disabled={busy || !text.trim()}
                    onClick={async () => {
                      if (await onAnswer(question, text.trim())) setOpen(null);
                    }}
                  >
                    Lưu câu trả lời
                  </button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Relations({
  item,
  busy,
  onAdd,
  onRemove,
}: {
  item: FeedbackDetail;
  busy: boolean;
  onAdd: (other: number, kind: RelationKind) => Promise<boolean>;
  onRemove: (id: number) => void;
}) {
  const [kind, setKind] = useState<RelationKind>("related");
  const [other, setOther] = useState("");
  const id = Number(other.trim().replace(/^#/, ""));
  const ready = Number.isInteger(id) && id > 0 && id !== item.id;
  return (
    <section className="fbk-relations" aria-label="Liên kết phản ánh">
      <span className="eyebrow">Phản ánh liên kết{item.relations.length ? ` (${item.relations.length})` : ""}</span>
      {item.relations.length > 0 && (
        <ul>
          {item.relations.map((r) => (
            <li key={r.id}>
              <span className="muted small">{relationText(r)}</span>
              <span className="fbk-id">#{r.other}</span>
              <span className="fbk-relation-title" title={r.title}>
                {r.title}
              </span>
              <span className="small muted">
                <StatusDot status={r.status} /> {STATUS_LABEL[r.status]}
              </span>
              <IconButton icon="close" label={`Bỏ liên kết với #${r.other}`} disabled={busy} onClick={() => onRemove(r.id)} />
            </li>
          ))}
        </ul>
      )}
      <form
        className="fbk-relation-add"
        onSubmit={async (e) => {
          e.preventDefault();
          if (ready && (await onAdd(id, kind))) setOther("");
        }}
      >
        <select value={kind} onChange={(e) => setKind(e.target.value as RelationKind)} aria-label="Kiểu liên kết">
          {(Object.keys(RELATION_LABEL) as RelationKind[]).map((k) => (
            <option key={k} value={k}>
              {RELATION_LABEL[k]}
            </option>
          ))}
        </select>
        <input value={other} onChange={(e) => setOther(e.target.value)} placeholder="#mã" inputMode="numeric" aria-label="Mã phản ánh" />
        <button type="submit" className="sm" disabled={busy || !ready}>
          Liên kết
        </button>
      </form>
    </section>
  );
}

export function Reopen({ item, busy, onReopen }: { item: FeedbackDetail; busy: boolean; onReopen: (reason: string) => Promise<boolean> }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  if (item.status !== "done") return null;
  return (
    <section className="fbk-reply" aria-label="Phát hành">
      <div className="small">
        <Icon name="checkCircle" size={12} /> Phát hành: {item.done_version ?? "chưa ghi"} · Nghiệm thu: {item.accepted_by ?? "chưa ghi"}
      </div>
      {item.can_reopen && !open && (
        <button type="button" className="sm ghost" disabled={busy} onClick={() => setOpen(true)}>
          Chưa đạt, mở lại
        </button>
      )}
      {open && (
        <div className="fbk-answer">
          <label className="adm-field">
            <span className="small muted">Tiêu chí nào chưa đạt (ít nhất 10 ký tự)</span>
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={1000} autoFocus />
          </label>
          <Alert tone="info">Phản ánh về lại “{STATUS_LABEL.accepted}”; lý do được ghi vào ghi chú.</Alert>
          <div className="fbk-form-foot">
            <button type="button" className="sm ghost" disabled={busy} onClick={() => setOpen(false)}>
              Huỷ
            </button>
            <button
              type="button"
              className="sm"
              disabled={busy || reason.trim().length < 10}
              onClick={async () => {
                if (await onReopen(reason.trim())) {
                  setOpen(false);
                  setReason("");
                }
              }}
            >
              Mở lại
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
