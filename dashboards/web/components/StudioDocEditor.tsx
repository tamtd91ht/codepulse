"use client";

/**
 * Editing a generated document (docs/specs/35 §12.13): the AI's BRD / SRS is read, changed beside
 * its preview and saved as a draft, as often as needed, before it goes to the approver.
 */

import { type ClipboardEvent, memo, useCallback, useDeferredValue, useEffect, useRef, useState } from "react";

import { ask } from "@/components/Confirm";
import { DocMarkdown } from "@/components/DocMarkdown";
import { Icon } from "@/components/icons";
import { Alert, Drawer, Segmented } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { DOC_KIND, type DocDetail } from "@/lib/docstudio";
import { dateTime } from "@/lib/format";
import { htmlToMarkdown } from "@/lib/htmlpaste";
import { formatTable, fromSpreadsheet } from "@/lib/mdtable";

type Mode = "split" | "write" | "preview";
/** What was typed and not saved, kept in this browser against a reload or a crash. */
interface Unsaved {
  title: string;
  body: string;
  base: string;
  at: number;
}

const DOC_MAX = 120_000; // app/docstudio/ai.py DOC_MAX
const keyOf = (id: number) => `cp:studio-doc:${id}`;

function readUnsaved(id: number): Unsaved | null {
  try {
    const raw = window.localStorage.getItem(keyOf(id));
    return raw ? (JSON.parse(raw) as Unsaved) : null;
  } catch {
    return null;
  }
}

function keepUnsaved(id: number, value: Unsaved | null) {
  try {
    if (value) window.localStorage.setItem(keyOf(id), JSON.stringify(value));
    else window.localStorage.removeItem(keyOf(id));
  } catch {
    /* storage unavailable: it just is not kept */
  }
}

const TOOLS: { label: string; title: string; before: string; after?: string; line?: boolean }[] = [
  { label: "H2", title: "Tiêu đề mục", before: "## ", line: true },
  { label: "H3", title: "Tiêu đề mục con", before: "### ", line: true },
  { label: "B", title: "Chữ đậm", before: "**", after: "**" },
  { label: "I", title: "Chữ nghiêng", before: "*", after: "*" },
  { label: "• Danh sách", title: "Danh sách", before: "- ", line: true },
  { label: "Bảng", title: "Chèn bảng (dán ô từ Excel / Google Sheets cũng thành bảng)", before: "| Cột 1 | Cột 2 |\n| --- | --- |\n|  |  |\n", line: true },
];

/** Read again only when the text settles, not for each key typed. */
const Preview = memo(function Preview({ text }: { text: string }) {
  return text.trim() ? <DocMarkdown text={text} anchors={false} /> : <p className="muted">Tài liệu đang trống.</p>;
});

