"use client";

/** The test case template: its codes, kinds, priorities, columns and conventions (docs/specs/38 §10). */

import { Icon } from "@/components/icons";
import { PRIORITY } from "@/lib/docstudio";
import { CASE_COLUMNS, CASE_TYPES, type CaseTemplate } from "@/lib/docstudioMake";

function Chips<T extends string>({ label, all, on, onChange }: { label: string; all: { value: T; label: string }[]; on: readonly string[]; onChange: (next: T[]) => void }) {
  return (
    <div className="adm-field">
      <span className="small muted">{label}</span>
      <div className="filter-chips" role="group" aria-label={label}>
        {all.map((o) => {
          const active = on.includes(o.value);
          return (
            <button
              key={o.value}
              type="button"
              className={`fchip${active ? " active" : ""}`}
              aria-pressed={active}
              disabled={active && on.length === 1}
              onClick={() => onChange(all.filter((a) => (a.value === o.value ? !active : on.includes(a.value))).map((a) => a.value))}
            >
              {o.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function CaseTemplateForm({ value, onChange }: { value: CaseTemplate; onChange: (next: CaseTemplate) => void }) {
  const set = (part: Partial<CaseTemplate>) => onChange({ ...value, ...part });
  const move = (at: number, by: number) => {
    const next = [...value.columns];
    [next[at], next[at + by]] = [next[at + by], next[at]];
    set({ columns: next });
  };
  const named = (c: string) => CASE_COLUMNS.find((k) => k.value === c)?.label ?? c;
  const off = CASE_COLUMNS.filter((c) => !value.columns.includes(c.value));
  return (
    <div className="stack">
      <label className="adm-field">
        <span className="small muted">Tiền tố mã trong file tải về (ví dụ {value.prefix || "TC"}-1)</span>
        <input value={value.prefix} maxLength={12} onChange={(e) => set({ prefix: e.target.value.toUpperCase() })} />
        <span className="small muted">Trên màn hình và ở menu Testcase mã vẫn là TC-1.</span>
      </label>
      <Chips label="Loại test case được dùng" all={CASE_TYPES} on={value.categories} onChange={(categories) => set({ categories })} />
      <Chips label="Mức ưu tiên được dùng" all={Object.entries(PRIORITY).map(([v, label]) => ({ value: v, label }))} on={value.priorities} onChange={(priorities) => set({ priorities })} />
      <div className="adm-field">
        <span className="small muted">Cột khi tải CSV / Excel, theo thứ tự</span>
        <ol className="studio-columns">
          {value.columns.map((c, i) => (
            <li key={c}>
              <span>{named(c)}</span>
              <button type="button" className="ghost sm" disabled={i === 0} aria-label={`Đưa cột ${named(c)} lên`} onClick={() => move(i, -1)}>
                <Icon name="arrowUp" size={14} />
              </button>
              <button type="button" className="ghost sm" disabled={i === value.columns.length - 1} aria-label={`Đưa cột ${named(c)} xuống`} onClick={() => move(i, 1)}>
                <Icon name="arrowDown" size={14} />
              </button>
              <button type="button" className="ghost sm" disabled={c === "title"} aria-label={`Bỏ cột ${named(c)}`} onClick={() => set({ columns: value.columns.filter((x) => x !== c) })}>
                <Icon name="close" size={14} />
              </button>
            </li>
          ))}
        </ol>
        {off.length > 0 && (
          <div className="filter-chips">
            {off.map((c) => (
              <button key={c.value} type="button" className="fchip" onClick={() => set({ columns: [...value.columns, c.value] })}>
                <Icon name="plus" size={12} /> {c.label}
              </button>
            ))}
          </div>
        )}
        <span className="small muted">Mẫu Text và Steps để nhập sang công cụ khác giữ cột riêng của chúng.</span>
      </div>
      <label className="adm-field">
        <span className="small muted">Quy ước viết cho AI (tuỳ chọn)</span>
        <textarea rows={4} maxLength={2000} value={value.guide} placeholder="Vd. tiêu đề bắt đầu bằng “Kiểm tra”; dữ liệu test ghi giá trị cụ thể" onChange={(e) => set({ guide: e.target.value })} />
      </label>
    </div>
  );
}
