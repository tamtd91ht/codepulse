"use client";

/** The original of a source, as it was given: its whole text with its pictures, or the picture
 * itself, and the uploaded file to download (docs/specs/35 §12.12). */

import { memo, useState } from "react";

import { DocMarkdown } from "@/components/DocMarkdown";
import { Icon } from "@/components/icons";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { ItemSource, KbItem } from "@/lib/docstudio";
import { withPictures, type SourceVersion } from "@/lib/docstudioSources";

/** Word files show their pictures in place; of the others only the text can be shown. */
const TEXT_ONLY = /\.(pdf|doc|xlsx|html?)$/i;
/** Shown word for word: nothing of the file is left out of the view. */
const AS_WRITTEN = /\.(md|markdown|txt)$/i;

export function OriginalPicture({ versionId, name }: { versionId: number; name: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <p className="small muted">Không mở được ảnh gốc.</p>;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- behind the session, not a static file
    <img className="studio-shot" src={`/api/v1/docstudio/source-versions/${versionId}/image`} alt={name} loading="lazy" onError={() => setFailed(true)} />
  );
}

/** `instead`: what an item keeps of it, shown when the original cannot be opened. Memoized: a long
 * document is not read again for each key typed beside it. */
export const OriginalText = memo(function OriginalText({ versionId, instead, from, to }: { versionId: number; instead?: string; from?: number; to?: number }) {
  const full = useApi<SourceVersion>(`/docstudio/source-versions/${versionId}`, { fixed: true });
  if (!full.data) {
    if (!full.error || instead === undefined) return <Loading error={full.error} rows={4} />;
    return (
      <>
        <p className="small muted">
          Không mở được bản gốc; dưới đây là phần đầu lưu trong mục.{" "}
          <button type="button" className="ghost sm" onClick={() => void full.mutate()}>
            Thử lại
          </button>
        </p>
        <div className="studio-body">{instead}</div>
      </>
    );
  }
  const { meta } = full.data;
  // An item cut from a document shows its own lines of it.
  const text = from && to ? (full.data.text ?? "").split("\n").slice(from - 1, to).join("\n") : full.data.text;
  const plain = meta.plain ?? meta.pasted;
  if (!full.data.text) {
    return meta.mime?.startsWith("image/") ? <OriginalPicture versionId={versionId} name="Ảnh của nguồn" /> : <p className="small muted">Nguồn này không lưu phần chữ để đối chiếu.</p>;
  }
  return (
    <>
      {meta.original && (
        <p className="small">
          <a href={`/api/v1/docstudio/source-versions/${versionId}/original`} download>
            <Icon name="download" size={14} /> Tải file gốc{meta.file ? ` (${meta.file})` : ""}
          </a>
          {/\.pdf$/i.test(meta.file ?? "") && (
            <>
              {" · "}
              <a href={`/api/v1/docstudio/source-versions/${versionId}/original?view=true`} target="_blank" rel="noreferrer">
                Xem đúng như bản gốc
              </a>
            </>
          )}
          {TEXT_ONLY.test(meta.file ?? "") ? (
            <span className="muted"> · Dưới đây là phần chữ trích từ file, không phải bản gốc; hình ảnh và bố cục xem ở file gốc.</span>
          ) : (
            !AS_WRITTEN.test(meta.file ?? "") && <span className="muted"> · Bản xem dưới đây dựng lại từ file (chữ, bảng, ảnh) nên có thể khác bản gốc về bố cục; tải file gốc để xem đúng.</span>
          )}
          {meta.sha256 && (
            <span className="muted small" title={`SHA-256 của file đã tải lên: ${meta.sha256}`}>
              {" "}
              · SHA-256 <span className="mono">{meta.sha256.slice(0, 12)}…</span>
            </span>
          )}
        </p>
      )}
      {meta.split_of ? (
        <p className="small muted">Đây là một phần cắt ra từ tài liệu; file gốc nằm ở nguồn tài liệu đầy đủ.</p>
      ) : (
        meta.file &&
        !meta.original && <p className="small muted">Chỉ còn phần chữ trích từ file: file được tải lên trước khi hệ thống lưu bản gốc nên không còn hình và file gốc. Thay bản mới ở nguồn để có đủ.</p>
      )}
      <div className={`studio-text ${plain ? "studio-body" : "studio-original"}`} role="region" aria-label="Nội dung bản gốc" tabIndex={0}>
        {plain ? text : <DocMarkdown text={withPictures(text ?? "", versionId)} offset={3} anchors={false} />}
      </div>
    </>
  );
});

/** Not read again each time something beside it changes. */
const Said = memo(function Said({ text }: { text: string }) {
  return <DocMarkdown text={text} offset={3} anchors={false} />;
});

/** What an item says: its original when it is one, else its own text. `later`: among many, a long
 * original waits to be asked for. */
export function ItemBody({ item, muted, later }: { item: Pick<KbItem, "title" | "body" | "original">; muted?: boolean; later?: boolean }) {
  const { original } = item;
  const [asked, setAsked] = useState(false);
  const text = <div className={`studio-body${muted ? " muted" : ""}`}>{item.body}</div>;
  // Cut from a document and all there: nothing to fetch for it.
  if (original?.kind === "text" && original.whole && original.lines) {
    return (
      <div className={`studio-body studio-original${muted ? " muted" : ""}`}>
        <Said text={item.body} />
      </div>
    );
  }
  if (original?.kind === "text") {
    if (!later || asked) return <OriginalText versionId={original.version} instead={item.body} from={original.lines?.[0]} to={original.lines?.[1]} />;
    return (
      <>
        {text}
        <button type="button" className="ghost sm" onClick={() => setAsked(true)}>
          Xem đủ bản gốc
        </button>
      </>
    );
  }
  return (
    <>
      {original?.kind === "image" && <OriginalPicture versionId={original.version} name={item.title} />}
      {item.body && text}
    </>
  );
}

const AROUND = 4;
/** Where an item is from; its place in the document opens under it, a few lines around. */
export function SourceSpot({ source, last }: { source: ItemSource; last?: number }) {
  const [open, setOpen] = useState(false);
  if (!source.name) return null;
  const said = `Nguồn: ${source.name}${source.where ? ` · ${source.where}` : ""}`;
  if (!source.version) return <div className="small muted">{said}</div>;
  return (
    <div className="small muted">
      {said}{" "}
      <button type="button" className="ghost sm" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Ẩn nguồn" : "Đối chiếu nguồn"}
      </button>
      {open && <OriginalText versionId={source.version} from={source.line && Math.max(1, source.line - AROUND)} to={source.line && (last ?? source.line) + AROUND} />}
    </div>
  );
}