export function StudioDocEditor({ doc, onSaved, onDone }: { doc: DocDetail; onSaved: (doc: DocDetail) => void; onDone: () => void }) {
  const [saved, setSaved] = useState({ title: doc.title, body: doc.body ?? "", base: doc.content_hash, status: doc.status });
  const [title, setTitle] = useState(saved.title);
  const [body, setBody] = useState(saved.body);
  const [mode, setMode] = useState<Mode>(() => (window.matchMedia("(max-width: 960px)").matches ? "write" : "split"));
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** After a refused save: "changed" = theirs or mine; "closed" = not to be edited any more. */
  const [refused, setRefused] = useState<"changed" | "closed" | null>(null);
  const [unsaved, setUnsaved] = useState<Unsaved | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const shown = useDeferredValue(body);
  const dirty = title !== saved.title || body !== saved.body;
  const tooLong = body.length > DOC_MAX;
  const ready = dirty && !busy && !tooLong && !unsaved && Boolean(body.trim() && title.trim());

  useEffect(() => {
    const kept = readUnsaved(doc.id);
    if (kept && (kept.body !== doc.body || kept.title !== doc.title)) setUnsaved(kept);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, against what was opened
  }, []);

  // Each second while something is unsaved, and on the way out; dropped once it is saved, undone
  // or given up.
  const latest = useRef({ title, body, base: saved.base, dirty });
  latest.current = { title, body, base: saved.base, dirty };
  const given = useRef(false);
  useEffect(() => {
    if (!dirty) return;
    let last = "";
    const keep = () => {
      const { dirty: still, ...now } = latest.current;
      if (!still || given.current) return keepUnsaved(doc.id, null);
      const text = `${now.base}\n${now.title}\n${now.body}`;
      if (text !== last) keepUnsaved(doc.id, { ...now, at: Date.now() });
      last = text;
    };
    const timer = setInterval(keep, 1000);
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    window.addEventListener("pagehide", keep);
    return () => {
      clearInterval(timer);
      window.removeEventListener("beforeunload", warn);
      window.removeEventListener("pagehide", keep);
      keep();
    };
  }, [doc.id, dirty]);

  // To the text on opening, and when the button pressed is gone or off: Escape, Tab and typing
  // go on working.
  useEffect(() => {
    area.current?.focus();
  }, []);
  useEffect(() => {
    if (!busy && document.activeElement === document.body) area.current?.focus();
  }, [busy, unsaved, refused]);

  const save = useCallback(
    async (base: string, status: string) => {
      setBusy(true);
      setError(null);
      setSaid(null);
      try {
        const out = await api.patch<DocDetail>(`/docstudio/docs/${doc.id}`, { title: title.trim(), body, base_hash: base, base_status: status });
        keepUnsaved(doc.id, null);
        setRefused(null);
        // What was sent, not what is typed by now: typing on while it saves stays unsaved.
        setSaved({ title: out.title, body, base: out.content_hash, status: out.status });
        setTitle((now) => (now === title ? out.title : now));
        setSaid(`Đã lưu nháp lúc ${new Date().toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" })}.`);
        onSaved(out);
      } catch (e) {
        setError(e instanceof ApiError ? e.message : String(e));
        if (!(e instanceof ApiError && e.status === 409)) return;
        const now = await api.get<DocDetail>(`/docstudio/docs/${doc.id}`).catch(() => null);
        setRefused(now?.can_edit ? "changed" : "closed");
      } finally {
        setBusy(false);
      }
    },
    [doc.id, title, body, onSaved],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "s") return;
      e.preventDefault();
      if (ready) void save(saved.base, saved.status);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [ready, save, saved.base, saved.status]);

  /** Somebody saved meanwhile: their text over mine, or mine over theirs. */
  async function settle(mine: boolean) {
    const sure = await ask(
      mine
        ? { title: "Ghi đè bản mới nhất?", action: "Ghi đè", body: <p>Nội dung của bạn thay cho bản vừa lưu. Nếu bản đó đã duyệt thì tài liệu về bản nháp và cần duyệt lại.</p> }
        : { title: "Lấy bản mới nhất?", action: "Bỏ phần đã sửa", body: <p>Phần bạn vừa sửa sẽ mất.</p> },
    );
    if (!sure) return;
    setBusy(true);
    try {
      const now = await api.get<DocDetail>(`/docstudio/docs/${doc.id}`);
      if (!now.can_edit) return setRefused("closed");
      if (mine) return void (await save(now.content_hash, now.status));
      keepUnsaved(doc.id, null);
      setSaved({ title: now.title, body: now.body ?? "", base: now.content_hash, status: now.status });
      setTitle(now.title);
      setBody(now.body ?? "");
      setRefused(null);
      setError(null);
      onSaved(now);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function leave() {
    if (busy) return;
    if (dirty && !(await ask({ title: "Thoát khi chưa lưu nháp?", action: "Bỏ thay đổi", body: <p>Các thay đổi từ lần lưu trước sẽ mất.</p> }))) return;
    given.current = true;
    if (dirty) keepUnsaved(doc.id, null);
    onDone();
  }

  /** Typed at the caret, so that Ctrl+Z takes it back. */
  function type(text: string) {
    const el = area.current;
    if (!el) return;
    el.focus();
    if (!document.execCommand("insertText", false, text)) {
      el.setRangeText(text, el.selectionStart, el.selectionEnd, "end");
      setBody(el.value);
    }
  }

  function use(tool: (typeof TOOLS)[number]) {
    const el = area.current;
    if (!el) return;
    const { selectionStart: a, selectionEnd: b, value } = el;
    const lead = tool.line && a > 0 && value[a - 1] !== "\n" ? "\n" : "";
    type(`${lead}${tool.before}${value.slice(a, b)}${tool.after ?? ""}`);
    if (tool.after && a === b) el.setSelectionRange(a + tool.before.length, a + tool.before.length);
  }

  /** Cells of a sheet and formatted text come in as Markdown, their pictures left out. */
  function paste(e: ClipboardEvent) {
    const grid = fromSpreadsheet(e.clipboardData.getData("text/plain"));
    const rich = grid ? null : htmlToMarkdown(e.clipboardData.getData("text/html"));
    const text = grid ? formatTable(grid) : rich && !rich.images.length ? rich.markdown : "";
    if (!text) return;
    e.preventDefault();
    type(text);
  }

  return (
    <Drawer
      title={`Sửa ${DOC_KIND[doc.kind]}`}
      onClose={leave}
      width="wide"
      actions={
        <>
          <button type="button" className="primary sm" disabled={!ready} onClick={() => void save(saved.base, saved.status)}>
            {busy ? "Đang lưu…" : "Lưu nháp"}
          </button>
          <button type="button" className="ghost sm" disabled={busy} onClick={leave}>
            Xong
          </button>
        </>
      }
    >
      <div className="doc-editor">
        {unsaved && (
          <Alert tone="warning">
            Có phần sửa chưa lưu nháp từ {dateTime(new Date(unsaved.at).toISOString())} trong trình duyệt này. Khôi phục hay bỏ rồi sửa tiếp.{" "}
            <button
              type="button"
              className="sm"
              onClick={() => {
                setTitle(unsaved.title);
                setBody(unsaved.body);
                // From the text it was typed over: a save made since then is still noticed.
                setSaved((s) => ({ ...s, base: unsaved.base }));
                setUnsaved(null);
              }}
            >
              Khôi phục
            </button>{" "}
            <button
              type="button"
              className="ghost sm"
              onClick={() => {
                keepUnsaved(doc.id, null);
                setUnsaved(null);
              }}
            >
              Bỏ
            </button>
          </Alert>
        )}
        {error && (
          <Alert tone="error">
            {error}
            {refused && ". Nội dung bạn đang sửa vẫn còn ở đây. "}
            {refused === "closed" && (
              <button type="button" className="sm" onClick={() => void navigator.clipboard.writeText(body).then(() => setSaid("Đã chép nội dung."), () => setSaid("Trình duyệt không cho chép; chọn chữ và bấm Ctrl+C."))}>
                Sao chép nội dung của tôi
              </button>
            )}
            {refused === "changed" && (
              <>
                <button type="button" className="sm" disabled={busy} onClick={() => void settle(false)}>
                  Lấy bản mới nhất
                </button>{" "}
                <button type="button" className="ghost sm" disabled={busy} onClick={() => void settle(true)}>
                  Ghi đè bằng bản của tôi
                </button>
              </>
            )}
          </Alert>
        )}
        {saved.status === "approved" && (
          <Alert tone="warning">
            Tài liệu đã duyệt: lưu nháp sẽ đưa nó về bản nháp và cần duyệt lại. Muốn giữ bản đã duyệt thì thoát ra và bấm Tạo bản nháp mới.
          </Alert>
        )}
        <label className="adm-field">
          <span className="small muted">Tên tài liệu</span>
          <input value={title} maxLength={200} readOnly={Boolean(unsaved)} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <div className="doc-editor-bar">
          <div className="doc-editor-tools" role="toolbar" aria-label="Định dạng">
            {TOOLS.map((t) => (
              <button key={t.label} type="button" className="ghost sm" title={t.title} disabled={mode === "preview" || Boolean(unsaved)} onMouseDown={(e) => e.preventDefault()} onClick={() => use(t)}>
                {t.label}
              </button>
            ))}
          </div>
          <span className="spacer" />
          <Segmented<Mode>
            value={mode}
            onChange={setMode}
            options={[
              { value: "write", label: "Soạn" },
              { value: "split", label: "Song song" },
              { value: "preview", label: "Xem trước" },
            ]}
            label="Chế độ soạn"
          />
        </div>
        <div className={`doc-editor-panes ${mode}`}>
          {mode !== "preview" && (
            <textarea ref={area} className="doc-editor-text" value={body} onChange={(e) => setBody(e.target.value)} onPaste={paste} readOnly={Boolean(unsaved)} spellCheck={false} aria-label="Nội dung tài liệu (Markdown)" />
          )}
          {mode !== "write" && (
            <div className="doc-editor-preview" role="region" aria-label="Xem trước" tabIndex={0}>
              <Preview text={shown} />
            </div>
          )}
        </div>
        <div className="doc-editor-bar small" role="status">
          {tooLong ? (
            <span className="studio-over">
              <Icon name="alert" size={14} /> Quá {DOC_MAX.toLocaleString("vi-VN")} ký tự, cần rút bớt mới lưu được.
            </span>
          ) : (
            <span className="muted">{refused && said ? said : dirty ? "Có thay đổi chưa lưu nháp" : (said ?? "Chưa có thay đổi")}</span>
          )}
          <span className="spacer" />
          <span className="muted">{body.length.toLocaleString("vi-VN")} ký tự · Ctrl/⌘+S để lưu nháp</span>
        </div>
      </div>
    </Drawer>
  );
}
