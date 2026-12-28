"use client";

/**
 * DocStudio's source library (docs/specs/35 §10): the tree Module → Chức năng on the left, the
 * sources of the chosen place on the right, and "Đưa vào kho", which sends those waiting to the
 * approver as one import.
 */

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { mutate as mutateGlobal } from "swr";

import { ConfirmModal, type Question, ask } from "@/components/Confirm";
import { Modal } from "@/components/CriteriaParts";
import { forgetChoice } from "@/components/StudioDelete";
import { ItemTree } from "@/components/StudioItems";
import { OriginalPicture, OriginalText } from "@/components/StudioOriginal";
import { KindField, RegisterDocument } from "@/components/StudioRegister";
import { WorkLine, useStudioWork } from "@/components/StudioWork";
import { Icon, IconButton } from "@/components/icons";
import { Alert, Card, Drawer, EmptyState, ExternalLink, Loading, Message, Pill, Segmented } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { COMMON_KEY, DOC_KIND, DOC_STATUS, LARGE, confirmed, depth, itemsAt, studioHolds, type DocKind, type Kb, type KbItem, type Repo, type StudioProject } from "@/lib/docstudio";
import {
  ENV,
  SOURCE_TYPES,
  STATUS,
  TYPE_HINT,
  TYPE_LABEL,
  acceptBody,
  fits,
  locked,
  pickedTotals,
  placeName,
  rereadable,
  standingPicks,
  statusText,
  suggestionText,
  togglePicked,
  unsettled,
  type Counts,
  type Env,
  type Place,
  type SourceDetail,
  type SourceTree,
  type SourceType,
  type SourceVersion,
  type StudioSource,
  type TreeNode, DOC_MAX_MB, tooLarge } from "@/lib/docstudioSources";
import type { UploadKind } from "@/lib/docstudioLibrary";
import { dateTime } from "@/lib/format";

interface At {
  place: Place;
  node_id: number | null;
}

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;
const NO_NODES: TreeNode[] = [];
const NO_ITEMS: KbItem[] = [];
const NO_PICKS: ReadonlySet<number> = new Set();
const NO_NAMES: ReadonlyMap<number, string> = new Map();
// Module-level, so SWR does not restart its timer on each render.
const pollTree = (t?: SourceTree) =>
  t && [t.inbox, t.common, ...t.nodes.map((n) => n.counts)].some((c) => c.working) ? 5000 : 0;
const pollSources = (list?: StudioSource[]) => (unsettled(list) ? 4000 : 0);
const pollSource = (s?: SourceDetail) => (s && unsettled([s]) ? 4000 : 0);

/** The tree, the lists of sources and the open source look again after a change. */
export const refreshSources = (projectId: number) =>
  mutateGlobal(
    (key) =>
      typeof key === "string" &&
      (key.startsWith(`/docstudio/${projectId}/tree`) ||
        key.startsWith(`/docstudio/${projectId}/sources`) ||
        key.startsWith(`/docstudio/${projectId}/library`) ||
        key.startsWith("/docstudio/sources/")),
  );

