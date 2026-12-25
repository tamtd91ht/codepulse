import Link from "next/link";

import { Alert, Card, Pill } from "@/components/ui";
import { date } from "@/lib/format";
import type { AppliedRule, BasisKnowledge, BasisRule, DeepReport, Finding, ReviewBasis, ReviewRound } from "@/lib/types";

const RULE_KIND: Record<string, string> = {
  business_project: "Dự án",
  rule_file: "Tệp quy tắc dự án",
  project: "Repo",
  file: "File trong repo",
};
const RULE_STATUS: Record<string, { label: string; tone?: "good" | "warn" | "bad" }> = {
  used: { label: "Đã đối chiếu", tone: "good" },
  missing: { label: "Không tìm thấy file", tone: "warn" },
  changed_in_diff: { label: "Bỏ qua: bị sửa trong chính diff", tone: "warn" },
  partial: { label: "Chỉ đưa vào một phần (quá dài)", tone: "warn" },
  cut: { label: "Vượt giới hạn, không đưa vào", tone: "bad" },
};
const INSTRUCTION_KIND: { kind: string; label: string }[] = [
  { kind: "skill", label: "Kỹ năng" },
  { kind: "agent", label: "Reviewer agent" },
  { kind: "rules", label: "Quy tắc" },
  { kind: "command", label: "Lệnh review" },
  { kind: "instructions", label: "Hướng dẫn AI" },
  { kind: "doc", label: "Tài liệu" },
];
const NOT_LOADED_REASON: Record<string, string> = {
  catalog: "trong mục lục, agent mở khi cần",
  // Reviews before the per-commit selection.
  name: "tên không thuộc nhóm review",
  budget: "hết giới hạn ký tự",
  duplicate: "trùng nội dung, chỉ đưa vào một bản",
};

