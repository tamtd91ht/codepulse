"use client";

/** AI help on a set of test cases, decided proposal by proposal, and the questions a document
 * leaves open (docs/specs/38 §5.1). */

import { useEffect, useRef, useState } from "react";

import { ask } from "@/components/Confirm";
import { Alert, Loading, Message, Pill } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import { CATEGORY, PRIORITY, type DocDetail, type StudioCase } from "@/lib/docstudio";
import { differences } from "@/lib/docstudioCases";

type Kind = "missing" | "review" | "rewrite" | "regen";
interface Proposal {
  id: number;
  op: "add" | "change" | "drop" | "keep";
  case_id: number | null;
  case: StudioCase | null;
  reason: string;
  state: "open" | "accepted" | "refused";
  changed: boolean;
}
interface Run {
  id: number;
  kind: Kind;
  status: "queued" | "writing" | "ready" | "failed";
  proposals: Proposal[];
  error: string | null;
  note: string | null;
  running: boolean;
}

const KIND: Record<Kind, string> = {
  missing: "Gợi ý test case còn thiếu",
  review: "Rà test case trùng hoặc mơ hồ",
  rewrite: "Viết lại bước cho rõ",
  regen: "Viết lại test case bị ảnh hưởng",
};
const OP: Record<Proposal["op"], { text: string; tone: "good" | "info" | "bad" | "warn" }> = {
  add: { text: "Thêm", tone: "good" },
  change: { text: "Sửa", tone: "info" },
  drop: { text: "Bỏ", tone: "bad" },
  keep: { text: "Cần xem lại", tone: "warn" },
};
const saidOf = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : "không kết nối được máy chủ"}`;

export interface Shared {
  doc: DocDetail;
  /** Saves what is typed; false when something cannot be. */
  settled: () => Promise<boolean>;
  /** A change of the document made on the server, given its hash: nothing is typed or saved
   * meanwhile. False when it was not made; throws what the server refused. */
  change: (call: (hash: string) => Promise<DocDetail>) => Promise<boolean>;
  /** The document as the server has it now. */
  reload: () => void;
}

export function CaseAssist({ doc, settled, change, reload }: Shared) {
  const path = `/docstudio/docs/${doc.id}/assist`;
  const run = useApi<Run | null>(path, { refreshInterval: (now) => (now?.running ? 4000 : 0) });
  const [kind, setKind] = useState<Kind>("missing");
  const [target, setTarget] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const r = run.data;
  const running = Boolean(r?.running);
  const open = r?.status === "ready" ? r.proposals.filter((p) => p.state === "open") : [];
  const ready = r?.status === "ready" ? r.id : null;
  useEffect(() => {
    if (ready !== null) setPicked(new Set());
  }, [ready]);
  const cases = doc.result?.cases ?? [];
  // A case changed since the AI read it is told apart by the server.
  const hash = useRef(doc.content_hash);
  const { mutate } = run;
  useEffect(() => {
    if (hash.current === doc.content_hash) return;
    hash.current = doc.content_hash;
    if (ready !== null) void mutate();
  }, [doc.content_hash, mutate, ready]);

  async function act(call: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setMessage(null);
    try {
      await call();
    } catch (e) {
      setMessage(saidOf(e));
      if (e instanceof ApiError && e.status === 409) {
        void run.mutate();
        reload();
      }
    } finally {
      setBusy(false);
    }
  }

  async function start(what: Kind, to = "") {
    if (!(await settled())) return;
    const hit = what === "regen" ? doc.stale_keys.map((key) => ({ key, on: cases.filter((c) => c.refs.includes(key)) })) : [];
    const sure = await ask({
      title: `${KIND[what]} bằng AI?`,
      action: "Nhờ AI",
      danger: false,
      body: (
        <>
        {hit.length > 0 && (
          <ul>
            {hit.map((h) => (
              <li key={h.key}>
                {nameOf(h.key)}: {h.on.length ? h.on.map((c) => `TC-${c.id}`).join(", ") : "không có test case"}
              </li>
            ))}
          </ul>
        )}
        <p>
          {what === "regen" ? "Test case bạn đã sửa tay được giữ và chỉ đánh dấu cần xem lại. " : ""}Tốn ngân sách LLM. AI chỉ đưa đề xuất; bộ test case chưa đổi cho tới khi bạn chấp nhận từng mục.
          {open.length ? ` ${open.length} đề xuất chưa quyết định của lần trước sẽ bị bỏ.` : ""}
        </p>
        </>
      ),
    });
    if (!sure) return;
    const body = { kind: what, rules: what === "missing" && to ? [to] : [], cases: what !== "missing" && to ? [Number(to)] : [] };
    await act(async () => void run.mutate(await api.post<Run>(path, body), { revalidate: false }));
  }

  async function decide(accept: number[], refuse: number[]) {
    if (!r) return;
    const gone = open.filter((p) => p.op === "drop" && accept.includes(p.id));
    if (gone.length && !(await ask({ title: `Bỏ ${gone.length} test case khỏi bộ?`, action: "Chấp nhận", body: <p>{gone.map((p) => `TC-${p.case_id}`).join(", ")} sẽ không còn trong bộ. Hoàn tác được khi còn mở tài liệu.</p> }))) return;
    await act(async () => {
      if (!(await change((hash) => api.post<DocDetail>(`${path}/${r.id}/decide`, { accept, refuse, content_hash: hash })))) return;
      setPicked(new Set());
      await run.mutate();
    });
  }

  const nameOf = (key: string) => doc.rules.find((x) => x.key === key)?.code ?? key.split("/").at(-1) ?? key;
  const toggle = (id: number) => {
    const next = new Set(picked);
    if (!next.delete(id)) next.add(id);
    setPicked(next);
  };
  const usable = open.filter((p) => !p.changed);
  const chosen = open.filter((p) => picked.has(p.id));
  return (
    <section className="stack studio-assist" aria-label="AI hỗ trợ">
      {doc.can_generate_tests && (
      <div className="toolbar">
        <select aria-label="Việc nhờ AI" value={kind} disabled={running || busy} onChange={(e) => (setKind(e.target.value as Kind), setTarget(""))}>
          {(["missing", "review", "rewrite"] as const).map((k) => (
            <option key={k} value={k}>
              {KIND[k]}
            </option>
          ))}
        </select>
        {kind !== "review" && (
          <select aria-label="Phạm vi nhờ AI" value={target} disabled={running || busy} onChange={(e) => setTarget(e.target.value)}>
            <option value="">{kind === "missing" ? "Mọi quy tắc chưa có test case" : "Mọi test case"}</option>
            {kind === "missing"
              ? doc.rules
                  .filter((x) => doc.scope_rules.includes(x.key))
                  .map((x) => (
                    <option key={x.key} value={x.key}>
                      {[x.code, x.title].filter(Boolean).join(" · ").slice(0, 80)}
                    </option>
                  ))
              : cases.map((c) => (
                  <option key={c.id} value={c.id}>
                    TC-{c.id} {c.title.slice(0, 70)}
                  </option>
                ))}
          </select>
        )}
        <button type="button" className="sm" disabled={running || busy} onClick={() => void start(kind, target)}>
          Nhờ AI
        </button>
        {doc.stale && (
          <button type="button" className="sm" disabled={running || busy} title="Chỉ các test case dựa trên quy tắc vừa đổi; test case đã sửa tay được giữ" onClick={() => void start("regen")}>
            Viết lại test case bị ảnh hưởng
          </button>
        )}
      </div>
      )}
      <Message text={message} onClose={() => setMessage(null)} />
      {run.error && !r ? <Loading error={run.error} rows={1} /> : null}
      {r && running && (
        <p className="small muted" role="status">
          {KIND[r.kind]}: {r.status === "queued" ? "đang chờ đến lượt" : "AI đang đọc bộ test case"}… Bạn vẫn sửa tiếp được.
        </p>
      )}
      {r && !running && r.status !== "ready" && <Alert tone="error">{r.error ?? "AI không làm xong yêu cầu trước; nhờ lại."}</Alert>}
      {ready !== null && r!.note && <Alert tone="warning">{r!.note}</Alert>}
      {ready !== null && !open.length && <p className="small muted">{KIND[r!.kind]}: AI không có đề xuất nào.</p>}
      {open.length > 0 && (
        <>
          <div className="toolbar" role="group" aria-label="Quyết định đề xuất">
            <strong>
              {KIND[r!.kind]}: {open.length} đề xuất
            </strong>
            <button type="button" className="ghost sm" disabled={busy} onClick={() => setPicked(chosen.length === usable.length ? new Set() : new Set(usable.map((p) => p.id)))}>
              {usable.length > 0 && chosen.length === usable.length ? "Bỏ chọn" : "Chọn tất cả"}
            </button>
            <button type="button" className="sm" disabled={busy || !chosen.length || chosen.some((p) => p.changed)} onClick={() => void decide(chosen.map((p) => p.id), [])}>
              Chấp nhận {chosen.length || ""}
            </button>
            <button type="button" className="sm" disabled={busy || !chosen.length} onClick={() => void decide([], chosen.map((p) => p.id))}>
              Bỏ qua {chosen.length || ""}
            </button>
          </div>
          {r!.kind === "regen" && <p className="small muted">Quyết định hết các mục thì bộ được coi là đúng với kho hiện hành và hết nhãn Cần sinh lại, kể cả khi bạn bỏ qua.</p>}
          <ul className="studio-rows">
            {open.map((p) => (
              <li key={p.id} className={`studio-row studio-case${picked.has(p.id) ? " picked" : ""}`}>
                <input type="checkbox" aria-label={`${OP[p.op].text}: ${p.case_id === null ? "" : `TC-${p.case_id} `}${p.case?.title ?? cases.find((c) => c.id === p.case_id)?.title ?? ""}`} checked={picked.has(p.id)} onChange={() => toggle(p.id)} />
                <div className="studio-row-main">
                  <ProposalText p={p} old={cases.find((c) => c.id === p.case_id)} name={nameOf} />
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function ProposalText({ p, old, name }: { p: Proposal; old?: StudioCase; name: (key: string) => string }) {
  const say = (where: string, value: string) => (where === "Loại" ? CATEGORY : where === "Ưu tiên" ? PRIORITY : {})[value] ?? value;
  const lines = p.case ? differences(old ?? null, p.case, name) : p.op === "drop" && old ? differences(null, old, name).map((l) => ({ where: l.where, was: l.now, now: "" })) : [];
  return (
    <div className="stack">
      <div className="studio-case-marks">
        <Pill tone={OP[p.op].tone}>{OP[p.op].text}</Pill>
        <strong>{p.op === "add" ? p.case?.title : `TC-${p.case_id} ${old?.title ?? "(không còn trong bộ)"}`}</strong>
      </div>
      {p.reason && <p className="small muted">{p.reason}</p>}
      {p.changed && <p className="small">Test case đã được sửa sau khi AI đọc nên không áp dụng được. Bỏ qua, hoặc nhờ AI lại.</p>}
      {lines.length > 0 && (
        <dl className="studio-diff">
          {lines.map((l) => (
            <div key={l.where}>
              <dt className="small muted">{l.where}</dt>
              <dd>
                {l.was && <del aria-label={`Trước: ${say(l.where, l.was)}`}>{say(l.where, l.was)}</del>}
                {l.now && <ins aria-label={`Sau: ${say(l.where, l.now)}`}>{say(l.where, l.now)}</ins>}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

interface Question {
  id: number | null;
  case_id: number | null;
  text: string;
  assignee: string | null;
  assignee_id: number | null;
  task_key: string | null;
  task_url: string | null;
  answer: string | null;
  answered_by: string | null;
  open: boolean;
  can_answer: boolean;
}
interface Questions {
  questions: Question[];
  people: { id: number; name: string }[];
  can_ask: boolean;
}

export function OpenQuestions({ doc, settled, change, reload }: Shared) {
  const path = `/docstudio/docs/${doc.id}/questions`;
  const found = useApi<Questions>(path);
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The document changed: so may what it leaves open.
  const hash = useRef(doc.content_hash);
  const { mutate } = found;
  useEffect(() => {
    if (hash.current === doc.content_hash) return;
    hash.current = doc.content_hash;
    void mutate();
  }, [doc.content_hash, mutate]);
  const q = found.data;
  const [shown] = useState({ first: true });
  if (found.error && !q) return <Loading error={found.error} rows={1} />;
  if (!q?.questions.length) return null;
  const open = q.questions.filter((x) => x.open);
  const closed = q.questions.filter((x) => !x.open);

  async function act(call: () => Promise<Questions | null>) {
    if (busy) return;
    setBusy(true);
    setMessage(null);
    try {
      const out = await call();
      if (out) void found.mutate(out, { revalidate: false });
    } catch (e) {
      setMessage(saidOf(e));
      if (e instanceof ApiError && e.status === 409) {
        void found.mutate();
        reload();
      }
    } finally {
      setBusy(false);
    }
  }
  const reply = (x: Question, answer: string) =>
    act(async () => {
      await change(() => api.post<DocDetail>(`${path}/answer`, { case_id: x.case_id, text: x.text, answer }));
      return null; // asked for again with the new content
    });
  // Open to begin with for whoever has something to answer; then as the reader leaves it.
  const start = shown.first && open.some((x) => x.can_answer && x.assignee_id !== null);

  return (
    <details
      className="studio-questions"
      ref={(el) => {
        if (el && shown.first) {
          el.open = start;
          shown.first = false;
        }
      }}
    >
      <summary>
        Câu hỏi mở: {open.length}
        {closed.length ? ` · đã trả lời ${closed.length}` : ""}
      </summary>
      <Message text={message} onClose={() => setMessage(null)} />
      <ul className="studio-rows">
        {open.map((x) => (
          <li key={`${x.case_id}.${x.text}`} className="studio-question">
            <div>
              {x.case_id !== null && <span className="mono small">TC-{x.case_id} </span>}
              {x.text || "Chưa ghi rõ câu hỏi"}
            </div>
            <div className="toolbar">
              {q.can_ask ? (
                <Assign
                  key={x.assignee_id}
                  q={x}
                  people={q.people}
                  busy={busy}
                  onAssign={(to) =>
                    void act(async () => ((await settled()) ? api.post<Questions>(path, { case_id: x.case_id, text: x.text, assignee_id: to }) : null))
                  }
                />
              ) : (
                <span className="small muted">{x.assignee ? `Đã giao ${x.assignee}` : "Chưa giao"}</span>
              )}
              {x.task_key ? (
                <a className="small mono" href={x.task_url ?? undefined} target="_blank" rel="noreferrer">
                  {x.task_key}
                </a>
              ) : (
                q.can_ask &&
                x.id !== null && (
                  <button type="button" className="ghost sm" disabled={busy} onClick={() => void act(() => api.post<Questions>(`${path}/${x.id}/task`))}>
                    Tạo task
                  </button>
                )
              )}
            </div>
            {x.can_answer && <Reply busy={busy} onReply={(answer) => void reply(x, answer)} />}
          </li>
        ))}
        {closed.map((x) => (
          <li key={x.id} className="studio-question small muted">
            {x.case_id !== null && <span className="mono">TC-{x.case_id} </span>}
            {x.text || "Chưa ghi rõ câu hỏi"} → {x.answer ?? "đã xử lý khi soạn"}
            {x.answered_by ? ` (${x.answered_by})` : ""}
          </li>
        ))}
      </ul>
    </details>
  );
}

function Reply({ busy, onReply }: { busy: boolean; onReply: (answer: string) => void }) {
  const [text, setText] = useState("");
  return (
    <form
      className="studio-answer"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) onReply(text.trim());
      }}
    >
      <input aria-label="Câu trả lời" placeholder="Câu trả lời, điền thẳng vào tài liệu" value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} />
      <button type="submit" className="sm" disabled={busy || !text.trim()}>
        Trả lời
      </button>
    </form>
  );
}

/** Sent by its button: a list walked with the arrows asks nobody. */
function Assign({ q, people, busy, onAssign }: { q: Question; people: Questions["people"]; busy: boolean; onAssign: (to: number) => void }) {
  const [to, setTo] = useState(q.assignee_id);
  return (
    <>
      <select aria-label="Giao câu hỏi cho" value={to ?? ""} disabled={busy} onChange={(e) => setTo(Number(e.target.value) || null)}>
        <option value="">Chọn người trả lời</option>
        {q.assignee_id !== null && !people.some((p) => p.id === q.assignee_id) && <option value={q.assignee_id}>{q.assignee}</option>}
        {people.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </select>
      {to !== null && to !== q.assignee_id && (
        <button type="button" className="sm" disabled={busy} onClick={() => onAssign(to)}>
          Giao
        </button>
      )}
    </>
  );
}
