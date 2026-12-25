"use client";

/** Items of the business knowledge (docs/specs/35 §3), shown as the tree they form. */

import { useState } from "react";

import { Modal } from "@/components/CriteriaParts";
import { Icon } from "@/components/icons";
import { ItemBody } from "@/components/StudioOriginal";
import { Alert, Pill } from "@/components/ui";
import { KIND_LABEL, depth, treeOrder, type KbItem } from "@/lib/docstudio";

export function ItemTree({
  items,
  top = 0,
  searching,
  busy,
  onEdit,
  onDelete,
}: {
  items: KbItem[];
  /** How deep the first level shown is: what is under one place starts at the edge. */
  top?: number;
  searching?: boolean;
  busy?: boolean;
  /** Absent without the right, or on an older version. */
  onEdit?: (item: KbItem) => void;
  onDelete?: (item: KbItem) => void;
}) {
  // An original is fetched once its row is opened, never for the whole tree.
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  if (!items.length) return <p className="muted small">{searching ? "Không có mục khớp." : "Kho trống."}</p>;
  return (
    <ul className="studio-tree">
      {treeOrder(items).map((item) => (
        <li key={item.key} style={{ paddingLeft: Math.max(depth(item.key) - top, 0) * 20 }}>
          <details
            onToggle={(e) => {
              if (e.currentTarget.open) setOpened((was) => (was.has(item.key) ? was : new Set(was).add(item.key)));
            }}
          >
            <summary>
              <Pill tone={item.kind === "rule" ? "primary" : undefined}>{KIND_LABEL[item.kind]}</Pill>{" "}
              {item.code && <strong>{item.code} · </strong>}
              {item.title} <span className="mono small muted">{item.key}</span>
            </summary>
            {opened.has(item.key) && <ItemBody item={item} />}
            {(item.source.name || item.source.where) && (
              <div className="small muted">
                Nguồn: {item.source.name}
                {item.source.where ? ` · ${item.source.where}` : ""}
              </div>
            )}
            {(onEdit || onDelete) && (
              <div className="row-actions">
                {onEdit && (
                  <button type="button" className="ghost sm" disabled={busy} onClick={() => onEdit(item)}>
                    <Icon name="edit" size={14} /> Sửa
                  </button>
                )}
                {onDelete && (
                  <button type="button" className="ghost sm" disabled={busy} onClick={() => onDelete(item)}>
                    <Icon name="remove" size={14} /> Xoá
                  </button>
                )}
              </div>
            )}
          </details>
        </li>
      ))}
    </ul>
  );
}

/** One item corrected by hand (docs/specs/35 §3.1): saving makes a new version. */
export function EditItem({
  item,
  onClose,
  onSave,
}: {
  item: KbItem;
  onClose: () => void;
  onSave: (body: { title: string; body: string }) => Promise<string | null>;
}) {
  const [title, setTitle] = useState(item.title);
  const [body, setBody] = useState(item.body);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The words of a source longer than an item: changed at the source, not here.
  const fixed = item.original?.kind === "text" && !item.original.whole;
  const same = title.trim() === item.title && body.trim() === item.body;

  async function save() {
    setBusy(true);
    setError(null);
    const refused = await onSave({ title: title.trim(), body: body.trim() });
    if (refused === null) return; // closed by the parent
    setError(refused);
    setBusy(false);
  }

  return (
    <Modal
      title={`Sửa ${KIND_LABEL[item.kind].toLowerCase()}${item.code ? ` ${item.code}` : ""}`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </button>
          <button type="button" className="primary" disabled={busy || same || !title.trim()} onClick={() => void save()}>
            {busy ? "Đang lưu…" : "Lưu"}
          </button>
        </>
      }
    >
      <div className="stack">
        {error && <Alert tone="error">{error}</Alert>}
        <label className="adm-field">
          <span className="small muted">Tên</span>
          <input value={title} maxLength={300} disabled={busy} onChange={(e) => setTitle(e.target.value)} />
        </label>
        {fixed ? (
          <Alert tone="info">Nội dung mục này là bản gốc của nguồn “{item.source.name}”. Muốn đổi nội dung, thay bản mới cho nguồn đó ở tab Import.</Alert>
        ) : (
          <label className="adm-field">
            <span className="small muted">Nội dung</span>
            <textarea rows={8} value={body} maxLength={8000} disabled={busy} onChange={(e) => setBody(e.target.value)} />
          </label>
        )}
        <p className="small muted">Lưu tạo một phiên bản kho mới. Tài liệu và testcase dựa vào mục này sẽ được báo cần xem lại.</p>
      </div>
    </Modal>
  );
}
