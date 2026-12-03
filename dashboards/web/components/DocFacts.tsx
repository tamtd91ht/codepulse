"use client";

import { useId, useState } from "react";

import { Icon } from "@/components/icons";
import { MultiSelect } from "@/components/MultiSelect";
import { useApi } from "@/lib/api";
import { DOC_CODE_MAX, DOC_CODE_RE, DOC_LABEL_MAX, DOC_LABELS_MAX, type DocFacts, type DocLabels, type DocProject } from "@/lib/docs";

/*
 * The optional facts of a document (docs/specs/29 §19): the other dự án it is made for, its
 * code, the kinds it is and its labels. Used by the add dialog, the editor and "Thông tin tài
 * liệu". Code, kinds and labels sit under "Nâng cao": nothing there has to be filled in.
 */

/** The other dự án a new document is made for, besides the one it is added in (its home). */
export function ProjectsField({ homeId, homeName, value, onChange, disabled }: { homeId: number; homeName?: string; value: number[]; onChange: (ids: number[]) => void; disabled?: boolean }) {
  const projects = useApi<DocProject[]>("/docs/projects");
  const others = (projects.data ?? []).filter((p) => p.id !== homeId);
  return (
    <div className="adm-field">
      <span className="small muted">Dùng cho dự án</span>
      <div className="doc-projects">
        <span className="chip small" title="Dự án gốc: nơi tài liệu được thêm; chỉ dự án gốc xoá được tài liệu">
          {homeName || (projects.data ?? []).find((p) => p.id === homeId)?.name || "Dự án hiện tại"} · gốc
        </span>
        <MultiSelect<number>
          label="Dự án dùng chung"
          options={others.map((p) => ({ value: p.id, label: p.name, disabled: !p.can_edit, note: p.can_edit ? undefined : "Bạn không có quyền sửa tài liệu của dự án này" }))}
          value={value}
          onChange={onChange}
          empty={projects.error ? "Không tải được danh sách dự án" : !projects.data ? "Đang tải…" : others.length ? "+ Thêm dự án dùng chung" : "Không có dự án khác"}
          placeholder="Tìm dự án…"
          unit="dự án khác"
          disabled={disabled || !others.length}
        />
      </div>
    </div>
  );
}

/** Words picked one by one into chips: Enter or a comma adds, Backspace on an empty box removes
 * the last; `suggest` are offered while typing. The same word twice (whatever the case) is one. */
