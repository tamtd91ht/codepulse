"use client";

/** "Sinh tài liệu" of DocStudio as the mockup lays it out (docs/specs/35 §12.2): step 1 the
 * formats, one or several; step 2 the modules / functions / rules they are made from; then one
 * document a format, or one a chosen item. A model writes only when ticked (§12.1). */

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { EmptyKnowledge } from "@/components/StudioEmpty";
import { Icon, type IconName } from "@/components/icons";
import { Alert, Card, Loading, Message, Pill } from "@/components/ui";
import { ApiError, api, useApi } from "@/lib/api";
import {
  DOC_KIND,
  DOC_WRITTEN,
  KIND_LABEL,
  type DocBrief,
  type DocDetail,
  type DocKind,
  type Kb,
  type KbItem,
  type StudioProject,
  type Target,
  type Template,
  generateRight,
  studioHolds,
  treeOrder,
} from "@/lib/docstudio";
import { CASES_MAX, CASE_TYPES, type CaseOptions, type CaseType, TECHNIQUES, type Technique, estimate, readCaseTemplate } from "@/lib/docstudioMake";

const errorText = (e: unknown) => `Lỗi: ${e instanceof ApiError ? e.message : String(e)}`;

type Format = Exclude<DocKind, "automation">;
const FORMATS: { kind: DocKind; label: string; icon: IconName; hint: string }[] = [
  { kind: "brd", label: "BRD", icon: "file", hint: "Tài liệu yêu cầu nghiệp vụ theo Mẫu BRD dự án · .docx" },
  { kind: "srs", label: "SRS", icon: "code", hint: "Đặc tả yêu cầu phần mềm theo Mẫu SRS · .docx" },
  { kind: "testcases", label: "Test case manual", icon: "check", hint: "Mỗi test case bám một quy tắc Rx / AC · CSV, Excel" },
  { kind: "acceptance", label: "Biên bản nghiệm thu", icon: "file", hint: "Phạm vi, kết quả test run gần nhất và kết luận nghiệm thu · .docx; không dùng AI" },
  { kind: "automation", label: "Script automation", icon: "terminal", hint: "Từ một bộ test case đã duyệt, chạy command .claude trên repo automation" },
];
const SHORT: Record<Format, string> = { brd: "BRD", srs: "SRS", testcases: "TC", acceptance: "BB" };
/** Documents asked for at once: each is a request. With AI each is a run that takes minutes,
 * and the API lets a person have three of them going (jobs.ACTIVE_PER_USER). */
const MAX_AT_ONCE = 20;
const AI_AT_ONCE = 3;
const SCOPE_MAX = 200; // DocIn.scope

/** What was chosen, by dự án: another tab and back, it is all still there (docs/specs/38 §10). */
interface Kept {
  formats: ReadonlySet<DocKind>;
  picked: ReadonlySet<string>;
  open: ReadonlySet<string> | null;
  split: "merge" | "split";
  useAi: boolean;
  caseForm: "text" | "steps";
  instruction: string;
  context: number | null;
  parent: number | null;
  target: number | null;
  techniques: Technique[];
  /** null: every kind the template allows. */
  types: CaseType[] | null;
  perRule: number;
  language: CaseOptions["language"];
  /** How the last run ended, when nobody was on this tab to see it. */
  rest?: Record<string, unknown>[] | null;
  message?: string | null;
}
const kept = new Map<number, Kept>();
/** The dự án whose documents are being asked for now, also after its tab was left. */
const running = new Set<number>();
const flip = <T,>(list: readonly T[], value: T): T[] => (list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);

interface Node {
  item: KbItem;
  children: Node[];
}

/** The knowledge as a tree; an item whose parent is not in it hangs from its nearest ancestor. */
function build(items: KbItem[]): Node[] {
  const byKey = new Map<string, Node>();
  const roots: Node[] = [];
  for (const item of treeOrder(items)) {
    const node: Node = { item, children: [] };
    byKey.set(item.key, node);
    let up = item.key;
    let parent: Node | undefined;
    while (!parent && up.includes("/")) {
      up = up.slice(0, up.lastIndexOf("/"));
      parent = byKey.get(up);
    }
    (parent ? parent.children : roots).push(node);
  }
  return roots;
}

type Tick = "on" | "part" | "";

