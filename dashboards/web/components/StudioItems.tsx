"use client";

/** Items of the business knowledge (docs/specs/35 §3), shown as the tree they form. */

import { useState } from "react";

import { ItemBody } from "@/components/StudioOriginal";
import { Pill } from "@/components/ui";
import { KIND_LABEL, depth, treeOrder, type KbItem } from "@/lib/docstudio";

export function ItemTree({
  items,
  top = 0,
}: {
  items: KbItem[];
  /** How deep the first level shown is: what is under one place starts at the edge. */
  top?: number;
}) {
  // An original is fetched once its row is opened, never for the whole tree.
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  if (!items.length) return <p className="muted small">Kho trống.</p>;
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
          </details>
        </li>
      ))}
    </ul>
  );
}