/** "v2 · 2 quy tắc · 5 tài liệu" for the history table. */
export function basisSummary(basis: ReviewBasis | null): string {
  if (!basis) return "—";
  const rules = (basis.rules ?? []).filter((r) => r.status === "used").length;
  const docs = (basis.instructions ?? []).filter((d) => d.status !== "cut");
  const shared = docs.filter((d) => d.source === "shared").length;
  return [
    basis.rubric ? `rubric ${basis.rubric.version}` : null,
    basis.knowledge ? `tiền đề v${basis.knowledge.version}` : null,
    basis.loc_limit ? "bỏ qua giới hạn LOC" : null,
    `${rules} quy tắc`,
    docs.length - shared ? `${docs.length - shared} tài liệu repo` : null,
    shared ? `${shared} file .claude dùng chung` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** The nearest earlier review that actually ran (done or superseded) and recorded a basis. */
export function previousRun(history: ReviewRound[], index: number): ReviewRound | null {
  for (let i = index - 1; i >= 0; i--) {
    const h = history[i];
    if ((h.status === "done" || h.status === "superseded") && h.basis) return h;
  }
  return null;
}

/** Rules whose text changed since an earlier review (same name, different hash). */
export function changedRules(basis: ReviewBasis | null, previous: ReviewBasis | null): string[] {
  if (!basis?.rules || !previous?.rules) return [];
  const before = new Map(previous.rules.map((r) => [r.name, r.hash]));
  return basis.rules
    .filter((r) => r.hash && before.has(r.name) && before.get(r.name) !== r.hash)
    .map((r) => r.name);
}

/**
 * What this review was checked against (docs/specs/17 §Căn cứ review): the rubric, the team
 * rules with how many findings cite each, and the repository instructions, reviewer agents and
 * skills the deep pass read. Names and fingerprints only; the rule text stays in Admin / the repo.
 */
export function BasisCard({
  basis,
  findings,
  mode,
  deepError,
  deepSkipped,
  deep,
  history,
  reviewId,
  projectId,
}: {
  basis: ReviewBasis | null;
  findings: Finding[];
  mode: "fast" | "deep" | "agent";
  /** Why the deep pass was tried and did not run (the review fell back to the no-tool pass). */
  deepError?: string;
  /** Why the deep pass did not run ("diff dưới 20 LOC"). */
  deepSkipped?: string;
  /** Files in the copy of the repository the agent worked in. */
  deep?: DeepReport | null;
  history: ReviewRound[];
  reviewId: number;
  /** The repo (GitLab project) reviewed: links the knowledge line to its page. */
  projectId?: number | null;
}) {
  if (!basis) {
    return (
      <Card title="Căn cứ review">
        <p className="muted" style={{ margin: 0 }}>
          Lần review này chạy trước khi CodePulse ghi lại căn cứ đối chiếu.
        </p>
      </Card>
    );
  }
  const previous = previousRun(history, history.findIndex((h) => h.id === reviewId));
  const changed = new Set(changedRules(basis, previous?.basis ?? null));
  const cites = (rule: BasisRule) => findings.filter((f) => f.rule_id === rule.name).length;
  const rules = basis.rules ?? [];
  const procedure = (basis.instructions ?? []).filter((d) => d.procedure);
  const instructions = (basis.instructions ?? []).filter((d) => !d.procedure);
  const notLoaded = basis.instructions_not_loaded ?? [];
  const opened = notLoaded.filter((d) => d.read);
  const indexed = notLoaded.filter((d) => !d.read);
  const sharedRepo = basis.claude_repo;
  // The catalog split by where each file came from, so the shared repo's files are named after it.
  const sharedName = sharedRepo?.repo ?? "repo .claude dùng chung";
  const indexedGroups = [
    {
      key: "shared",
      label: (
        <>
          repo dùng chung <code>{sharedName}</code>
        </>
      ),
      docs: indexed.filter((d) => d.source === "shared"),
    },
    { key: "repo", label: <>thư mục .claude của repo này</>, docs: indexed.filter((d) => d.source !== "shared") },
  ].filter((g) => g.docs.length > 0);

  return (
    <Card title="Căn cứ review" subtitle="Những gì AI đã đối chiếu trong lần review này">
      <div className="basis">
        {basis.loc_limit && (
          <Alert tone="warning">
            Review chạy lại bỏ qua giới hạn LOC: {basis.loc_limit.loc.toLocaleString("vi-VN")} LOC, vượt ngưỡng{" "}
            {basis.loc_limit.max.toLocaleString("vi-VN")}.
          </Alert>
        )}
        {(basis.severity_enforced?.length ?? 0) > 0 && (
          <div>
            <h4>Quy tắc mức độ đã áp ({basis.severity_enforced!.length})</h4>
            <ul className="small">
              {basis.severity_enforced!.map((r, i) => (
                <li key={i}>
                  <code>{r.rule}</code>: {r.title}{" "}
                  <span className="muted">
                    ({r.file_path}:{r.line_start}) hạ từ {r.from} xuống {r.to}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {(basis.exposure_enforced?.length ?? 0) > 0 && (
          <div>
            <h4>Hạ mức theo phạm vi ảnh hưởng ({basis.exposure_enforced!.length})</h4>
            <ul className="small">
              {basis.exposure_enforced!.map((r, i) => (
                <li key={i}>
                  <code>{r.rule}</code>: {r.title}{" "}
                  <span className="muted">
                    ({r.file_path}:{r.line_start}) hạ từ {r.from} xuống {r.to}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {(basis.duplicates?.length ?? 0) > 0 && (
          <div>
            <h4>Trùng finding đang mở ở review khác ({basis.duplicates!.length})</h4>
            <ul className="small">
              {basis.duplicates!.map((r, i) => (
                <li key={i}>
                  {r.title}{" "}
                  <span className="muted">
                    ({r.file_path}:{r.line_start}) trùng finding #{r.duplicate_of} của{" "}
                  </span>
                  <Link href={`/reviews/${r.review}`}>review #{r.review}</Link>
                  <span className="muted">; không tính lại (review báo {r.from})</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {basis.knowledge && (
          <KnowledgeSection knowledge={basis.knowledge} applied={basis.applied_rules ?? []} projectId={projectId} />
        )}
        {basis.rubric && (
          <section>
            <h4>Rubric {basis.rubric.version}</h4>
            <div className="chips" style={{ margin: 0 }}>
              {basis.rubric.lens.map((l, i) => (
                <span key={l} className="chip">
                  {i + 1}. {l}
                </span>
              ))}
            </div>
          </section>
        )}

        <section>
          <h4>
            Quy tắc đội
            {basis.rules_ref ? <span className="muted small"> · file đọc ở nhánh {basis.rules_ref}</span> : null}
          </h4>
          {rules.length === 0 ? (
            <p className="muted small" style={{ margin: 0 }}>
              Chưa cấu hình quy tắc cho dự án / repo này (Admin › Repo › Quy tắc review).
            </p>
          ) : (
            <div className="table-wrap">
              <table className="stack-sm">
                <thead>
                  <tr>
                    <th>Quy tắc</th>
                    <th>Nguồn</th>
                    <th>Trạng thái</th>
                    <th className="num">Finding viện dẫn</th>
                    <th>Dấu vân tay</th>
                  </tr>
                </thead>
                <tbody>
                  {rules.map((r) => {
                    const st = RULE_STATUS[r.status] ?? { label: r.status };
                    const n = cites(r);
                    return (
                      <tr key={`${r.kind}:${r.name}`}>
                        <td data-label="Quy tắc">
                          {r.kind === "file" ? <code>{r.name}</code> : r.name}
                          {changed.has(r.name) && (
                            <Pill tone="info">đã đổi so với #{previous?.id}</Pill>
                          )}
                        </td>
                        <td className="muted" data-label="Nguồn">
                          {RULE_KIND[r.kind] ?? r.kind}
                        </td>
                        <td data-label="Trạng thái">
                          <Pill tone={st.tone}>{st.label}</Pill>
                        </td>
                        <td className="num" data-label="Finding viện dẫn">
                          {n || "—"}
                        </td>
                        <td className="muted" data-label="Dấu vân tay">
                          {r.hash ? <code title={r.chars ? `${r.chars} ký tự` : undefined}>{r.hash}</code> : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section>
          <h4>Tài liệu, agent và kỹ năng (.claude)</h4>
          {(mode === "deep" || mode === "agent") && sharedRepo && (
            <p className="small" style={{ margin: "0 0 6px" }}>
              Repo .claude dùng chung của dự án: <code>{sharedRepo.repo}</code>
              {sharedRepo.status === "used" ? (
                <span className="muted">
                  {" "}
                  @ {sharedRepo.ref} ({sharedRepo.sha})
                  {sharedRepo.mount_error ? (
                    <Pill tone="warn">không chép được vào bản sao: agent chỉ dùng phần được trích</Pill>
                  ) : null}
                </span>
              ) : (
                <Pill tone="warn">
                  {sharedRepo.status === "other_connection" ? "khác kết nối GitLab, không đọc được" : "không tải được"}
                </Pill>
              )}
            </p>
          )}
          {mode === "agent" ? (
            // Flow v2 (docs/specs/19 §4): the main pass ran inside a copy of the repository.
            <div className="small">
              <AgentWork deep={deep} />{" "}
              <span className="muted">
                {basis.knowledge
                  ? // knowledge_sections(): with a Tiền đề the prompt carries it instead of .claude excerpts.
                    "Prompt dùng Tiền đề review ở trên thay cho trích đoạn .claude, nên không có danh sách file .claude riêng."
                  : basis.fast_guidance?.length
                    ? `Prompt kèm trích đoạn .claude chọn theo thay đổi: ${basis.fast_guidance.map((g) => g.path).join(", ")}.`
                    : "Không có trích đoạn .claude nào đưa vào prompt."}
              </span>
            </div>
          ) : mode !== "deep" ? (
            <p className="muted small" style={{ margin: 0 }}>
              {deepError
                ? `Review sâu đã thử nhưng không chạy được (${deepError}); kết quả là của review nhanh, chỉ dựa trên diff và quy tắc ở trên.`
                : `Review nhanh: chỉ đọc diff và quy tắc ở trên, không mở mã nguồn của repo${
                    deepSkipped ? ` (không chạy review sâu: ${deepSkipped})` : ""
                  }.`}
            </p>
          ) : instructions.length === 0 && procedure.length === 0 ? (
            <p className="muted small" style={{ margin: 0 }}>
              Review sâu đã mở repo nhưng không thấy CLAUDE.md, AGENTS.md, .claude/rules, agent hay kỹ năng review nào.
            </p>
          ) : (
            <dl className="basis-docs">
              {procedure.length > 0 && (
                <div>
                  <dt>Quy trình review</dt>
                  <dd>
                    {procedure.map((d) => (
                      <DocRef key={`${d.source}:${d.path}`} doc={d} sharedRepo={sharedRepo?.repo} />
                    ))}
                  </dd>
                </div>
              )}
              {INSTRUCTION_KIND.map(({ kind, label }) => {
                const paths = instructions.filter((d) => d.kind === kind);
                if (!paths.length) return null;
                return (
                  <div key={kind}>
                    <dt>{label}</dt>
                    <dd>
                      {paths.map((d) => (
                        <DocRef key={`${d.source}:${d.path}`} doc={d} sharedRepo={sharedRepo?.repo} />
                      ))}
                    </dd>
                  </div>
                );
              })}
              {opened.length > 0 && (
                <div>
                  <dt>Agent tự mở thêm</dt>
                  <dd>
                    {opened.map((d) => (
                      <DocRef key={`${d.source}:${d.path}`} doc={d} sharedRepo={sharedRepo?.repo} />
                    ))}
                  </dd>
                </div>
              )}
            </dl>
          )}
          {mode === "deep" && indexed.length > 0 && (
            <details className="small" style={{ marginTop: 6 }}>
              <summary className="muted">
                {indexed.some((d) => d.reason === "catalog")
                  ? `${indexed.length} file .claude còn lại nằm trong mục lục, agent không cần mở cho thay đổi này`
                  : `Có ${indexed.length} file .claude không được nạp`}{" "}
                ({indexedGroups.map((g, i) => (
                  <span key={g.key}>
                    {i > 0 && ", "}
                    {g.docs.length} từ {g.label}
                  </span>
                ))}
                )
              </summary>
              {indexedGroups.map((g) => (
                <div key={g.key} style={{ marginTop: 4 }}>
                  <div className="muted">
                    Từ {g.label} ({g.docs.length} file):
                  </div>
                  <ul className="muted" style={{ margin: "2px 0 0", paddingLeft: 18 }}>
                    {g.docs.map((d) => (
                      <li key={`${d.source}:${d.path}`}>
                        <code>{d.path}</code> · {NOT_LOADED_REASON[d.reason] ?? d.reason}
                        {d.same_as ? (
                          <>
                            {" "}
                            (giống <code>{d.same_as}</code>)
                          </>
                        ) : null}
                        {d.why?.length ? ` · ${d.why.join("; ")}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
              <p className="muted" style={{ margin: "4px 0 0" }}>
                Muốn luôn trích một file: Admin › Repo › mở dự án › Repo .claude dùng chung › File nạp thêm.
              </p>
            </details>
          )}
          {basis.profile && (
            <p className="muted small" style={{ marginBottom: 0 }}>
              Hồ sơ dự án dựng từ commit <code>{basis.profile.sha ?? "?"}</code>
              {basis.profile.built_at ? ` ngày ${date(basis.profile.built_at)}` : ""}
              {typeof basis.profile.confidence === "number"
                ? `, độ tin cậy ${Math.round(basis.profile.confidence * 100)}%`
                : ""}
              .
            </p>
          )}
        </section>
      </div>
    </Card>
  );
}

/** The review knowledge the deep pass ran against (docs/specs/19 §4.1): version, state, what was loaded. */
function KnowledgeSection({
  knowledge,
  applied,
  projectId,
}: {
  knowledge: BasisKnowledge;
  applied: AppliedRule[];
  projectId?: number | null;
}) {
  // The chip used to count `knowledge.applied_rules`, a key the worker never wrote: it read
  // "0 quy tắc severity áp dụng" on every review, whatever rules the project had.
  const used = applied.filter((r) => r.applies);
  return (
    <section>
      <h4>
        Tiền đề review v{knowledge.version}
        {projectId ? (
          <>
            {" "}
            <Link href={`/projects/${projectId}/knowledge`} className="small">
              xem tiền đề
            </Link>
          </>
        ) : null}
      </h4>
      <div className="chips" style={{ margin: "0 0 6px" }}>
        {knowledge.approved ? <Pill tone="good">đã được lead duyệt</Pill> : <Pill tone="warn">tiền đề chưa được lead duyệt</Pill>}
        {knowledge.stale && <Pill tone="warn">đã cũ so với .claude hiện tại</Pill>}
        <span className="chip small">{knowledge.invariants} bất biến</span>
        <span className="chip small">{knowledge.checks_loaded.length} check nạp</span>
        {typeof knowledge.severity_rules === "number" && (
          <span className="chip small">{knowledge.severity_rules} quy tắc mức độ nạp</span>
        )}
        {applied.length > 0 && (
          <span className="chip small">
            {used.length}/{applied.length} bất biến, check có áp dụng
          </span>
        )}
      </div>
      {knowledge.checks_loaded.length > 0 && (
        <p className="small" style={{ margin: "0 0 4px" }}>
          <span className="muted">Check khớp diff:</span> {knowledge.checks_loaded.join(" · ")}
        </p>
      )}
      {used.length > 0 && (
        <p className="small" style={{ margin: 0 }}>
          <span className="muted">Reviewer đã áp dụng:</span>{" "}
          {used.map((r) => (
            <code key={r.rule_id} title={r.where ?? undefined} style={{ marginRight: 6 }}>
              {r.rule_id}
            </code>
          ))}
        </p>
      )}
    </section>
  );
}

type BasisDoc = Pick<
  NonNullable<ReviewBasis["instructions"]>[number],
  "path" | "source" | "status" | "why" | "read"
>;

/** One quoted or opened Claude file: its path, where it came from and why it was chosen. */
function DocRef({ doc, sharedRepo }: { doc: BasisDoc; sharedRepo?: string }) {
  return (
    <span>
      <code title={doc.source === "shared" ? `từ ${sharedRepo ?? "repo dùng chung"}` : undefined}>{doc.path}</code>
      {doc.source === "shared" && <Pill tone="info">dùng chung</Pill>}
      {doc.status && doc.status !== "used" && (
        <Pill tone={RULE_STATUS[doc.status]?.tone}>{RULE_STATUS[doc.status]?.label ?? doc.status}</Pill>
      )}
      {/* Partial or left out: the agent was told and could open the whole file. */}
      {doc.read === true && <Pill tone="good">agent đã mở file</Pill>}
      {doc.read === false && <span className="muted small"> · agent chưa mở file</span>}
      {doc.why?.length ? <span className="muted small"> ({doc.why.join("; ")})</span> : null}
    </span>
  );
}

/**
 * What the agentic pass did in the copy of the repository (docs/specs/19 §4.2): the proof that a
 * review ran "deep" and not only on the diff. Older reviews kept only the turn count.
 */
function AgentWork({ deep }: { deep?: DeepReport | null }) {
  const seen = deep?.files_seen ? ` (${deep.files_seen.toLocaleString("vi-VN")} file)` : "";
  const turns = deep?.turns ?? null;
  if (!deep?.tool_calls) {
    return (
      <>
        Review sâu: agent chạy trong bản sao mã nguồn của repo tại commit này{seen}
        {turns !== null ? `, ${turns} lượt` : ""}.{" "}
        <span className="muted">
          Lần review này chạy trước khi CodePulse ghi lại agent đã mở file nào
          {turns !== null && turns <= 1 ? "; 1 lượt thường nghĩa là agent trả lời ngay, không mở file nào" : ""}.
        </span>
      </>
    );
  }
  const calls = Object.entries(deep.tool_calls);
  const total = calls.reduce((n, [, c]) => n + c, 0);
  const read = deep.files_read ?? [];
  const readTotal = deep.files_read_total ?? read.length;
  if (total === 0) {
    return (
      <>
        <Pill tone="warn" icon="alert">
          Agent không mở file nào
        </Pill>{" "}
        Có bản sao repo{seen} nhưng agent trả lời ngay mà không đọc thêm code: kết quả thực chất chỉ dựa trên diff.
      </>
    );
  }
  return (
    <>
      Review sâu: agent chạy trong bản sao mã nguồn của repo tại commit này{seen}
      {turns !== null ? `, ${turns} lượt` : ""}, gọi {calls.map(([name, n]) => `${name} ${n} lần`).join(", ")}
      {readTotal ? `, mở ${readTotal} file` : ", không mở file nào (chỉ tìm kiếm)"}.
      {read.length > 0 && (
        <details className="small" style={{ marginTop: 4 }}>
          <summary className="muted">File agent đã mở</summary>
          <ul className="muted" style={{ margin: "2px 0 0", paddingLeft: 18 }}>
            {read.map((path) => (
              <li key={path}>
                <code>{path}</code>
              </li>
            ))}
            {readTotal > read.length && <li>… và {readTotal - read.length} file khác</li>}
          </ul>
        </details>
      )}
    </>
  );
}