export function SourceLibrary({
  project,
  initialSource,
  onSourceClosed,
  onImport,
}: {
  project: StudioProject;
  initialSource: number | null;
  /** The drawer closed: a link naming the source is spent. */
  onSourceClosed: () => void;
  onImport: (id: number) => void;
}) {
  const tree = useApi<SourceTree>(`/docstudio/${project.id}/tree`, { refreshInterval: pollTree });
  const [chosen, setChosen] = useState<At | null>(null);
  // The place the form was opened on: it does not follow the tree while somebody types.
  const [adding, setAdding] = useState<At | null>(null);
  const [open, setOpen] = useState<number | null>(initialSource);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Modules / functions ticked, and the sources ticked in the place shown (id → name).
  const [ticked, setPicked] = useState<ReadonlySet<number>>(NO_PICKS);
  const [sourcePicks, setSourcePicks] = useState<{ key: string; names: ReadonlyMap<number, string> }>({ key: "", names: NO_NAMES });
  const nodes = tree.data?.nodes ?? NO_NODES;
  // Until somebody chooses: what waits to be placed, else the first module.
  const first: At =
    tree.data?.inbox.total || !nodes.length ? { place: "inbox", node_id: null } : { place: "node", node_id: nodes[0].id };
  const gone = chosen?.place === "node" && tree.data && !nodes.some((n) => n.id === chosen.node_id);
  const at = chosen && !gone ? chosen : first;
  // Settled once, so a tree that changes later never moves the reader.
  const loaded = Boolean(tree.data);
  const firstRef = useRef(first);
  firstRef.current = first;
  useEffect(() => {
    if (loaded) setChosen((now) => now ?? firstRef.current);
  }, [loaded]);
  useEffect(() => {
    if (initialSource) setOpen(initialSource);
  }, [initialSource]);
  const node = nodes.find((n) => n.id === at.node_id) ?? null;
  const counts = tree.data ? (at.place === "inbox" ? tree.data.inbox : at.place === "common" ? tree.data.common : node?.counts) : undefined;

  // What the knowledge already holds here: often read from a source put higher up in the tree.
  const kbKey = at.place === "common" ? COMMON_KEY : node?.in_kb ? node.key : null;
  const kb = useApi<Kb>(kbKey ? `/docstudio/${project.id}/kb` : null);
  const held = kbKey && kb.data ? itemsAt(kb.data.items, kbKey) : NO_ITEMS;
  const above = node?.parent_id ? (nodes.find((n) => n.id === node.parent_id) ?? null) : null;

  const picked = standingPicks(nodes, ticked);
  const placeKey = `${at.place}-${at.node_id}`;
  const names = sourcePicks.key === placeKey ? sourcePicks.names : NO_NAMES;
  const pickSources = (next: ReadonlyMap<number, string>) => setSourcePicks({ key: placeKey, names: next });
  const pickedNodes = picked.size;
  // The buttons that acted go away with the ticks: the keyboard goes on from here.
  const box = useRef<HTMLDivElement>(null);
  const keepFocus = () => box.current?.focus({ preventScroll: true });

  // docs/specs/35 §12: the model reads the sources only when the person ticks it.
  const [pushAi, setPushAi] = useState(false);

  async function push() {
    setBusy(true);
    setMessage(null);
    try {
      const out = await api.post<{ import_id: number; taken: number; left: number; held: number }>(`/docstudio/${project.id}/push`, { ...at, ai: pushAi });
      const said = [
        out.left ? `Còn ${out.left} nguồn cho lần đưa vào kho sau.` : "",
        out.held ? `${out.held} nguồn là code hoặc không có chữ nên chưa vào: tick Dùng AI tách mục để đọc chúng.` : "",
      ].filter(Boolean);
      if (said.length) setMessage(`Đã gửi ${out.taken} nguồn. ${said.join(" ")}`);
      void refreshSources(project.id);
      onImport(out.import_id);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  if (!tree.data) return <Loading error={tree.error} rows={6} />;
  return (
    <>
      <Stale error={tree.error} onRetry={() => void tree.mutate()} />
      <TextOnlySources projectId={project.id} onOpen={setOpen} />
      <div className="studio-lib" ref={box} tabIndex={-1}>
        <Card
          title={pickedNodes ? `${pickedNodes} đã chọn` : "Nguồn theo chức năng"}
          subtitle={pickedNodes ? undefined : "Mỗi nguồn gắn vào một module hoặc chức năng."}
          collapsible={false}
          actions={
            pickedNodes > 0 && (
              <DeleteNodes
                project={project}
                nodes={nodes}
                picked={picked}
                onPicked={(next) => {
                  setPicked(next);
                  if (!next.size) keepFocus();
                }}
                onFailed={setMessage}
                onDone={(text) => {
                  setMessage(text);
                  void refreshSources(project.id);
                }}
              />
            )
          }
        >
          <TreeList
            tree={tree.data}
            at={at}
            onChoose={setChosen}
            picked={picked}
            onPick={studioHolds(project, "docstudio.node_delete") ? (n) => setPicked(togglePicked(nodes, picked, n)) : undefined}
          />
          {studioHolds(project, "docstudio.node_add") && (
            <AddNode
              projectId={project.id}
              module={node ? (nodes.find((n) => n.id === (node.parent_id ?? node.id)) ?? null) : null}
              onMade={(id) => {
                setChosen({ place: "node", node_id: id });
                void tree.mutate();
              }}
            />
          )}
        </Card>
        <Card
          title={placeName(at.place, at.node_id, nodes)}
          subtitle={
            at.place === "inbox"
              ? "AI đề xuất nơi gắn; chấp nhận hoặc chọn nơi khác rồi mới đưa vào kho."
              : at.place === "common"
                ? "Áp dụng cho mọi module: mọi tài liệu và test case sinh ra đều kế thừa."
                : node?.kind === "module"
                  ? "Gồm nguồn của module và của các chức năng bên trong. Quy tắc chung của module được mọi chức năng kế thừa."
                  : undefined
          }
          collapsible={false}
          actions={
            names.size > 0 ? (
              <DeletePicked
                url={`/docstudio/${project.id}/sources/delete`}
                names={names}
                verb="Xoá"
                forget={(ids, choice) => forgetChoice(project.id, { sources: ids }, choice)}
                noun="nguồn"
                note="Không chọn gỡ thì các mục nghiệp vụ đã vào kho từ những nguồn này vẫn giữ nguyên."
                option={
                  studioHolds(project, "docstudio.kb_delete")
                    ? { label: "Gỡ luôn các mục những nguồn này đã đưa vào kho", hint: "Tạo một phiên bản kho mới; phiên bản cũ vẫn giữ các mục và có thể quay về.", on: true }
                    : undefined
                }
                onSettled={() => void refreshSources(project.id)}
                onClear={() => {
                  pickSources(NO_NAMES);
                  keepFocus();
                }}
                onDone={(text) => {
                  pickSources(NO_NAMES);
                  setMessage(text);
                  keepFocus();
                }}
                onFailed={setMessage}
              />
            ) : (
            <>
              {node && !node.in_kb && <NodeActions project={project} node={node} nodes={nodes} onDone={() => void refreshSources(project.id)} onError={setMessage} />}
              {studioHolds(project, "docstudio.source_add") && (
                <button type="button" className="sm" onClick={() => setAdding(at)}>
                  <Icon name="plus" size={14} /> Thêm nguồn
                </button>
              )}
              {at.place !== "inbox" && studioHolds(project, "docstudio.use") && (
                <>
                  <label
                    className="inline-check small"
                    title="Tick: AI đọc nguồn và tách thành chức năng, quy tắc (tốn ngân sách LLM). Không tick: tách theo tiêu đề và mã quy tắc của tài liệu, giữ nguyên chữ và ảnh; riêng code cần AI."
                  >
                    <input type="checkbox" checked={pushAi} disabled={busy} onChange={(e) => setPushAi(e.target.checked)} />
                    Dùng AI tách mục
                  </label>
                  <button
                    type="button"
                    className="primary sm"
                    disabled={busy || !counts?.ready}
                    title={counts?.ready ? undefined : "Không có nguồn nào chờ đưa vào kho"}
                    onClick={push}
                  >
                    {busy ? "Đang gửi…" : `Đưa vào kho (${counts?.ready ?? 0})`}
                  </button>
                </>
              )}
            </>
            )
          }
        >
          <Message text={message} onClose={() => setMessage(null)} />
          <SourceList
            key={placeKey}
            project={project}
            at={at}
            nodes={nodes}
            onOpen={setOpen}
            picked={names}
            onPicked={studioHolds(project, "docstudio.source_delete") ? pickSources : undefined}
            inKb={!kbKey ? "no" : held.length ? "yes" : kb.data ? "no" : kb.error ? "unknown" : "loading"}
            above={above?.counts.total ? above : null}
            onAbove={(id) => {
              setChosen({ place: "node", node_id: id });
              keepFocus();
            }}
          />
          {kbKey && !kb.data && Boolean(kb.error) && (
            <Alert tone="error">
              Chưa đọc được các mục trong kho.{" "}
              <button type="button" className="ghost sm" onClick={() => void kb.mutate()}>
                Thử lại
              </button>
            </Alert>
          )}
          {held.length > 0 && (
            <section className="studio-held" aria-label="Đã có trong kho">
              <div className="row-actions">
                <h3>Đã có trong kho ({held.length} mục)</h3>
                {studioHolds(project, "docstudio.use") && (
                  // docs/specs/38 §4: by hand the knowledge changes in one place, through approval.
                  <Link className="small" href={`/docstudio?project=${project.id}&tab=kb&view=items&item=${encodeURIComponent(kbKey ?? "")}`}>
                    Sửa hoặc xoá ở Kho nghiệp vụ
                  </Link>
                )}
              </div>
              <Stale error={kb.error} onRetry={() => void kb.mutate()} />
              <ItemTree items={held} top={depth(kbKey ?? "") + 1} />
            </section>
          )}
        </Card>
      </div>
      {adding && (
        <AddSource
          project={project}
          at={adding}
          nodes={nodes}
          figma={tree.data.figma}
          onClose={() => setAdding(null)}
          onAdded={() => void refreshSources(project.id)}
        />
      )}
      {open !== null && (
        <SourceDrawer
          key={open}
          id={open}
          project={project}
          nodes={nodes}
          onClose={() => {
            setOpen(null);
            onSourceClosed();
          }}
        />
      )}
    </>
  );
}

/** Uploaded before files were kept (docs/specs/38 §11): to be uploaded again. */
function TextOnlySources({ projectId, onOpen }: { projectId: number; onOpen: (id: number) => void }) {
  const { data } = useApi<{ id: number; name: string }[]>(`/docstudio/${projectId}/library/text-only`);
  if (!data?.length) return null;
  return (
    <details className="small studio-text-only">
      <summary>{data.length} file tải lên trước đây chỉ còn phần chữ, không còn hình và file gốc</summary>
      <p className="muted">Mở từng nguồn, bấm Thay bản mới và tải lại file để có đủ.</p>
      <ul>
        {data.map((s) => (
          <li key={s.id}>
            <button type="button" className="link-btn" onClick={() => onOpen(s.id)}>
              {s.name}
            </button>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** Data already on screen stays there when looking again fails; the failure is said beside it. */
function Stale({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  if (!error) return null;
  return (
    <Alert tone="error">
      {errorText(error)} Dữ liệu đang hiện có thể đã cũ.{" "}
      <button type="button" className="ghost sm" onClick={onRetry}>
        Thử lại
      </button>
    </Alert>
  );
}

/* ---------------- the tree ---------------- */

function TreeList({
  tree,
  at,
  onChoose,
  picked,
  onPick,
}: {
  tree: SourceTree;
  at: At;
  onChoose: (at: At) => void;
  picked: ReadonlySet<number>;
  /** Absent without the right to delete. */
  onPick?: (node: TreeNode) => void;
}) {
  const [query, setQuery] = useState("");
  const [folded, setFolded] = useState<ReadonlySet<number>>(new Set());
  const q = query.trim().toLowerCase();
  const hit = (n: TreeNode) => n.name.toLowerCase().includes(q);
  const kids = (n: TreeNode) => tree.nodes.filter((c) => c.parent_id === n.id);
  // A module found by name shows its functions; a function found shows under its module.
  const shown = tree.nodes.filter((n) => {
    const parent = n.parent_id === null ? null : tree.nodes.find((m) => m.id === n.parent_id);
    if (q) return hit(n) || (parent ? hit(parent) : kids(n).some(hit));
    return !parent || !folded.has(parent.id) || (at.place === "node" && at.node_id === n.id);
  });
  const row = (name: string, place: Place, id: number | null, counts: Counts, node?: TreeNode) => {
    const active = at.place === place && at.node_id === id;
    const foldable = Boolean(node && node.parent_id === null && !q && kids(node).length);
    const open = Boolean(node && !folded.has(node.id));
    return (
      <li key={`${place}-${id}`} className={`studio-row${onPick ? " studio-pick" : ""}`}>
        {onPick && node && (
          <input
            type="checkbox"
            checked={picked.has(node.id)}
            disabled={node.in_kb}
            aria-label={`Chọn ${node.parent_id === null ? "module" : "chức năng"} ${name}`}
            title={node.in_kb ? "Đã có trong kho: xoá ở tab Kho nghiệp vụ trước" : undefined}
            onChange={() => onPick(node)}
          />
        )}
        <button
          type="button"
          className={`studio-node${active ? " active" : ""}${node && node.parent_id !== null ? " inner" : ""}`}
          aria-current={active ? "true" : undefined}
          onClick={() => onChoose({ place, node_id: id })}
        >
          <span className="studio-node-name">{name}</span>
          {counts.pending > 0 && <Pill title={`${counts.pending} nguồn chưa vào kho`}>{counts.pending} chưa vào</Pill>}
          <span className="small muted" title={`${counts.total} nguồn`}>
            {counts.total}
          </span>
        </button>
        {foldable && node && (
          <button
            type="button"
            className="ghost sm gen-fold"
            aria-expanded={open}
            aria-label={`${open ? "Thu gọn" : "Mở"} ${name}`}
            onClick={() =>
              setFolded((now) => {
                const next = new Set(now);
                if (!next.delete(node.id)) next.add(node.id);
                return next;
              })
            }
          >
            {open ? "▾" : "▸"}
          </button>
        )}
      </li>
    );
  };
  return (
    <>
      {tree.nodes.length > 0 && (
        <input type="search" className="studio-node-search" value={query} placeholder="Tìm module / chức năng" aria-label="Tìm module / chức năng" onChange={(e) => setQuery(e.target.value)} />
      )}
      <ul className={`studio-nodes${picked.size ? " picking" : ""}`}>
        {row("Chưa phân loại", "inbox", null, tree.inbox)}
        {row("Chung toàn dự án", "common", null, tree.common)}
        {shown.map((n) => row(n.name, "node", n.id, n.counts, n))}
      </ul>
      {q && !shown.length && <p className="small muted">Không tìm thấy.</p>}
    </>
  );
}

/** Beside the tree's title while something is ticked: deletes it in one go, all or none (§10.4). */
function DeleteNodes({
  project,
  nodes,
  picked,
  onPicked,
  onDone,
  onFailed,
}: {
  project: StudioProject;
  nodes: TreeNode[];
  picked: ReadonlySet<number>;
  onPicked: (picked: ReadonlySet<number>) => void;
  onDone: (text: string) => void;
  /** Said outside: the dialog may go with its ticks when the tree is read again. */
  onFailed: (text: string) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const free = nodes.filter((n) => !n.in_kb);

  const chosen = pickedTotals(nodes, picked);
  const count = chosen.nodes.length;
  const mayTake = studioHolds(project, "docstudio.source_delete");
  const blocked = chosen.held > 0 || (chosen.sources > 0 && !mayTake);
  const close = () => setAsking(false);

  async function remove() {
    setBusy(true);
    try {
      const out = await api.post<{ nodes: number; sources: number }>(confirmed(`/docstudio/${project.id}/nodes/delete`), {
        ids: chosen.nodes.map((n) => n.id),
        sources: chosen.sources,
      });
      setAsking(false);
      onPicked(NO_PICKS);
      onDone(`Đã xoá ${out.nodes} mục${out.sources ? ` và ${out.sources} nguồn` : ""}.`);
    } catch (e) {
      setAsking(false);
      onFailed(errorText(e));
      void refreshSources(project.id); // somebody else may have changed the tree
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <span className="studio-picked-bar">
        {count < free.length && (
          <button type="button" className="ghost sm" onClick={() => onPicked(new Set(free.map((n) => n.id)))}>
            Tất cả
          </button>
        )}
        <IconButton
          icon="remove"
          tone="danger"
          label={`Xoá ${count} mục đã chọn`}
          onClick={() => setAsking(true)}
        />
        <IconButton icon="close" label="Bỏ chọn" onClick={() => onPicked(NO_PICKS)} />
      </span>
      {asking && (
        <ConfirmModal
          busy={busy}
          onClose={close}
          onAnswer={() => void remove()}
          question={{
            title: `Xoá ${count} mục khỏi cây?`,
            action: `Xoá ${count} mục${chosen.sources ? ` và ${chosen.sources} nguồn` : ""}`,
            blocked: blocked || !count,
            strong: !blocked && count + chosen.sources > 1,
            body: (
              <>
                <ul className="studio-picked">
                  {chosen.nodes.map((n) => (
                    <li key={n.id}>{placeName("node", n.id, nodes)}</li>
                  ))}
                </ul>
                {chosen.held > 0 ? (
                  <Alert tone="warning">{chosen.held} nguồn bên trong đang xử lý hoặc chờ duyệt, chưa xoá được: đợi xong hoặc bỏ import trước.</Alert>
                ) : blocked ? (
                  <Alert tone="warning">Còn {chosen.sources} nguồn bên trong và bạn không có quyền xoá nguồn: chuyển chúng đi trước.</Alert>
                ) : chosen.sources > 0 ? (
                  <Alert tone="warning">{chosen.sources} nguồn bên trong cũng bị xoá.</Alert>
                ) : null}
              </>
            ),
          }}
        />
      )}
    </>
  );
}

/** In a card's header while rows are ticked: the server takes them all or none (§10.4). */
export function DeletePicked({
  url,
  names,
  verb,
  noun,
  note,
  option,
  forget,
  strong = false,
  onSettled,
  onClear,
  onDone,
  onFailed,
}: {
  /** Takes `{ids}`, and `items: true` when the option is ticked. */
  url: string;
  /** docs/specs/35 §12.9: what they put in the knowledge goes too; `on` is how it starts. */
  option?: { label: string; hint: string; on: boolean };
  /** The option with what it would take out; none when there is nothing. */
  forget: (ids: number[], choice: { label: string; hint: string; on: boolean }) => Promise<Question["choice"]>;
  names: ReadonlyMap<number, string>;
  /** Something among them asks for more care than their number does. */
  strong?: boolean;
  verb: "Xoá" | "Huỷ";
  noun: string;
  note: string;
  /** Read again, also after a refusal: somebody else changed them. */
  onSettled: () => void;
  onClear: () => void;
  onDone: (text: string) => void;
  onFailed: (text: string) => void;
}) {
  const [asking, setAsking] = useState<{ choice: Question["choice"] } | null>(null);
  const [busy, setBusy] = useState(false);
  const count = names.size;
  const what = `${count} ${noun}`;
  const close = () => setAsking(null);

  async function open() {
    try {
      setAsking({ choice: option && (await forget([...names.keys()], option)) });
    } catch (e) {
      onFailed(errorText(e));
    }
  }

  async function remove(withItems: boolean) {
    setBusy(true);
    try {
      await api.post(confirmed(url), { ids: [...names.keys()], ...(option ? { items: withItems } : {}) });
      onDone(`Đã ${verb.toLowerCase()} ${what}.`); // the parent takes this away with the picks
    } catch (e) {
      setAsking(null);
      onFailed(errorText(e));
      setBusy(false);
    }
    onSettled();
  }

  return (
    <>
      <span className="studio-picked-bar">
        <strong className="small">{count} đã chọn</strong>
        <IconButton icon="remove" tone="danger" label={`${verb} ${what} đã chọn`} onClick={() => void open()} />
        <IconButton icon="close" label="Bỏ chọn" onClick={onClear} />
      </span>
      {asking && (
        <ConfirmModal
          busy={busy}
          onClose={close}
          onAnswer={(a) => void remove(a.choice)}
          question={{
            title: `${verb} ${what}?`,
            action: `${verb} ${what}`,
            strong: count >= LARGE || strong,
            choice: asking.choice,
            body: (
              <>
                <ul className="studio-picked">
                  {[...names].map(([id, name]) => (
                    <li key={id}>{name}</li>
                  ))}
                </ul>
                <p className="small muted">{note}</p>
              </>
            ),
          }}
        />
      )}
    </>
  );
}

function AddNode({ projectId, module, onMade }: { projectId: number; module: TreeNode | null; onMade: (id: number) => void }) {
  // The module is the one chosen when the form opened, wherever the reader goes meanwhile.
  const [form, setForm] = useState<{ parent: TreeNode | null } | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const out = await api.post<{ id: number }>(`/docstudio/${projectId}/nodes`, {
        name: name.trim(),
        parent_id: form?.parent?.id ?? null,
      });
      setForm(null);
      setName("");
      setMessage(null);
      onMade(out.id);
    } catch (err) {
      setMessage(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (!form)
    return (
      <div className="row-actions">
        <button type="button" className="ghost sm" onClick={() => setForm({ parent: null })}>
          <Icon name="plus" size={14} /> Module
        </button>
        {module && (
          <button type="button" className="ghost sm" onClick={() => setForm({ parent: module })}>
            <Icon name="plus" size={14} /> Chức năng của {module.name}
          </button>
        )}
      </div>
    );
  return (
    <form className="stack" onSubmit={add}>
      <Message text={message} onClose={() => setMessage(null)} />
      <label className="adm-field">
        <span className="small muted">{form.parent ? `Tên chức năng trong ${form.parent.name}` : "Tên module"}</span>
        {/* eslint-disable-next-line jsx-a11y/no-autofocus -- opened by the button just pressed */}
        <input autoFocus value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
      </label>
      <div className="row-actions">
        <button type="submit" className="sm" disabled={busy || !name.trim()}>
          Thêm
        </button>
        <button type="button" className="ghost sm" onClick={() => setForm(null)}>
          Huỷ
        </button>
      </div>
    </form>
  );
}

function NodeActions({
  project,
  node,
  nodes,
  onDone,
  onError,
}: {
  project: StudioProject;
  node: TreeNode;
  nodes: TreeNode[];
  onDone: () => void;
  onError: (text: string) => void;
}) {
  async function run(work: () => Promise<unknown>) {
    try {
      await work();
      onDone();
    } catch (e) {
      onError(errorText(e));
    }
  }
  return (
    <>
      {studioHolds(project, "docstudio.node_edit") && (<IconButton
        icon="edit"
        label={`Đổi tên ${node.name}`}
        onClick={async () => {
          const what = node.kind === "module" ? "module" : "chức năng";
          const name = (await ask({ title: `Đổi tên ${what}`, action: "Lưu", danger: false, input: { label: "Tên mới", value: node.name, max: 200 } }))?.text;
          if (name && name !== node.name) void run(() => api.patch(`/docstudio/nodes/${node.id}`, { name }));
        }}
      />)}
      {studioHolds(project, "docstudio.node_delete") && (<IconButton
        icon="remove"
        label={`Xoá ${node.name}`}
        onClick={async () => {
          const inside = nodes.filter((n) => n.parent_id === node.id);
          const sure = await ask({
            title: `Xoá “${node.name}” khỏi cây?`,
            action: inside.length ? `Xoá ${inside.length + 1} mục` : "Xoá",
            strong: inside.length > 0,
            body: inside.length ? (
              <p>
                Xoá cả {inside.length} chức năng bên trong: {inside.map((n) => n.name).join(", ")}.
              </p>
            ) : undefined,
          });
          if (sure) void run(() => api.delete(confirmed(`/docstudio/nodes/${node.id}`)));
        }}
      />)}
    </>
  );
}

/* ---------------- the sources of a place ---------------- */

function SourceList({
  project,
  at,
  nodes,
  onOpen,
  picked,
  onPicked,
  inKb,
  above,
  onAbove,
}: {
  project: StudioProject;
  at: At;
  nodes: TreeNode[];
  onOpen: (id: number) => void;
  /** The sources ticked, by name. */
  picked: ReadonlyMap<number, string>;
  /** Absent without the right to delete. */
  onPicked?: (picked: ReadonlyMap<number, string>) => void;
  /** Whether the knowledge holds items here, shown below: then no source is not "nothing". */
  inKb: "yes" | "no" | "loading" | "unknown";
  /** The module of the function shown, when it has sources. */
  above: TreeNode | null;
  onAbove: (id: number) => void;
}) {
  const path = `/docstudio/${project.id}/sources?place=${at.place}${at.node_id ? `&node_id=${at.node_id}` : ""}`;
  const list = useApi<StudioSource[]>(path, { refreshInterval: pollSources });
  const workOf = useStudioWork(project.id, unsettled(list.data));
  const [type, setType] = useState<"all" | SourceType>("all");
  const [moving, setMoving] = useState<StudioSource | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const { data } = list;
  const types = SOURCE_TYPES.filter((t) => data?.some((s) => s.type === t));
  // A type whose last source went away no longer filters.
  const only = type !== "all" && types.length > 1 && types.includes(type) ? type : "all";
  // What went away, is out of sight, or is being read or approved now is no longer ticked.
  useEffect(() => {
    if (!data || !onPicked || !picked.size) return;
    const kept = [...picked].filter(([id]) => data.some((s) => s.id === id && !locked(s) && (only === "all" || s.type === only)));
    if (kept.length < picked.size) onPicked(new Map(kept));
  }, [data, picked, onPicked, only]);
  if (!list.data) return <Loading error={list.error} rows={4} />;
  const shown = list.data.filter((s) => only === "all" || s.type === only);

  /** A place not there yet is made on the way: that takes the right to add one. */
  const canAccept = (g: StudioSource["suggestion"]) =>
    g?.place === "common" || Boolean(g?.node_id) || studioHolds(project, "docstudio.node_add");

  function pick(s: StudioSource) {
    const next = new Map(picked);
    if (!next.delete(s.id)) next.set(s.id, s.name);
    onPicked?.(next);
  }

  async function askPlace(s: StudioSource) {
    setBusy(s.id);
    try {
      await api.post(`/docstudio/sources/${s.id}/suggest`, {});
      void refreshSources(project.id);
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  async function accept(s: StudioSource) {
    if (!s.suggestion) return;
    setBusy(s.id);
    try {
      await api.post(`/docstudio/sources/${s.id}/move`, acceptBody(s.suggestion));
    } catch (e) {
      setMessage(errorText(e));
    } finally {
      void refreshSources(project.id); // also after a refusal: somebody else changed it
      setBusy(null);
    }
  }

  if (!list.data.length && inKb === "loading") return <Loading rows={4} />;
  if (!list.data.length && inKb !== "no")
    return (
      <p className="small muted studio-no-source">
        Không có nguồn nào gắn riêng ở đây
        {inKb === "yes" ? "; các mục bên dưới được tách từ nguồn gắn ở nơi khác, đã xoá, hoặc nhập tay." : "."}
        {above && (
          <>
            {" "}
            <button type="button" className="link-btn" onClick={() => onAbove(above.id)}>
              Xem {above.counts.total} nguồn ở {above.name}
            </button>
          </>
        )}
      </p>
    );
  if (!list.data.length)
    return (
      <EmptyState icon="upload" title="Chưa có nguồn nào ở đây">
        {studioHolds(project, "docstudio.source_add") ? "Bấm Thêm nguồn để tải file, dán ảnh hoặc gắn link." : "Người có quyền DocStudio thêm nguồn ở đây."}
      </EmptyState>
    );
  return (
    <>
      <Stale error={list.error} onRetry={() => void list.mutate()} />
      <Message text={message} onClose={() => setMessage(null)} />
      {types.length > 1 && (
        <div className="toolbar">
          <Segmented
            label="Lọc theo loại nguồn"
            value={only}
            onChange={(t) => {
              setType(t);
              onPicked?.(NO_NAMES); // nothing out of sight stays ticked
            }}
            options={[
              { value: "all", label: `Tất cả (${list.data.length})` },
              ...types.map((t) => ({ value: t, label: `${TYPE_LABEL[t]} (${list.data?.filter((s) => s.type === t).length})` })),
            ]}
          />
        </div>
      )}
      <ul className={`studio-sources${picked.size ? " picking" : ""}`}>
        {shown.map((s) => {
          const proposed = suggestionText(s.suggestion, nodes);
          return (
            <li key={s.id} className={onPicked ? "studio-pick" : undefined}>
              {onPicked && (
                <input
                  type="checkbox"
                  checked={picked.has(s.id)}
                  disabled={locked(s)}
                  aria-label={`Chọn nguồn ${s.name}`}
                  title={locked(s) ? "Đang xử lý hoặc chờ duyệt: chưa xoá được" : undefined}
                  onChange={() => pick(s)}
                />
              )}
              <div className="studio-source-main">
                <button type="button" className="link-btn studio-source-name" onClick={() => onOpen(s.id)}>
                  {s.name}
                </button>
                <span className="small muted">
                  {TYPE_LABEL[s.type]} · bản {s.number}
                  {at.place === "node" && s.node_id !== at.node_id ? ` · ${placeName(s.place, s.node_id, nodes)}` : ""}
                  {` · ${s.created_by ?? "—"}, ${dateTime(s.created_at)}`}
                </span>
                {s.error && <span className="small studio-source-error">{s.error}</span>}
                {s.status === "working" && <WorkLine found={workOf("source", s.id) ?? workOf("import", s.import_id)} compact />}
                {s.place === "inbox" && (
                  <div className="studio-suggest small">
                    {s.suggestion?.status === "queued" ? (
                      s.status === "working" ? null : (
                        (workOf("source", s.id) && <WorkLine found={workOf("source", s.id)} compact />) || (
                          <span className="muted">AI đang xem nên gắn vào đâu…</span>
                        )
                      )
                    ) : proposed ? (
                      <span>
                        <Icon name="sparkle" size={12} /> AI đề xuất: <strong>{proposed}</strong>
                        {s.suggestion?.reason ? <span className="muted"> · {s.suggestion.reason}</span> : null}
                      </span>
                    ) : (
                      <span className="muted">{s.suggestion ? "AI chưa đề xuất được: chọn nơi gắn." : "Chưa gắn vào chức năng nào: chọn nơi gắn."}</span>
                    )}
                    {studioHolds(project, "docstudio.source_edit") && (
                      <span className="row-actions">
                        {!proposed && s.suggestion?.status !== "queued" && s.status !== "working" && s.status !== "unreadable" && (
                          <button
                            type="button"
                            className="ghost sm"
                            disabled={busy === s.id}
                            title="Một lần gọi model nhỏ (tốn ngân sách LLM)"
                            onClick={() => void askPlace(s)}
                          >
                            <Icon name="sparkle" size={12} /> Nhờ AI đề xuất
                          </button>
                        )}
                        {proposed && canAccept(s.suggestion) && (
                          <button type="button" className="sm" disabled={busy === s.id} onClick={() => void accept(s)}>
                            Chấp nhận
                          </button>
                        )}
                        <button type="button" className="ghost sm" disabled={busy === s.id} onClick={() => setMoving(s)}>
                          {proposed ? "Chọn khác" : "Chọn nơi gắn"}
                        </button>
                      </span>
                    )}
                  </div>
                )}
              </div>
              <span className="studio-source-state">
                {s.changed_at && (
                  <Pill tone="warn" title={`Phát hiện ${dateTime(s.changed_at)}`}>
                    Trang đã đổi
                  </Pill>
                )}
                <Pill tone={STATUS[s.status].tone}>{statusText(s)}</Pill>
              </span>
            </li>
          );
        })}
      </ul>
      {moving && <MoveSource source={moving} project={project} nodes={nodes} onClose={() => setMoving(null)} />}
    </>
  );
}

interface SourcePart {
  n: number;
  heading: string;
  chars: number;
  line: number;
  node_id: number | null;
}

/** docs/specs/35 §12.6: a document cut by its own headings, each part put at its function. */
function SplitSource({
  source,
  project,
  nodes,
  onClose,
  onDone,
}: {
  source: StudioSource;
  project: StudioProject;
  nodes: TreeNode[];
  onClose: () => void;
  onDone: (made: number) => void;
}) {
  const found = useApi<{ version_id: number; parts: SourcePart[]; module_id: number | null }>(`/docstudio/sources/${source.id}/parts`);
  const modules = nodes.filter((n) => n.parent_id === null);
  const canAdd = studioHolds(project, "docstudio.node_add");
  // "" until the parts arrive; "new" = a module named here.
  const [module, setModule] = useState<string>("");
  const [moduleName, setModuleName] = useState("");
  // Per part: "" left out, "common", "new" (a function named after it), or a node's id.
  const [to, setTo] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const parts = found.data?.parts;
  useEffect(() => {
    if (!found.data) return;
    setModule(String(found.data.module_id ?? modules[0]?.id ?? (canAdd ? "new" : "")));
    setTo(Object.fromEntries(found.data.parts.map((p) => [p.n, p.node_id ? String(p.node_id) : canAdd ? "new" : ""])));
    // Once, when the parts arrive.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [found.data]);
  const kept = (parts ?? []).filter((p) => to[p.n]);
  const needsModule = kept.some((p) => to[p.n] === "new");
  const ready = kept.length > 0 && (!needsModule || (module === "new" ? moduleName.trim() !== "" : module !== ""));

  async function cut() {
    setBusy(true);
    setMessage(null);
    try {
      const made = await api.post<StudioSource[]>(`/docstudio/sources/${source.id}/split`, {
        ...(module === "new" ? { module: moduleName.trim() } : module ? { module_id: Number(module) } : {}),
        version_id: found.data?.version_id,
        parts: kept.map((p) => {
          const v = to[p.n];
          return v === "common" ? { n: p.n, place: "common" } : v === "new" ? { n: p.n, place: "new", name: p.heading } : { n: p.n, place: "node", node_id: Number(v) };
        }),
      });
      await refreshSources(project.id);
      onDone(made.length);
    } catch (e) {
      setMessage(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Modal
      title="Chia nhỏ tài liệu theo chức năng"
      onClose={onClose}
      busy={busy}
      width={760}
      footer={
        <>
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>
            Giữ nguyên 1 nguồn
          </button>
          <button type="button" className="primary" onClick={cut} disabled={busy || !ready}>
            {busy ? "Đang chia…" : `Chia thành ${kept.length} nguồn`}
          </button>
        </>
      }
    >
      <div className="stack">
        {source.status === "in_kb" && (
          <Alert tone="warning">
            Nguồn này đã vào kho. Các phần sau khi chia sẽ chờ đưa vào kho lại, nên cùng nội dung có thể vào kho hai lần: xoá các mục cũ của nó ở “Đã có trong kho” trước khi đưa các phần vào.
          </Alert>
        )}
        <Message text={message} onClose={() => setMessage(null)} />
        <p className="small muted">
          <strong>{source.name}</strong> được tách theo các tiêu đề của chính nó (không dùng AI). Mỗi phần giữ lại trở thành một nguồn riêng gắn vào chức năng bạn chọn; tài liệu gốc được giữ ở module để tra cứu và không vào kho lần nữa.
        </p>
        {found.error ? (
          <Alert tone="error">{errorText(found.error)}</Alert>
        ) : !parts ? (
          <Loading rows={4} />
        ) : parts.length === 0 ? (
          <p className="muted">Không tìm thấy từ hai tiêu đề trở lên trong tài liệu này (dạng “# Tiêu đề”, “1. Tiêu đề”, “Chương 2: …”): không có gì để chia.</p>
        ) : (
          <>
            <div className="grid two">
              <label className="adm-field">
                <span className="small muted">Module chứa các chức năng mới</span>
                <select value={module} disabled={busy} onChange={(e) => setModule(e.target.value)}>
                  {modules.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name}
                    </option>
                  ))}
                  {canAdd && <option value="new">＋ Tạo module mới…</option>}
                </select>
              </label>
              {module === "new" && (
                <label className="adm-field">
                  <span className="small muted">Tên module mới</span>
                  <input value={moduleName} maxLength={120} disabled={busy} onChange={(e) => setModuleName(e.target.value)} />
                </label>
              )}
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Phần (theo tiêu đề trong tài liệu)</th>
                    <th>Vị trí</th>
                    <th>Gắn vào chức năng</th>
                  </tr>
                </thead>
                <tbody>
                  {parts.map((p) => (
                    <tr key={p.n} className={to[p.n] ? undefined : "muted"}>
                      <td>
                        Phần {p.n}: {p.heading}
                      </td>
                      <td className="small muted">
                        dòng {p.line} · {p.chars.toLocaleString("vi-VN")} ký tự
                      </td>
                      <td>
                        <select aria-label={`Gắn phần ${p.n}`} value={to[p.n] ?? ""} disabled={busy} onChange={(e) => setTo({ ...to, [p.n]: e.target.value })}>
                          <option value="">— Không gắn (bỏ phần này) —</option>
                          <option value="common">Chung toàn dự án</option>
                          {canAdd && <option value="new">＋ {p.heading} (chức năng mới)</option>}
                          {nodes
                            .filter((n) => n.parent_id !== null)
                            .map((n) => (
                              <option key={n.id} value={n.id}>
                                {placeName("node", n.id, nodes)}
                              </option>
                            ))}
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}

function MoveSource({
  source,
  project,
  nodes,
  onClose,
}: {
  source: StudioSource;
  project: StudioProject;
  nodes: TreeNode[];
  onClose: () => void;
}) {
  const here = source.place === "node" ? String(source.node_id) : source.place;
  const [to, setTo] = useState(here === "inbox" ? "" : here);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function move() {
    setBusy(true);
    try {
      const body = to === "common" ? { place: "common" } : { place: "node", node_id: Number(to) };
      await api.post(`/docstudio/sources/${source.id}/move`, body);
      await refreshSources(project.id);
      onClose();
    } catch (e) {
      setMessage(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Modal
      title={`Gắn “${source.name}”`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>
            Đóng
          </button>
          <button type="button" className="primary" onClick={move} disabled={busy || !to || to === here}>
            Gắn vào đây
          </button>
        </>
      }
    >
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        <label className="adm-field">
          <span className="small muted">Nơi gắn</span>
          <select value={to} onChange={(e) => setTo(e.target.value)}>
            <option value="" disabled>
              Chọn module hoặc chức năng
            </option>
            <option value="common">Chung toàn dự án</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {placeName("node", n.id, nodes)}
              </option>
            ))}
          </select>
        </label>
        {source.status === "in_kb" && (
          <Alert tone="info">Nguồn sẽ chờ đưa vào kho lại ở nơi mới. Các mục đã vào kho giữ nguyên chỗ cũ.</Alert>
        )}
      </div>
    </Modal>
  );
}

/* ---------------- adding ---------------- */

interface Draft {
  text: string;
  url: string;
  env: Env | "";
  watch: boolean;
  repo: string;
  ref: string;
  path: string;
}
const MAX_FILES = 20; // chosen at once
const EMPTY: Draft = { text: "", url: "", env: "", watch: false, repo: "", ref: "", path: "" };

function AddSource({
  project,
  at: opened,
  nodes,
  figma,
  onClose,
  onAdded,
}: {
  project: StudioProject;
  at: At;
  nodes: TreeNode[];
  figma: boolean;
  onClose: () => void;
  onAdded: () => void;
}) {
  const [type, setType] = useState<SourceType>("doc");
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // docs/specs/35 §12: a place is proposed by the model only when the person ticks it.
  const [suggest, setSuggest] = useState(false);
  // "Gắn vào chức năng": it opens on the place shown and may be sent elsewhere.
  const [where, setWhere] = useState<At>(opened);
  const at: At = suggest ? { place: "inbox", node_id: null } : where;
  const askAi = suggest;
  // docs/specs/38 §11: it may be a document there is already, kept as one in the library.
  const mayRegister = studioHolds(project, "docstudio.draft");
  const [kind, setKind] = useState<UploadKind | "">("");
  const [alsoItems, setAlsoItems] = useState(true);

  async function save() {
    setBusy(true);
    setMessage(null);
    const failed: string[] = [];
    const left: File[] = [];
    let added = 0;
    /** The source is kept whatever becomes of this. */
    const register = async (id: number, name: string) => {
      if (!kind || type !== "doc") return;
      try {
        await api.post(`/docstudio/sources/${id}/document`, { kind, keep_only: !alsoItems, submit: true });
      } catch (e) {
        failed.push(`${name}: đã thêm nguồn nhưng chưa vào kho tài liệu (${errorText(e)}). Mở nguồn rồi bấm Thêm vào kho tài liệu${alsoItems ? "" : " và tích Chỉ lưu trữ"}.`);
      }
    };
    for (const file of files) {
      const query = new URLSearchParams({ type, place: at.place, filename: file.name });
      if (askAi) query.set("suggest", "true");
      if (at.node_id) query.set("node_id", String(at.node_id));
      if (note.trim()) query.set("note", note.trim());
      if (type === "ui") {
        query.set("url", draft.url.trim());
        if (draft.env) query.set("env", draft.env);
      }
      try {
        const made = await api.postRaw<StudioSource>(`/docstudio/${project.id}/sources/upload?${query}`, file);
        added += 1;
        await register(made.id, file.name);
      } catch (e) {
        failed.push(`${file.name || "ảnh dán"}: ${errorText(e)}`);
        left.push(file);
      }
    }
    if (!files.length && hasBody(type, draft)) {
      try {
        const made = await api.post<StudioSource>(`/docstudio/${project.id}/sources`, { ...at, suggest: askAi, type, note: note.trim() || null, ...bodyOf(type, draft) });
        added += 1;
        setDraft(EMPTY);
        await register(made.id, made.name);
      } catch (e) {
        failed.push(errorText(e));
      }
    }
    setBusy(false);
    if (added) onAdded();
    if (!failed.length) return onClose();
    setFiles(left);
    setMessage(failed.join(" "));
  }

  const screenReady = type !== "ui" || (draft.url.trim() !== "" && draft.env !== "");
  const ready = (files.length > 0 && screenReady) || hasBody(type, draft);
  return (
    <Modal
      title="Thêm nguồn"
      onClose={onClose}
      busy={busy}
      width={640}
      footer={
        <>
          <button type="button" className="ghost" onClick={onClose} disabled={busy}>
            Đóng
          </button>
          <button type="button" className="primary" onClick={save} disabled={busy || !ready}>
            {busy ? "Đang thêm…" : "Thêm nguồn"}
          </button>
        </>
      }
    >
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        <div className="studio-types" role="radiogroup" aria-label="Loại nguồn">
          {SOURCE_TYPES.map((t) => (
            <button
              key={t}
              type="button"
              role="radio"
              aria-checked={type === t}
              className={`gen-format${type === t ? " active" : ""}`}
              disabled={busy}
              onClick={() => {
                if (t === type) return;
                setType(t);
                setFiles([]);
                setDraft(EMPTY); // nothing typed for another type is sent along
                setMessage(null);
              }}
            >
              <span className="gen-format-name">{TYPE_LABEL[t]}</span>
              <span className="small muted">{TYPE_HINT[t]}</span>
            </button>
          ))}
        </div>
        <ContentFields project={project} type={type} draft={draft} onDraft={setDraft} files={files} onFiles={setFiles} onNote={setMessage} figma={figma} busy={busy} />
        <label className="adm-field">
          <span className="small muted">Gắn vào chức năng</span>
          <select
            value={suggest ? "inbox" : where.place === "node" ? String(where.node_id) : where.place}
            disabled={busy || suggest}
            onChange={(e) => {
              const v = e.target.value;
              setWhere(v === "inbox" || v === "common" ? { place: v, node_id: null } : { place: "node", node_id: Number(v) });
            }}
          >
            <option value="inbox">Chưa phân loại</option>
            <option value="common">Chung toàn dự án</option>
            {nodes.map((n) => (
              <option key={n.id} value={n.id}>
                {placeName("node", n.id, nodes)}
              </option>
            ))}
          </select>
        </label>
        <label className="inline-check small">
          <input type="checkbox" checked={suggest} disabled={busy} onChange={(e) => setSuggest(e.target.checked)} />
          Chưa rõ thuộc chức năng nào – đưa vào “Chưa phân loại” và để AI đề xuất nơi gắn (bỏ chọn và chọn “Chưa phân loại” ở trên nếu muốn tự gắn sau, không dùng AI)
        </label>
        {type === "doc" && mayRegister && (
          <>
            <KindField value={kind} onChange={setKind} none="Chỉ là nguồn nghiệp vụ, không đưa vào kho tài liệu" />
            {kind && (
              <>
                <p className="small muted">File được giữ nguyên và gửi duyệt như tài liệu; người duyệt lần import chứa file này, nếu có quyền duyệt tài liệu, duyệt luôn tài liệu cùng lúc. Duyệt xong thì hiện ở Kho nghiệp vụ, {at.place === "node" ? "đúng chức năng đã gắn" : "nhóm Chưa phân loại cho đến khi được gắn chức năng"}.</p>
                <label className="inline-check small">
                  <input type="checkbox" checked={alsoItems} disabled={busy} onChange={(e) => setAlsoItems(e.target.checked)} />
                  Cũng dùng để tách mục nghiệp vụ (bỏ chọn: chỉ lưu trữ)
                </label>
              </>
            )}
          </>
        )}
        <label className="adm-field">
          <span className="small muted">Ghi chú cho AI (tuỳ chọn)</span>
          <input disabled={busy} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} placeholder="Vd. chỉ phần hoàn tiền là mới" />
        </label>
      </div>
    </Modal>
  );
}

const hasBody = (type: SourceType, d: Draft) =>
  (type === "doc" && d.text.trim() !== "") || ((type === "web" || type === "mockup") && d.url.trim() !== "") || (type === "code" && d.repo !== "");

function bodyOf(type: SourceType, d: Draft): Record<string, unknown> {
  if (type === "doc") return { text: d.text };
  if (type === "code") return { project_id: Number(d.repo), ref: d.ref.trim() || null, path: d.path.trim() || null };
  return { url: d.url.trim(), ...(type === "web" ? { watch: d.watch } : {}) };
}

/** The fields of one kind of source: shared by adding one and by "Thay bản mới". */
function ContentFields({
  project,
  type,
  draft,
  onDraft,
  files,
  onFiles,
  onNote,
  figma,
  busy,
  replacing = false,
}: {
  project: StudioProject;
  type: SourceType;
  draft: Draft;
  onDraft: (d: Draft) => void;
  files: File[];
  onFiles: (f: File[]) => void;
  onNote: (text: string | null) => void;
  figma: boolean;
  busy: boolean;
  replacing?: boolean;
}) {
  const repos = useApi<Repo[]>(type === "code" ? `/docstudio/${project.id}/repos` : null);
  const set = (patch: Partial<Draft>) => onDraft({ ...draft, ...patch });

  function take(picked: File[]) {
    if (busy || !picked.length) return;
    const good = picked.filter((f) => fits(type, f) && !tooLarge(type, f));
    const wrong = picked.filter((f) => !fits(type, f)).map((f) => f.name);
    const large = picked.filter((f) => fits(type, f) && tooLarge(type, f)).map((f) => `${f.name} (${(f.size / 1048576).toFixed(1)} MB)`);
    const room = replacing ? 1 : MAX_FILES - files.length;
    const over = good.slice(room).map((f) => f.name);
    const notes = [
      wrong.length ? `Lỗi: loại ${TYPE_LABEL[type]} không nhận ${wrong.join(", ")}${type === "doc" ? " (chỉ nhận docx, doc, pdf, xlsx, md, txt)" : ""}.` : "",
      large.length ? `Lỗi: mỗi tài liệu tối đa ${DOC_MAX_MB} MB, chưa lấy ${large.join(", ")}.` : "",
      over.length ? `Lỗi: tối đa ${replacing ? 1 : MAX_FILES} file mỗi lần, chưa lấy ${over.join(", ")}.` : "",
    ].filter(Boolean);
    onNote(notes.join(" ") || null);
    if (good.length) onFiles(replacing ? good.slice(0, 1) : [...files, ...good.slice(0, room)]);
  }

  const upload = type === "doc" || type === "mockup" || type === "ui" || type === "image";
  // Pasting works anywhere in the dialog, as long as it is a picture and one fits here.
  const latest = useRef(take);
  latest.current = take;
  useEffect(() => {
    if (!upload || type === "doc") return;
    const paste = (e: ClipboardEvent) => {
      const images = Array.from(e.clipboardData?.files ?? []).filter((f) => f.type.startsWith("image/"));
      if (!images.length) return;
      e.preventDefault();
      latest.current(images);
    };
    document.addEventListener("paste", paste);
    return () => document.removeEventListener("paste", paste);
  }, [upload, type]);

  return (
    <>
      {type === "ui" && !replacing && (
        <div className="studio-pair">
          <label className="adm-field">
            <span className="small muted">Link trang</span>
            <input type="url" value={draft.url} maxLength={2000} onChange={(e) => set({ url: e.target.value })} placeholder="https://…" />
          </label>
          <label className="adm-field">
            <span className="small muted">Môi trường</span>
            <select value={draft.env} onChange={(e) => set({ env: e.target.value as Env })}>
              <option value="" disabled>
                Chọn môi trường
              </option>
              {(Object.keys(ENV) as Env[]).map((k) => (
                <option key={k} value={k}>
                  {ENV[k]}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      {upload && (
        <div
          className="studio-drop"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            take(Array.from(e.dataTransfer.files));
          }}
        >
          <label className="adm-field">
            <span className="small muted">
              {type === "doc" ? "Chọn hoặc kéo thả file vào đây" : "Chọn, kéo thả hoặc dán (Ctrl+V)"}
            </span>
            <input
              type="file"
              multiple={!replacing}
              disabled={busy}
              accept={type === "doc" ? ".md,.markdown,.txt,.doc,.docx,.xlsx,.pdf" : type === "mockup" ? "image/*,.html,.htm" : "image/*"}
              onChange={(e) => {
                take(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
          </label>
          {files.length > 0 && (
            <ul className="small">
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`}>
                  <Icon name="file" size={12} /> {f.name || "ảnh dán"}{" "}
                  <IconButton icon="close" size={12} label={`Bỏ ${f.name || "ảnh dán"}`} disabled={busy} onClick={() => onFiles(files.filter((_, j) => j !== i))} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {type === "doc" && files.length === 0 && (
        <label className="adm-field">
          <span className="small muted">Hoặc dán văn bản</span>
          <textarea rows={6} disabled={busy} value={draft.text} maxLength={200_000} onChange={(e) => set({ text: e.target.value })} />
        </label>
      )}
      {(type === "web" || (type === "mockup" && figma && files.length === 0)) && (
        <label className="adm-field">
          <span className="small muted">{type === "web" ? "Link trang" : "Hoặc link Figma (file hoặc frame)"}</span>
          <input type="url" value={draft.url} maxLength={2000} onChange={(e) => set({ url: e.target.value })} placeholder="https://…" />
        </label>
      )}
      {type === "mockup" && !figma && <p className="small muted">Link Figma chưa bật ở hệ thống này: dùng ảnh hoặc file HTML.</p>}
      {type === "web" && !replacing && (
        <label className="small">
          <input type="checkbox" checked={draft.watch} onChange={(e) => set({ watch: e.target.checked })} /> Theo dõi: mỗi ngày kiểm tra một lần, báo tôi khi trang đổi
        </label>
      )}
      {type === "code" && (
        <>
          <label className="adm-field">
            <span className="small muted">Repo</span>
            <select value={draft.repo} onChange={(e) => set({ repo: e.target.value })} disabled={!repos.data}>
              <option value="" disabled>
                {repos.error ? "Không tải được danh sách repo" : repos.data ? "Chọn repo" : "Đang tải…"}
              </option>
              {repos.data?.map((r) => (
                <option key={r.id} value={r.id} disabled={!r.llm_allowed}>
                  {r.path}
                  {r.llm_allowed ? "" : " (không cho gửi code tới LLM)"}
                </option>
              ))}
            </select>
          </label>
          <div className="studio-pair">
            <label className="adm-field">
              <span className="small muted">Thư mục hoặc file</span>
              <input value={draft.path} maxLength={500} onChange={(e) => set({ path: e.target.value })} placeholder="src/payment" />
            </label>
            <label className="adm-field">
              <span className="small muted">Nhánh (trống: nhánh mặc định)</span>
              <input
                value={draft.ref}
                maxLength={255}
                onChange={(e) => set({ ref: e.target.value })}
                placeholder={repos.data?.find((r) => String(r.id) === draft.repo)?.default_branch ?? ""}
              />
            </label>
          </div>
        </>
      )}
    </>
  );
}

/* ---------------- one source ---------------- */

function SourceDrawer({ id, project, nodes, onClose }: { id: number; project: StudioProject; nodes: TreeNode[]; onClose: () => void }) {
  const row = useApi<SourceDetail>(`/docstudio/sources/${id}`, { refreshInterval: pollSource });
  const workOf = useStudioWork(project.id, row.data ? unsettled([row.data]) : false);
  const tree = useApi<SourceTree>(`/docstudio/${project.id}/tree`);
  const [shown, setShown] = useState<number | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [moving, setMoving] = useState(false);
  const [splitting, setSplitting] = useState(false);
  const [registering, setRegistering] = useState(false);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const s = row.data;
  const version = s?.versions.find((v) => v.id === shown) ?? s?.versions[0];

  async function run(work: () => Promise<unknown>, done?: string): Promise<boolean> {
    setBusy(true);
    setMessage(null);
    try {
      await work();
      if (done) setMessage(done);
      return true;
    } catch (e) {
      setMessage(errorText(e));
      return false;
    } finally {
      await refreshSources(project.id).catch(() => undefined); // also after a refusal
      setBusy(false);
    }
  }

  async function replace(type: SourceType) {
    const ok = await run(
      () =>
        files.length
          ? api.postRaw(`/docstudio/sources/${id}/versions/upload?filename=${encodeURIComponent(files[0].name)}`, files[0])
          : api.post(`/docstudio/sources/${id}/versions`, bodyOf(type, draft)),
      "Đã thêm bản mới. Bấm Đưa vào kho khi sẵn sàng.",
    );
    if (!ok) return;
    setReplacing(false);
    setDraft(EMPTY);
    setFiles([]);
    setShown(null);
  }

  const gone = row.error instanceof ApiError && row.error.status === 404;
  const editable = studioHolds(project, "docstudio.source_edit") && s && !locked(s);
  const deletable = studioHolds(project, "docstudio.source_delete") && s && !locked(s);
  return (
    <Drawer
      title={s?.name ?? "Nguồn"}
      onClose={onClose}
    >
      {gone || !s || !version ? (
        <Loading error={row.error} rows={6} />
      ) : (
        <div className="stack">
          <Stale error={row.error} onRetry={() => void row.mutate()} />
          <Message text={message} onClose={() => setMessage(null)} />
          <div className="toolbar">
            <Pill tone={STATUS[s.status].tone}>{statusText(s)}</Pill>
            <Pill>{TYPE_LABEL[s.type]}</Pill>
            <span className="small muted">{placeName(s.place, s.node_id, nodes)}</span>
          </div>
          <WorkLine found={workOf("source", s.id) ?? (s.status === "working" ? workOf("import", s.import_id) : undefined)} />
          {(editable || deletable) && (
            <div className="row-actions">
              {editable && (
                <>
                  {rereadable(s) && (
                    <button type="button" className="sm" disabled={busy} onClick={() => void run(() => api.post(`/docstudio/sources/${id}/reread`), "Đang đọc lại.")}>
                      Đọc lại
                    </button>
                  )}
                  <button type="button" className="sm" disabled={busy} onClick={() => setReplacing(!replacing)}>
                    Thay bản mới
                  </button>
                  <button type="button" className="ghost sm" disabled={busy} onClick={() => setMoving(true)}>
                    Chuyển
                  </button>
                  {(s.type === "doc" || s.type === "web") && (s.status === "new" || s.status === "in_kb") && (
                    <button type="button" className="ghost sm" disabled={busy} title="Tách theo tiêu đề trong tài liệu; mỗi phần thành một nguồn gắn vào đúng chức năng" onClick={() => setSplitting(true)}>
                      Chia nhỏ theo chức năng
                    </button>
                  )}
                </>
              )}
              {s.type === "doc" && version.id === s.version_id && version.state === "ready" && studioHolds(project, "docstudio.draft") && !s.documents.some((x) => x.number === s.number || x.status !== "approved") && (
                <button type="button" className="sm" disabled={busy} title="Giữ nguyên file và duyệt như một BRD, SRS…" onClick={() => setRegistering(true)}>
                  Thêm vào kho tài liệu
                </button>
              )}
              {deletable && (
                <button
                  type="button"
                  className="ghost sm"
                  disabled={busy}
                  onClick={async () => {
                    // docs/specs/35 §12.9: what it put in the knowledge goes only when asked.
                    let choice;
                    try {
                      if (studioHolds(project, "docstudio.kb_delete"))
                        choice = await forgetChoice(project.id, { sources: [id] }, {
                          label: "Gỡ luôn các mục nguồn này đã đưa vào kho",
                          hint: "Tạo một phiên bản kho mới. Không tick thì các mục trong kho giữ nguyên.",
                        });
                    } catch (e) {
                      return setMessage(errorText(e));
                    }
                    const sure = await ask({ title: `Xoá nguồn “${s.name}”?`, action: "Xoá nguồn", choice });
                    if (!sure) return;
                    const items = sure.choice;
                    setBusy(true);
                    try {
                      await api.delete(confirmed(`/docstudio/sources/${id}${items ? "?items=true" : ""}`));
                      if (items) void mutateGlobal(`/docstudio/${project.id}/kb`);
                      onClose(); // the drawer would otherwise ask again for a source that is gone
                    } catch (e) {
                      setBusy(false);
                      setMessage(errorText(e));
                    }
                    void refreshSources(project.id);
                  }}
                >
                  Xoá
                </button>
              )}
            </div>
          )}
          {s.changed_at && (
            <Alert tone="warning">Trang đã đổi từ {dateTime(s.changed_at)}. Bấm Đọc lại để lấy bản mới rồi đưa vào kho.</Alert>
          )}
          {s.error && <Alert tone="error">{s.error}</Alert>}
          {s.status === "review" && s.import_id && <p className="small muted">Đang chờ duyệt ở import #{s.import_id}.</p>}
          {s.note && <p className="small">Ghi chú: {s.note}</p>}
          {s.no_original && <Alert tone="warning">Nguồn này được tải lên trước khi hệ thống lưu file gốc nên chỉ còn phần chữ. Bấm Thay bản mới và tải lại file để có hình và bản gốc.</Alert>}
          {s.documents.length > 0 && (
            <p className="small">
              Kho tài liệu:{" "}
              {s.documents.map((x, i) => (
                <span key={x.id}>
                  {i > 0 && ", "}
                  <Link href={`/docstudio?project=${project.id}&tab=docs&doc=${x.id}`}>
                    {DOC_KIND[x.kind as DocKind]} #{x.id}
                  </Link>{" "}
                  ({(DOC_STATUS[x.status]?.text ?? x.status).toLowerCase()})
                </span>
              ))}
            </p>
          )}
          {s.type === "doc" && editable && s.status !== "in_kb" && s.status !== "split" && (
            <label className="inline-check small">
              <input type="checkbox" checked={s.keep_only} disabled={busy} onChange={(e) => void run(() => api.patch(`/docstudio/sources/${id}`, { keep_only: e.target.checked }))} />
              Chỉ lưu trữ, không tách thành mục nghiệp vụ
            </label>
          )}
          {s.type === "web" && studioHolds(project, "docstudio.source_edit") && (
            <label className="small">
              <input
                type="checkbox"
                checked={s.watch}
                disabled={busy}
                onChange={(e) => void run(() => api.patch(`/docstudio/sources/${id}`, { watch: e.target.checked }))}
              />{" "}
              Theo dõi: mỗi ngày kiểm tra một lần, báo khi trang đổi
            </label>
          )}
          {replacing && editable && (
            <div className="studio-proposal">
              <ContentFields
                project={project}
                type={s.type}
                draft={draft}
                onDraft={setDraft}
                files={files}
                onFiles={setFiles}
                onNote={setMessage}
                figma={tree.data?.figma ?? false}
                busy={busy}
                replacing
              />
              <div className="row-actions">
                <button
                  type="button"
                  className="primary sm"
                  disabled={busy || (!files.length && !hasBody(s.type, draft))}
                  onClick={() => void replace(s.type)}
                >
                  Lưu bản mới
                </button>
                <button type="button" className="ghost sm" disabled={busy} onClick={() => setReplacing(false)}>
                  Huỷ
                </button>
              </div>
            </div>
          )}
          {s.versions.length > 1 && (
            <label className="adm-field">
              <span className="small muted">Phiên bản</span>
              <select value={version.id} onChange={(e) => setShown(Number(e.target.value))}>
                {s.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    Bản {v.number} · {dateTime(v.created_at)} · {v.created_by ?? "—"}
                    {v.kb_version ? ` · kho v${v.kb_version}` : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
          <VersionContent key={version.id} version={version} type={s.type} name={s.name} />
        </div>
      )}
      {registering && s && (
        <RegisterDocument
          projectId={project.id}
          source={s}
          at={nodes.find((n) => n.id === s.node_id)?.key ?? null}
          before={s.documents.find((x) => x.status === "approved")?.id}
          onClose={() => setRegistering(false)}
          onDone={(d) => {
            setRegistering(false);
            setMessage(d.status === "review" ? "Đã gửi duyệt vào kho tài liệu." : "Đã lưu nháp ở tab Sinh tài liệu.");
            void refreshSources(project.id);
            void row.mutate();
          }}
        />
      )}
      {moving && s && <MoveSource source={s} project={project} nodes={nodes} onClose={() => setMoving(false)} />}
      {splitting && s && (
        <SplitSource
          source={s}
          project={project}
          nodes={nodes}
          onClose={() => setSplitting(false)}
          onDone={(n) => {
            setSplitting(false);
            setMessage(`Đã chia thành ${n} nguồn theo chức năng; tài liệu gốc được giữ ở module để tra cứu.`);
            void row.mutate();
          }}
        />
      )}
    </Drawer>
  );
}

function VersionContent({ version, type, name }: { version: SourceVersion; type: SourceType; name: string }) {
  const { meta } = version;
  const textual = version.state === "ready" && !meta.mime && type !== "code";
  return (
    <>
      {meta.url && (
        <p className="small">
          <ExternalLink href={meta.url}>{meta.url}</ExternalLink>
          {meta.env ? ` · ${ENV[meta.env]}` : ""}
        </p>
      )}
      {version.state === "queued" && <Loading>Đang đọc nguồn…</Loading>}
      {version.state === "failed" && version.error && <p className="small muted">{version.error}</p>}
      {type === "code" && (
        <>
          <p className="small">
            {meta.repo} · nhánh {meta.ref}
            {meta.commit ? ` · commit ${meta.commit.slice(0, 8)}` : ""}
          </p>
          {meta.files && (
            <ul className="small mono">
              {meta.files.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          )}
        </>
      )}
      {meta.mime && <OriginalPicture versionId={version.id} name={name} />}
      {textual && <OriginalText versionId={version.id} />}
    </>
  );
}