/** Per item, counted once for a knowledge: the leaves under it and the rules it holds. */
interface Facts {
  leaves: Map<string, string[]>;
  rules: Map<string, number>;
}
function factsOf(roots: Node[]): Facts {
  const out: Facts = { leaves: new Map(), rules: new Map() };
  const walk = (n: Node): [string[], number] => {
    let mine: string[] = n.children.length ? [] : [n.item.key];
    let rules = n.item.kind === "rule" ? 1 : 0;
    for (const c of n.children) {
      const [l, r] = walk(c);
      mine = mine.concat(l);
      rules += r;
    }
    out.leaves.set(n.item.key, mine);
    out.rules.set(n.item.key, rules);
    return [mine, rules];
  };
  roots.forEach(walk);
  return out;
}

/** Every item's tick, in one pass from the leaves up. */
function ticksOf(roots: Node[], facts: Facts, picked: ReadonlySet<string>): Map<string, Tick> {
  const out = new Map<string, Tick>();
  const walk = (n: Node): number => {
    const got = n.children.length ? n.children.reduce((sum, c) => sum + walk(c), 0) : picked.has(n.item.key) ? 1 : 0;
    const all = facts.leaves.get(n.item.key)?.length ?? 0;
    out.set(n.item.key, got === 0 ? "" : got === all ? "on" : "part");
    return got;
  };
  roots.forEach(walk);
  return out;
}

/** The fewest items that say the same as the ticked leaves: a whole module is one item. */
function scopeOf(roots: Node[], ticks: ReadonlyMap<string, Tick>): Node[] {
  const out: Node[] = [];
  const walk = (n: Node) => {
    const t = ticks.get(n.item.key);
    if (t === "on") out.push(n);
    else if (t === "part") n.children.forEach(walk);
  };
  roots.forEach(walk);
  return out;
}

function Check({ state, label, onChange, disabled }: { state: Tick; label: string; onChange: () => void; disabled?: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = state === "part";
  }, [state]);
  return <input ref={ref} type="checkbox" aria-label={label} checked={state === "on"} disabled={disabled} onChange={onChange} />;
}

export interface GeneratePreset {
  kind: DocKind;
  key: string;
  /** Changes with every "＋": the same choice twice is still applied. */
  at: number;
  /** The dự án it was pressed in: it means nothing in another. */
  project: number;
}

