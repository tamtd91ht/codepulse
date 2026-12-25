"use client";

/** The original of a source, as it was given: its whole text with its pictures, or the picture
 * itself, and the uploaded file to download (docs/specs/35 §12.12). */

import { memo, useState } from "react";

import { DocMarkdown } from "@/components/DocMarkdown";
import { Icon } from "@/components/icons";
import { Loading } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { KbItem } from "@/lib/docstudio";
import { withPictures, type SourceVersion } from "@/lib/docstudioSources";

/** Word files show their pictures in place; of the others only the text can be shown. */
const TEXT_ONLY = /\.(pdf|doc|xlsx|html?)$/i;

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
export const OriginalText = memo(function OriginalText({ versionId, instead }: { versionId: number; instead?: string }) {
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
  const { meta, text } = full.data;
  const plain = meta.plain ?? meta.pasted;
  return (
    <>
      {meta.original && (
        <p className="small">
          <a href={`/api/v1/docstudio/source-versions/${versionId}/original`} download>
            <Icon name="download" size={14} /> Tải file gốc{meta.file ? ` (${meta.file})` : ""}
          </a>
          {TEXT_ONLY.test(meta.file ?? "") && <span className="muted"> · Dưới đây là phần chữ; hình ảnh và bố cục xem ở file gốc.</span>}
        </p>
      )}
      <div className={`studio-text ${plain ? "studio-body" : "studio-original"}`} role="region" aria-label="Nội dung bản gốc" tabIndex={0}>
        {plain ? text : <DocMarkdown text={withPictures(text ?? "", versionId)} offset={3} anchors={false} />}
      </div>
    </>
  );
});

/** What an item says: its original when it is one, else its own text. `later`: among many, a long
 * original waits to be asked for. */
export function ItemBody({ item, muted, later }: { item: Pick<KbItem, "title" | "body" | "original">; muted?: boolean; later?: boolean }) {
  const { original } = item;
  const [asked, setAsked] = useState(false);
  const text = <div className={`studio-body${muted ? " muted" : ""}`}>{item.body}</div>;
  if (original?.kind === "text") {
    if (!later || asked) return <OriginalText versionId={original.version} instead={item.body} />;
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
      {original && <OriginalPicture versionId={original.version} name={item.title} />}
      {item.body && text}
    </>
  );
}