export function LabelInput({
  label,
  value,
  onChange,
  suggest,
  placeholder,
  hash,
  disabled,
}: {
  label: string;
  value: string[];
  onChange: (next: string[]) => void;
  suggest: string[];
  placeholder: string;
  /** Shown as #label (labels), not as a plain chip (kinds). */
  hash?: boolean;
  disabled?: boolean;
}) {
  const [text, setText] = useState("");
  const listId = useId();
  const full = value.length >= DOC_LABELS_MAX;
  const has = (s: string) => value.some((v) => v.toLowerCase() === s.toLowerCase());
  const add = (raw: string) => {
    const words = raw
      .split(",")
      .map((s) => s.replace(/\s+/g, " ").trim().replace(/^#+/, "").trim().slice(0, DOC_LABEL_MAX))
      .filter(Boolean);
    const next = [...value];
    for (const w of words) if (next.length < DOC_LABELS_MAX && !next.some((v) => v.toLowerCase() === w.toLowerCase())) next.push(w);
    if (next.length !== value.length) onChange(next);
    setText("");
  };
  const open = suggest.filter((s) => !has(s));
  return (
    <div className="adm-field">
      <span className="small muted">{label}</span>
      <div className={`doc-labels${disabled ? " disabled" : ""}`}>
        {value.map((v) => (
          <span key={v} className={hash ? "tag" : "chip small"}>
            {hash ? `#${v}` : v}
            <button type="button" className="doc-label-x" aria-label={`Bỏ ${v}`} disabled={disabled} onClick={() => onChange(value.filter((x) => x !== v))}>
              <Icon name="close" size={12} />
            </button>
          </span>
        ))}
        <input
          value={text}
          list={listId}
          maxLength={DOC_LABEL_MAX}
          disabled={disabled || full}
          aria-label={label}
          placeholder={full ? `Tối đa ${DOC_LABELS_MAX} mục` : value.length ? "" : placeholder}
          onChange={(e) => {
            const v = e.target.value;
            // Picked from the suggestions (the browser replaces the text: not a typed character,
            // not an IME composition, not a paste), or a comma typed.
            const how = (e.nativeEvent as InputEvent).inputType as string | undefined;
            const picked = open.includes(v) && (how === undefined || how === "insertReplacementText");
            if (v.includes(",") || picked) add(v);
            else setText(v);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && text.trim()) {
              e.preventDefault();
              e.stopPropagation();
              add(text);
            } else if (e.key === "Backspace" && !text && value.length) onChange(value.slice(0, -1));
          }}
          onBlur={() => text.trim() && add(text)}
        />
        <datalist id={listId}>
          {open.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
      </div>
    </div>
  );
}

export const emptyFacts: DocFacts = { code: "", doc_types: [], tags: [] };

/** Why a typed code is refused, or null. */
export function codeError(code: string): string | null {
  const c = code.trim();
  if (!c) return null;
  if (c.length > DOC_CODE_MAX) return `Mã tối đa ${DOC_CODE_MAX} ký tự.`;
  return DOC_CODE_RE.test(c) ? null : "Mã chỉ gồm chữ không dấu, số và . _ - / (bắt đầu bằng chữ hoặc số).";
}

/** Code, kinds and labels. `plain`: the three fields as they are (the document's own info
 * dialog); otherwise folded under "Nâng cao", open when something is already filled in. */
export function FactsFields({ value, onChange, disabled, plain, codeNote }: { value: DocFacts; onChange: (next: DocFacts) => void; disabled?: boolean; plain?: boolean; codeNote?: string }) {
  const labels = useApi<DocLabels>("/docs/labels");
  const filled = (value.code.trim() ? 1 : 0) + value.doc_types.length + value.tags.length;
  // Open from the start when something is filled in; after that it is the reader's to fold.
  const [open, setOpen] = useState(filled > 0);
  const bad = codeError(value.code);
  const fields = (
    <div className="doc-facts-grid">
      <label className="adm-field">
        <span className="small muted">Mã tài liệu</span>
        <input
          value={value.code}
          maxLength={DOC_CODE_MAX}
          disabled={disabled}
          spellCheck={false}
          placeholder="Ví dụ: OMICX-SRS-001"
          aria-invalid={Boolean(bad)}
          onChange={(e) => onChange({ ...value, code: e.target.value })}
        />
        {bad ? <span className="small error">{bad}</span> : codeNote ? <span className="small muted">{codeNote}</span> : null}
      </label>
      <LabelInput
        label="Loại tài liệu (có thể nhiều)"
        value={value.doc_types}
        onChange={(doc_types) => onChange({ ...value, doc_types })}
        suggest={labels.data?.doc_types ?? []}
        placeholder="SRS, Biên bản họp… (Enter để thêm)"
        disabled={disabled}
      />
      <LabelInput
        label="Nhãn / tag (có thể nhiều)"
        value={value.tags}
        onChange={(tags) => onChange({ ...value, tags })}
        suggest={labels.data?.tags ?? []}
        placeholder="thanh toán, sprint 12… (Enter để thêm)"
        hash
        disabled={disabled}
      />
    </div>
  );
  if (plain) return fields;
  return (
    <details className="doc-advanced" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <Icon name="chevronDown" size={14} /> Nâng cao <span className="muted small">· mã, loại, nhãn (không bắt buộc){filled ? ` · đã điền ${filled}` : ""}</span>
      </summary>
      {fields}
    </details>
  );
}

/** The facts as the API takes them (an empty code is none). */
export function factsBody(f: DocFacts): { code: string | null; doc_types: string[]; tags: string[] } {
  return { code: f.code.trim() || null, doc_types: f.doc_types, tags: f.tags };
}

export function factsChanged(f: DocFacts, doc: { code?: string | null; doc_types?: string[]; tags?: string[] }): boolean {
  const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);
  return f.code.trim() !== (doc.code ?? "") || !same(f.doc_types, doc.doc_types ?? []) || !same(f.tags, doc.tags ?? []);
}
