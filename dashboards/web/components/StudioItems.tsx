"use client";

/** Items of the business knowledge (docs/specs/35 §3), shown as the tree they form. */

import { Icon } from "@/components/icons";
import { Pill } from "@/components/ui";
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
  if (!items.length) return <p className="muted small">{searching ? "Không có mục khớp." : "Kho trống."}</p>;
  return (
    <ul className="studio-tree">
      {treeOrder(items).map((item) => (
        <li key={item.key} style={{ paddingLeft: Math.max(depth(item.key) - top, 0) * 20 }}>
          <details>
            <summary>
              <Pill tone={item.kind === "rule" ? "primary" : undefined}>{KIND_LABEL[item.kind]}</Pill>{" "}
              {item.code && <strong>{item.code} · </strong>}
              {item.title} <span className="mono small muted">{item.key}</span>
            </summary>
            {item.body && <div className="studio-body">{item.body}</div>}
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