export function GenerateDocs({
  project,
  canConfig,
  docs,
  docsMax,
  preset,
  onPresetTaken,
  onMade,
}: {
  project: StudioProject;
  canConfig: boolean;
  docs: DocBrief[];
  /** How many of them were asked for at most. */
  docsMax: number;
  /** From the "＋" of the library: this format and this function, already chosen. */
  preset?: GeneratePreset | null;
  /** The preset was applied: it is not applied again when this form is shown another time. */
  onPresetTaken?: () => void;
  onMade: (ids: number[]) => void;
}) {
  const kb = useApi<Kb>(`/docstudio/${project.id}/kb`);
  const allowed = FORMATS.filter((f) => studioHolds(project, generateRight(f.kind)));
  const [was] = useState(() => kept.get(project.id));
  const [formats, setFormats] = useState<ReadonlySet<DocKind>>(was?.formats ?? new Set(allowed[0] ? [allowed[0].kind] : []));
  // Whether a script can be made at all is said on its card.
  const scripts = allowed.some((f) => f.kind === "automation");
  const targets = useApi<Target[]>(scripts ? `/docstudio/targets?business_project_id=${project.id}` : null);
  const approvedSets = useApi<DocBrief[]>(scripts ? `/docstudio/${project.id}/docs?kind=testcases&status=approved` : null);
  /** What a run stopped by an error left unsent: sent by "Tạo tiếp", never the finished ones again. */
  const [rest, setRest] = useState<Record<string, unknown>[] | null>(was?.rest ?? null);
  const [picked, setPicked] = useState<ReadonlySet<string>>(was?.picked ?? new Set());
  const [open, setOpen] = useState<ReadonlySet<string> | null>(was?.open ?? null);
  const [query, setQuery] = useState("");
  const [split, setSplit] = useState<"merge" | "split">(was?.split ?? "merge");
  const [useAi, setUseAi] = useState(was?.useAi ?? false);
  const [caseForm, setCaseForm] = useState<"text" | "steps">(was?.caseForm ?? "steps");
  const [instruction, setInstruction] = useState(was?.instruction ?? "");
  const [context, setContext] = useState<number | null>(was?.context ?? null);
  const [parent, setParent] = useState<number | null>(was?.parent ?? null);
  const [target, setTarget] = useState<number | null>(was?.target ?? null);
  const [techniques, setTechniques] = useState<Technique[]>(was?.techniques ?? []);
  const [types, setTypes] = useState<CaseType[] | null>(was?.types ?? null);
  const [perRule, setPerRule] = useState(was?.perRule ?? 1);
  const [language, setLanguage] = useState<CaseOptions["language"]>(was?.language ?? "vi");
  useEffect(() => {
    kept.set(project.id, { formats, picked, open, split, useAi, caseForm, instruction, context, parent, target, techniques, types, perRule, language });
  }, [project.id, formats, picked, open, split, useAi, caseForm, instruction, context, parent, target, techniques, types, perRule, language]);
  const [busy, setBusy] = useState(() => running.has(project.id));
  const [message, setMessage] = useState<string | null>(was?.message ?? null);
  const here = useRef(false);
  useEffect(() => {
    here.current = true;
    // Asked for before this tab was left, and still going: its end is taken over from `kept`.
    const timer = running.has(project.id)
      ? setInterval(() => {
          if (running.has(project.id)) return;
          clearInterval(timer);
          const end = kept.get(project.id);
          setBusy(false);
          if (!end) return;
          setPicked(end.picked);
          setInstruction(end.instruction);
          setRest(end.rest ?? null);
          setMessage(end.message ?? null);
        }, 500)
      : undefined;
    return () => {
      here.current = false;
      clearInterval(timer);
    };
  }, [project.id]);

  const items = kb.data?.items;
  const roots = useMemo(() => build(items ?? []), [items]);
  const byKey = useMemo(() => {
    const map = new Map<string, Node>();
    const walk = (n: Node) => {
      map.set(n.item.key, n);
      n.children.forEach(walk);
    };
    roots.forEach(walk);
    return map;
  }, [roots]);
  const shown = open ?? new Set(roots.map((r) => r.item.key));
  const facts = useMemo(() => factsOf(roots), [roots]);
  const ticks = useMemo(() => ticksOf(roots, facts, picked), [roots, facts, picked]);
  const chosen = useMemo(() => scopeOf(roots, ticks), [roots, ticks]);
  const everything = useMemo(() => roots.flatMap((r) => facts.leaves.get(r.item.key) ?? []), [roots, facts]);
  /** The documents there are for an item: its own scope, an ancestor's, or the whole knowledge. */
  const hasMap = useMemo(() => {
    const written = docs.filter((d) => d.kind !== "automation" && DOC_WRITTEN.includes(d.status));
    const out = new Map<string, Format[]>();
    if (!written.length) return out;
    for (const key of byKey.keys()) {
      const kinds = (Object.keys(SHORT) as Format[]).filter((k) =>
        written.some((d) => d.kind === k && (d.scope.length === 0 || d.scope.some((s) => key === s || key.startsWith(`${s}/`)))),
      );
      if (kinds.length) out.set(key, kinds);
    }
    return out;
  }, [docs, byKey]);

  const wantsCases = useAi && formats.has("testcases");
  const template = useApi<Template>(wantsCases ? `/docstudio/templates/testcases?business_project_id=${project.id}` : null);
  /** The kinds the dự án's template allows, and those asked for. */
  const allowedTypes = (template.data && readCaseTemplate(template.data.body)?.categories) ?? CASE_TYPES.map((t) => t.value);
  const askedTypes = allowedTypes.filter((t) => !types || types.includes(t));
  const covers = useMemo(() => {
    const keys = chosen.map((n) => n.item.key);
    return estimate(items ?? [], split === "merge" ? [keys] : keys.map((k) => [k]));
  }, [items, chosen, split]);

  const presetAt = preset?.at;
  useEffect(() => {
    if (!preset || preset.project !== project.id || !byKey.size) return;
    const node = byKey.get(preset.key);
    if (allowed.some((f) => f.kind === preset.kind)) {
      setFormats(new Set([preset.kind]));
      if (node) {
        setPicked(new Set(facts.leaves.get(preset.key) ?? []));
        const up = new Set<string>();
        preset.key.split("/").forEach((_, i, parts) => up.add(parts.slice(0, i + 1).join("/")));
        setOpen(up);
      }
    }
    onPresetTaken?.(); // once: coming back to this tab keeps what the person chose since
    // Only when a new "＋" was pressed, or the knowledge it points into arrived.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [presetAt, byKey.size > 0]);
  // Another choice is another plan: what was left of the last one is no longer offered.
  const planned = useRef({ picked, formats, split, useAi });
  useEffect(() => {
    const p = planned.current;
    if (p.picked !== picked || p.formats !== formats || p.split !== split || p.useAi !== useAi) setRest(null);
    planned.current = { picked, formats, split, useAi };
  }, [picked, formats, split, useAi]);

  const auto = formats.has("automation");
  const kinds = FORMATS.filter((f) => f.kind !== "automation" && formats.has(f.kind)).map((f) => f.kind as Format);
  const count = auto ? 1 : split === "merge" ? kinds.length : kinds.length * chosen.length;

  function toggleFormat(kind: DocKind) {
    setFormats((now) => {
      // A script is made from a test case set, not from the tree: it is chosen alone.
      if (kind === "automation") return now.has(kind) ? new Set() : new Set([kind]);
      const next = new Set(now);
      next.delete("automation");
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  }

  function toggle(n: Node) {
    const mine = facts.leaves.get(n.item.key) ?? [];
    setPicked((now) => {
      const next = new Set(now);
      const all = mine.every((k) => next.has(k));
      mine.forEach((k) => (all ? next.delete(k) : next.add(k)));
      return next;
    });
  }

  const allTick: Tick = chosen.length === 0 ? "" : roots.every((r) => ticks.get(r.item.key) === "on") ? "on" : "part";

  const q = query.trim().toLowerCase();
  const own = (n: Node): boolean => `${n.item.title} ${n.item.code ?? ""}`.toLowerCase().includes(q);
  const matches = (n: Node): boolean => !q || own(n) || n.children.some(matches);

  /** `all`: under an item found by its own name, everything it holds is shown. */
  function rows(nodes: Node[], level: number, all = false): React.ReactNode[] {
    return (all ? nodes : nodes.filter(matches)).flatMap((n) => {
      const state = ticks.get(n.item.key) ?? "";
      const folded = n.children.length > 0;
      const isOpen = shown.has(n.item.key) || Boolean(q);
      const name = `${n.item.code ? `${n.item.code} · ` : ""}${n.item.title}`;
      const row = (
        <li key={n.item.key} className={`gen-row${state === "on" ? " picked" : ""}`}>
          <Check state={state} label={`Chọn ${name}`} disabled={busy} onChange={() => toggle(n)} />
          <span className="gen-name" style={{ paddingLeft: level * 20 }}>
            {folded ? (
              <button
                type="button"
                className="ghost sm gen-fold"
                aria-expanded={isOpen}
                aria-label={`${isOpen ? "Thu gọn" : "Mở"} ${n.item.title}`}
                onClick={() => {
                  const next = new Set(shown);
                  if (next.has(n.item.key)) next.delete(n.item.key);
                  else next.add(n.item.key);
                  setOpen(next);
                }}
              >
                {isOpen ? "▾" : "▸"}
              </button>
            ) : (
              <span className="gen-fold" aria-hidden />
            )}
            <Pill tone={n.item.kind === "module" ? "primary" : undefined}>{KIND_LABEL[n.item.kind]}</Pill>
            {/* The tick is the control; the name is a wider place to press, not a second stop. */}
            <button type="button" className="gen-title" tabIndex={-1} disabled={busy} onClick={() => toggle(n)}>
              {n.item.code && <strong>{n.item.code} · </strong>}
              {n.item.title}
            </button>
            {folded && <span className="small muted">{facts.rules.get(n.item.key) ?? 0} quy tắc</span>}
          </span>
          <span className="gen-has">
            {(hasMap.get(n.item.key) ?? []).map((k) => (
              <Pill key={k} tone="good" title={`Đã có ${DOC_KIND[k]} phủ mục này`}>
                {SHORT[k]}
              </Pill>
            ))}
          </span>
        </li>
      );
      return folded && isOpen ? [row, ...rows(n.children, level + 1, all || (Boolean(q) && own(n)))] : [row];
    });
  }

  const contexts = docs.filter((d) => ["brd", "srs"].includes(d.kind) && DOC_WRITTEN.includes(d.status));
  const sets = approvedSets.data ?? [];
  /** Why no script can be made now, and where that is changed. */
  const config = canConfig ? <Link href={`/docstudio?project=${project.id}&tab=config`}>Thêm ở tab Cấu hình</Link> : "Nhờ người cấu hình DocStudio thêm.";
  const noScript = !scripts ? null : targets.data && !targets.data.some((t) => t.usable) ? (
    <>
      {targets.data.length ? "chưa có repo automation nào dùng được" : "chưa có repo automation"}. {config}
    </>
  ) : approvedSets.data && !sets.length ? (
    <>chưa có bộ test case nào được duyệt. Sinh Test case rồi gửi duyệt trước.</>
  ) : null;
  const wantsContext = useAi && (kinds.includes("srs") || kinds.includes("testcases")) && contexts.length > 0;
  const contextDoc = wantsContext ? contexts.find((d) => d.id === context) : undefined;

  async function make(todo?: Record<string, unknown>[]) {
    running.add(project.id);
    setBusy(true);
    setMessage(null);
    const made: number[] = [];
    let failed: string | null = null;
    const plan: Record<string, unknown>[] = todo ?? [];
    if (todo) {
      // the rest of a plan an error stopped
    } else if (auto) {
      plan.push({ kind: "automation", scope: [], parent_id: parent, target_id: target, instruction: instruction.trim() || null, ai: true });
    } else {
      const scopes = split === "merge" ? [chosen.map((n) => n.item.key)] : chosen.map((n) => [n.item.key]);
      for (const scope of scopes) {
        for (const kind of kinds) {
          // An SRS is written from a BRD; test cases may read either.
          const fits = contextDoc && (kind === "testcases" || (kind === "srs" && contextDoc.kind === "brd"));
          // The acceptance report is always written from what the system holds (§12.8).
          const ai = useAi && kind !== "acceptance";
          plan.push({ kind, scope, parent_id: fits ? contextDoc.id : null, instruction: ai ? instruction.trim() || null : null, ai, ...(kind === "testcases" ? { case_form: caseForm, ...(ai ? { case_options: { techniques, types: types ? askedTypes : [], per_rule: perRule, language } } : {}) } : {}) });
        }
      }
    }
    for (const body of plan) {
      try {
        const out = await api.post<DocDetail>(`/docstudio/${project.id}/docs`, body);
        made.push(out.id);
      } catch (e) {
        failed = errorText(e);
        break; // a limit reached stops the rest too
      }
    }
    const said = failed ? `${made.length ? `Đã tạo ${made.length} / ${plan.length} tài liệu. ` : ""}${failed}` : null;
    if (!here.current) {
      // Nobody is on this form: it opens as the run left it, and the page stays where it is.
      const was = kept.get(project.id);
      if (was) {
        kept.set(project.id, failed ? { ...was, rest: plan.slice(made.length), message: said } : { ...was, picked: new Set(), instruction: "", rest: null, message: `Đã tạo ${made.length} tài liệu, xem ở bảng bên dưới.` });
      }
      running.delete(project.id);
      return;
    }
    running.delete(project.id);
    setBusy(false);
    if (failed) {
      setMessage(said);
      setRest(plan.slice(made.length));
    } else {
      setPicked(new Set()); // which also ends what was left
      setRest(null);
      setInstruction("");
    }
    if (made.length) onMade(made);
  }

  const empty = Boolean(kb.data && !kb.data.items.length);
  const cap = useAi ? AI_AT_ONCE : MAX_AT_ONCE;
  const tooWide = split === "merge" && chosen.length > SCOPE_MAX;
  const ready = auto ? sets.some((d) => d.id === parent) && Boolean(targets.data?.some((t) => t.id === target && t.usable)) : chosen.length > 0 && kinds.length > 0 && count <= cap && !tooWide;
  const verb = auto || useAi ? "Sinh" : "Tạo khung";
  return (
    <Card
      title="Sinh tài liệu"
      subtitle={`Từ kho nghiệp vụ đã duyệt${kb.data?.version ? ` (v${kb.data.version})` : ""}. Bản sinh ra là nháp: xem, sửa trực tiếp rồi chờ người duyệt.`}
      collapsible={false}
    >
      <div className="stack">
        <Message text={message} onClose={() => setMessage(null)} />
        {rest && rest.length > 0 && (
          <div>
            <button type="button" className="sm" disabled={busy} onClick={() => make(rest)}>
              Tạo tiếp {rest.length} tài liệu còn lại
            </button>
          </div>
        )}
        {kb.error && <Alert tone="error">Không tải được kho nghiệp vụ: {kb.error.message}</Alert>}
        {docs.length >= docsMax && <p className="small muted">Nhãn “Đã có tài liệu” và các danh sách chọn chỉ xét {docsMax} tài liệu mới nhất của dự án.</p>}
        <h3 className="gen-step">
          <span className="gen-step-n">1</span>Chọn định dạng tài liệu <span className="muted">— chọn một hoặc nhiều{scripts ? "; Script automation chọn riêng" : ""}</span>
        </h3>
        <div className="gen-formats">
          {allowed.map((f) => (
            <button key={f.kind} type="button" className={`gen-format${formats.has(f.kind) ? " active" : ""}`} aria-pressed={formats.has(f.kind)} disabled={busy || (f.kind === "automation" && noScript !== null && !auto)} onClick={() => toggleFormat(f.kind)}>
              <span className="gen-format-name">
                <Icon name={f.icon} size={16} /> {f.label}
              </span>
              <span className="small muted">{f.hint}</span>
            </button>
          ))}
        </div>
        {noScript && <p className="small muted">Script automation chưa chọn được: {noScript}</p>}

        {auto ? (
          <>
            <h3 className="gen-step">
              <span className="gen-step-n">2</span>Chọn bộ test case và repo automation
            </h3>
            {targets.error && <Alert tone="error">Không tải được repo automation: {targets.error.message}</Alert>}
            {approvedSets.error && <Alert tone="error">Không tải được bộ test case đã duyệt: {approvedSets.error.message}</Alert>}
            <div className="grid two">
              <label className="adm-field">
                <span className="small muted">Bộ test case đã duyệt</span>
                <select value={parent ?? ""} onChange={(e) => setParent(e.target.value ? Number(e.target.value) : null)}>
                  <option value="">Chọn…</option>
                  {sets.map((d) => (
                    <option key={d.id} value={d.id}>
                      #{d.id} {d.title}
                    </option>
                  ))}
                </select>
                {approvedSets.data && sets.length === 0 && <span className="small muted">Chưa có bộ test case nào được duyệt.</span>}
              </label>
              <label className="adm-field">
                <span className="small muted">Repo automation</span>
                <select value={target ?? ""} onChange={(e) => setTarget(e.target.value ? Number(e.target.value) : null)}>
                  <option value="">Chọn…</option>
                  {(targets.data ?? []).map((t) => (
                    <option key={t.id} value={t.id} disabled={!t.usable}>
                      {t.name} · {t.framework_label} · {t.repo}
                      {t.blocked ? ` (${t.blocked})` : ""}
                    </option>
                  ))}
                </select>
                {targets.data && targets.data.length === 0 && <span className="small muted">Chưa có repo automation; admin cấu hình ở mục Cấu hình.</span>}
              </label>
            </div>
            <label className="adm-field">
              <span className="small muted">Yêu cầu thêm (tuỳ chọn)</span>
              <input value={instruction} maxLength={1000} onChange={(e) => setInstruction(e.target.value)} />
            </label>
            <p className="small muted">Script luôn do một lần chạy command .claude (AI) viết; tốn ngân sách LLM.</p>
            <div>
              <button type="button" className="primary" disabled={busy || !ready} onClick={() => make()}>
                <Icon name="sparkle" size={14} /> {busy ? "Đang gửi…" : "Sinh script automation"}
              </button>
            </div>
          </>
        ) : (
          <>
            <h3 className="gen-step">
              <span className="gen-step-n">2</span>Chọn chức năng cần sinh <span className="muted">— chọn một hoặc nhiều module / chức năng / quy tắc</span>
            </h3>
            {kb.error ? null : !kb.data ? (
              <Loading rows={6} />
            ) : kinds.length === 0 ? (
              <p className="gen-hint muted">Chọn ít nhất một định dạng tài liệu ở bước 1 để hiển thị cây chức năng.</p>
            ) : empty ? (
              <EmptyKnowledge project={project}>Đưa tài liệu vào kho và duyệt trước khi sinh.</EmptyKnowledge>
            ) : (
              <div className="gen-area">
                <div className="gen-box">
                  <div className="gen-tools">
                    <input type="search" value={query} placeholder="Tìm chức năng, quy tắc…" aria-label="Tìm chức năng, quy tắc" onChange={(e) => setQuery(e.target.value)} />
                    <span className="small muted">Chỉ hiện mục đã được duyệt vào kho</span>
                  </div>
                  <div className="gen-head">
                    <Check state={allTick} label="Chọn tất cả" disabled={busy} onChange={() => setPicked(allTick === "on" ? new Set() : new Set(everything))} />
                    <span>Chọn tất cả{q ? " (cả mục đang bị ẩn bởi ô tìm)" : ""}</span>
                    <span className="gen-has">Đã có tài liệu</span>
                  </div>
                  <ul className="gen-tree">{rows(roots, 0)}</ul>
                  {q && !roots.some(matches) && <p className="small muted">Không tìm thấy.</p>}
                </div>
                <div className="gen-box">
                  <h4>
                    Phạm vi đã chọn <span className="muted">({chosen.length})</span>
                  </h4>
                  {chosen.length === 0 ? (
                    <p className="small muted">Chưa chọn chức năng nào.</p>
                  ) : (
                    <ul className="gen-chosen">
                      {chosen.map((n) => (
                        <li key={n.item.key}>
                          <Pill>{KIND_LABEL[n.item.kind]}</Pill>
                          <span className="gen-chosen-name">
                            {n.item.code ? `${n.item.code} · ` : ""}
                            {n.item.title}
                          </span>
                          <button type="button" className="ghost sm" aria-label={`Bỏ ${n.item.title}`} disabled={busy} onClick={() => toggle(n)}>
                            <Icon name="close" size={12} />
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  <h4 id="gen-split-label">Cách tạo tài liệu</h4>
                  <div role="radiogroup" aria-labelledby="gen-split-label" className="stack">
                  <label className="gen-radio">
                    <input type="radio" name="gen-split" checked={split === "merge"} disabled={busy} onChange={() => setSplit("merge")} />
                    <span>
                      Gộp<span className="small muted">Mỗi định dạng 1 tài liệu chứa toàn bộ phạm vi</span>
                    </span>
                  </label>
                  <label className="gen-radio">
                    <input type="radio" name="gen-split" checked={split === "split"} disabled={busy} onChange={() => setSplit("split")} />
                    <span>
                      Tách theo chức năng<span className="small muted">Mỗi mục đã chọn × mỗi định dạng = 1 tài liệu</span>
                    </span>
                  </label>
                  </div>
                  {kinds.includes("testcases") && (
                    <>
                      <h4 id="gen-form-label">Dạng test case</h4>
                      <div role="radiogroup" aria-labelledby="gen-form-label" className="stack">
                        <label className="gen-radio">
                          <input type="radio" name="gen-form" checked={caseForm === "steps"} disabled={busy} onChange={() => setCaseForm("steps")} />
                          <span>
                            Steps<span className="small muted">Mỗi bước một dòng, có kết quả mong đợi riêng</span>
                          </span>
                        </label>
                        <label className="gen-radio">
                          <input type="radio" name="gen-form" checked={caseForm === "text"} disabled={busy} onChange={() => setCaseForm("text")} />
                          <span>
                            Text<span className="small muted">Mỗi test case một dòng: các bước gộp một ô, kết quả một ô</span>
                          </span>
                        </label>
                      </div>
                    </>
                  )}
                  <h4>Nội dung</h4>
                  <label className="gen-radio">
                    <input type="checkbox" checked={useAi} disabled={busy} onChange={(e) => setUseAi(e.target.checked)} />
                    <span>
                      Dùng AI viết nội dung
                      <span className="small muted">
                        {useAi
                          ? "Tốn ngân sách LLM; mỗi tài liệu vài phút mới xong"
                          : "Không tick: khung mẫu với bảng quy tắc điền sẵn từ kho; mỗi quy tắc một test case rỗng đã gắn Rx"}
                      </span>
                    </span>
                  </label>
                  {wantsCases && (
                    <fieldset className="gen-cases" disabled={busy}>
                      <legend className="small">Tuỳ chọn test case</legend>
                      {template.error && <p className="small gen-warn">Không tải được mẫu test case: {template.error.message}. Loại ngoài mẫu sẽ được bỏ qua.</p>}
                      <div className="adm-field">
                        <span className="small muted">Kỹ thuật thiết kế (không chọn: AI tự quyết)</span>
                        <div className="filter-chips">
                          {TECHNIQUES.map((t) => (
                            <button key={t.value} type="button" className={`fchip${techniques.includes(t.value) ? " active" : ""}`} aria-pressed={techniques.includes(t.value)} onClick={() => setTechniques(flip(techniques, t.value))}>
                              {t.label}
                            </button>
                          ))}
                        </div>
                      </div>
                      <div className="adm-field">
                        <span className="small muted">Loại test case cần có</span>
                        <div className="filter-chips">
                          {CASE_TYPES.filter((t) => allowedTypes.includes(t.value)).map((t) => {
                            const on = askedTypes.includes(t.value);
                            return (
                              <button key={t.value} type="button" className={`fchip${on ? " active" : ""}`} aria-pressed={on} disabled={on && askedTypes.length === 1} onClick={() => setTypes(flip(askedTypes, t.value))}>
                                {t.label}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                      <div className="gen-pair">
                        <label className="adm-field">
                          <span className="small muted">Tối thiểu mỗi quy tắc</span>
                          <select value={perRule} onChange={(e) => setPerRule(Number(e.target.value))}>
                            {[1, 2, 3, 4, 5].map((n) => (
                              <option key={n} value={n}>
                                {n} test case
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="adm-field">
                          <span className="small muted">Ngôn ngữ</span>
                          <select value={language} onChange={(e) => setLanguage(e.target.value as CaseOptions["language"])}>
                            <option value="vi">Tiếng Việt</option>
                            <option value="en">Tiếng Anh</option>
                          </select>
                        </label>
                      </div>
                    </fieldset>
                  )}
                  {wantsContext && (
                    <label className="adm-field">
                      <span className="small muted">Kèm BRD / SRS làm ngữ cảnh (tuỳ chọn)</span>
                      <select value={context ?? ""} onChange={(e) => setContext(e.target.value ? Number(e.target.value) : null)}>
                        <option value="">Không</option>
                        {contexts.map((d) => (
                          <option key={d.id} value={d.id}>
                            #{d.id} {d.title}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                  {useAi && (
                    <label className="adm-field">
                      <span className="small muted">Yêu cầu thêm (tuỳ chọn)</span>
                      <input value={instruction} maxLength={1000} placeholder="Vd. ưu tiên test case Negative, viết ngắn gọn" onChange={(e) => setInstruction(e.target.value)} />
                    </label>
                  )}
                  {chosen.length > 0 && (
                    <div className="small gen-covers">
                      Phủ <strong>{covers.rules}</strong> quy tắc, <strong>{covers.criteria}</strong> tiêu chí (AC).
                      {kinds.includes("testcases") && covers.widest * (useAi ? perRule : 1) > CASES_MAX && (
                        <p className="gen-warn">
                          Một bộ chứa tối đa {CASES_MAX} test case nhưng cần ít nhất {covers.widest * (useAi ? perRule : 1)}: chọn phạm vi hẹp hơn hoặc Tách theo chức năng.
                        </p>
                      )}
                      {covers.thin.length > 0 && (
                        <details>
                          <summary>{covers.thin.length} quy tắc chưa đủ nội dung để sinh</summary>
                          <ul>
                            {covers.thin.slice(0, 20).map((i) => (
                              <li key={i.key}>
                                <Link href={`/docstudio?project=${project.id}&item=${encodeURIComponent(i.key)}`}>
                                  {i.code ? `${i.code} · ` : ""}
                                  {i.title}
                                </Link>
                              </li>
                            ))}
                            {covers.thin.length > 20 && <li>và {covers.thin.length - 20} quy tắc khác</li>}
                          </ul>
                        </details>
                      )}
                    </div>
                  )}
                  <p className="gen-plan small">
                    {chosen.length === 0 ? (
                      "Chọn chức năng ở cây bên trái."
                    ) : tooWide ? (
                      `Một tài liệu gộp nhận tối đa ${SCOPE_MAX} mục (đang chọn ${chosen.length}): chọn cả chức năng / module thay cho từng quy tắc, hoặc Tách.`
                    ) : count > cap ? (
                      useAi ? (
                        `${count} tài liệu là quá nhiều cho một lần dùng AI (tối đa ${AI_AT_ONCE} tài liệu đang viết cùng lúc): chọn ít hơn, Gộp, hoặc bỏ tick AI.`
                      ) : (
                        `${count} tài liệu là quá nhiều cho một lần (tối đa ${MAX_AT_ONCE}): chọn ít mục hơn hoặc Gộp.`
                      )
                    ) : (
                      <>
                        Sẽ tạo <strong>{count}</strong> tài liệu: {kinds.map((k) => DOC_KIND[k] + (split === "split" ? ` ×${chosen.length}` : "")).join(", ")}
                      </>
                    )}
                  </p>
                  <button type="button" className="primary gen-go" disabled={busy || !ready} onClick={() => make()}>
                    {useAi && <Icon name="sparkle" size={14} />} {busy ? "Đang gửi…" : `${verb}${count ? ` ${count}` : ""} tài liệu`}
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
