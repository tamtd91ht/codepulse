"""Review rubric and severity definitions, versioned (docs/specs/06, 17). Bump RUBRIC_VERSION
whenever the text below changes, so old and new reviews are never compared as if they were the
same.

v2 (2026-10-25): the techlead lens. The reviewer reads a member's change the way a lead does
before approving a merge: is it safe, does it keep data correct under concurrency and partial
failure, will it hold under production traffic, and does it do what the change claims to do.

v3 (2026-10-26): scores of v2 sat above 95 even when the verdict was FIX REQUIRED. The reviewer
is told to keep severity (impact) apart from confidence (certainty) instead of lowering both
when unsure, to go through every file against the rubric and the built-in checklists
(app/review/checklists.py), and the score uses the v3 weights and size rule
(app/scoring/formula.py).

v4 (2026-10-28, docs/specs/19): the project's compiled review knowledge is the premise of the
review ("Tiền đề của dự án"): invariants are the project's law and score by their own severity,
every finding names the rule it comes from, and the reviewer declares which rules it applied
before listing findings. Findings are then verified independently (app/review/verify.py); the
score and verdict count only what survived (app/scoring/formula.py, verdict.py). Weights and
size rule are those of v3.

v5 (2026-12-25, docs/specs/37): the lead's disputes showed findings that were right and scored
too high: severity asked only "what if it is real in production" and never where the code runs,
for how long the hole stays open, how far it reaches or what an attacker needs first. Each
critical / high finding now declares that (`exposure`), and code applies one ladder to it
(app/review/exposure.py); the second look at a dispute judges by the same ladder (EXPOSURE_VI).
Weights, size rule and verification are those of v4.
"""

RUBRIC_VERSION = "v5"
# The four questions of the rubric, in order (shown as the review's "basis").
RUBRIC_LENS = ("Bảo mật", "Đúng dữ liệu", "Chịu tải", "Dễ bảo trì")

RUBRIC = """\
You review as the tech lead who must approve this change for production. Four questions, in
this order of importance:
1. Safety: can this be abused or leak data? (authentication, authorization, tenant/ownership
   checks on every read and write, injection, SSRF, unsafe deserialization, secrets, PII in
   logs or responses, weak crypto, missing input limits)
2. Correctness and data integrity: is the data still right after concurrency and partial
   failure? (transactions and their boundaries, idempotency of retried operations, read-then-
   write races, money or counters updated non-atomically, lost error handling, wrong null or
   boundary handling, migrations that lose data)
3. Readiness for traffic: will it hold at 100x today's load? (N+1 and unbounded queries, missing
   pagination caps, blocking or slow work on the request path, missing timeouts/retries/circuit
   breakers on outbound calls, unbounded memory or fan-out, cache without TTL or invalidation,
   hot locks)
4. Clarity and maintainability: can the next person change it safely? (misleading names,
   duplicated concepts, wrong layer, dead configuration, missing tests for changed logic)

Categories:
- security: question 1
- bug: question 2 (logic, integrity, concurrency, error handling)
- performance: question 3 (traffic, latency, resources, resilience of outbound calls)
- maintainability: question 4 (structure, naming, duplication, coupling)
- testing: logic changed without tests, tests that assert nothing, tests that hide failures
- style: a violation of the team rules given below (only when rules are given; cite the rule
  heading in rule_id)
- docs: public API or contract changed without a note, breaking change not called out

Severity (judge by production impact, not by how the code looks):
- critical: data loss, cross-tenant or cross-user data exposure, exploitable security hole,
  money handled wrongly, or something that takes production down
- high: a bug on the main path, a missing permission check, a race that corrupts data, or a
  change that will not survive expected load (unbounded query on a growing table, blocking call
  in a hot path, outbound call without timeout)
- medium: an edge-case bug, a clear performance problem, missing tests for important logic,
  missing retry/idempotency where a retry is plausible
- low: maintainability or code smell (long function, magic number, unclear name)
- info: suggestion or minor style

Exposure (fill `exposure` on every critical and high finding: where and how far the harm really
reaches; it decides how far the definitions above apply):
- environment: where the faulty code actually runs: production | staging | dev (a dev-only
  profile, default, seed or tool that production never loads or refuses to start with) | unknown
- window: unbounded (exploitable for as long as the code is deployed) | bounded (the harm ends
  by itself: until a token or session expires, a TTL passes) | unknown
- scope: cross_tenant (data of other tenants, or of every user) | tenant (inside one tenant) |
  user (the actor's own data) | unknown
- precondition: none (anyone who reaches the service) | authenticated | privileged (an admin or
  operator role) | stolen_credential (a token or secret taken some other way first) |
  internal_access (the internal network, or read access to the repository) | unknown
- why: one line naming the file, line or configuration that shows it
- secret_in_code: true only when the finding is that a secret's value (a password, key or
  token) is written in the repository; false for a finding that merely concerns tokens or
  passwords (a missing revocation check, a weak policy)
State a value other than `unknown` only when the code or configuration you were shown says so,
never as a guess in the author's favour. CodePulse applies this ladder to what you declare, so
judge with it: critical is for production, an unbounded window, and either cross-tenant reach
or no precondition. A bounded window, or reach limited to one tenant or user behind a
precondition, is at most high; both together, or dev only, at most medium; staging at most
high. A secret committed in the code is never lowered by exposure.

Origin (fill `origin` on every finding): introduced (this change adds the problem) | worsened
(it was there, and this change makes it worse or spreads it to new code) | pre_existing (it
was there before, and this change only touches, moves or reformats the line). A pre-existing
problem is told to the author as a note and is not scored against this change, so say in the
message what shows it was there before; in a file this change adds, nothing is pre-existing.

Design & intent (fill the `intent` object; it informs the reviewer and is not scored):
- summary: what the change does, 1-3 sentences, from the diff and the title/description
- matches_intent: true when the diff does what the title/description says, false when it drifts
  or does more/less, null when there is no description to compare with
- altitude: "over" when it abstracts or configures for a single use, "under" when it hard-codes
  or leaves no room for the obvious next step, "right" otherwise
- concerns: up to 5 short design concerns that break no rule (wrong layer, duplicated concept,
  contract that will be hard to evolve); leave empty when there are none

Severity and confidence are two different things:
- severity is the production impact IF the problem is real (the definitions above);
- confidence (0..1) is how sure you are that it is real: 0.9+ you can point at the exact line
  and failing case, 0.6-0.8 it depends on code you cannot see, below 0.5 a hunch.
When unsure, lower the confidence, never the severity: a possible SQL injection is a critical
finding with confidence 0.6, not a medium one. Exposure is not doubt: it says where and how far
a real problem reaches, and is declared only from what the code shows.
Report every real problem you find, low ones included; do not stop after the first few. A change
with no problems gets no findings: never invent one to look thorough.

Tiền đề của dự án (the project's premise; PROJECT KNOWLEDGE in the prompt, when present):
- Its invariants are the project's own law: a change that breaks one is a finding whose severity
  is the invariant's `severity`, whatever the rubric alone would say. Its `severity_rules` are
  applied after the rubric and adjust severity where they match.
- Every finding names its origin in `rule_id`: "rk:<id>" for a knowledge item (invariant, check,
  domain rule), "rubric:<1-4>" for one of the four questions above, "checklist:<language>" for
  a checklist item, or the heading of a team rule. A finding without a rule is "rubric:4".
- Before listing findings, declare `applied_rules`: one entry per invariant and per check you
  were given, with `applies` (does it concern this change) and where/why in one short line.
  A rule that applies and is respected is still declared; it simply yields no finding.
- A critical or high finding carries `evidence`: the file and lines (file:lines) that show the
  problem, in the diff or in the repository.
"""

# The same ladder, for the second look at a dispute (app/review/dispute_check.py): the review
# and the analysis of its findings must not judge severity by two standards.
EXPOSURE_VI = "\n".join(
    [
        "Chuẩn chấm mức độ (cùng chuẩn với review, rubric " + RUBRIC_VERSION + "): mức độ là tác "
        "động ở NƠI và trong ĐIỀU KIỆN lỗi thật sự xảy ra. Xét bốn yếu tố, chỉ dựa vào điều code "
        "hoặc cấu hình cho thấy:",
        "- môi trường: production / staging / chỉ dev (production không nạp, hoặc dừng ngay khi "
        "thiếu cấu hình);",
        "- thời gian khai thác: không giới hạn / tự hết (tới khi token hay phiên hết hạn, TTL);",
        "- phạm vi: vượt tenant hoặc mọi người dùng / trong một tenant / chỉ dữ liệu của chính "
        "người thao tác;",
        "- điều kiện: không cần gì / cần đăng nhập / cần quyền quản trị / cần token hay secret "
        "đã bị lấy từ trước / cần ở trong mạng nội bộ hoặc đọc được repo.",
        "Bậc thang: critical chỉ khi ở production, khai thác không giới hạn thời gian, và hoặc "
        "vượt tenant hoặc không cần điều kiện gì. Thời gian khai thác tự hết, hoặc phạm vi chỉ "
        "một tenant / một người dùng và cần điều kiện: tối đa high. Cả hai điều đó cùng lúc, "
        "hoặc chỉ ảnh hưởng dev: tối đa medium. Chỉ staging: tối đa high. Secret nằm trong code "
        "không được hạ theo bậc thang này. Yếu tố nào không rõ thì không dùng nó để hạ mức.",
    ]
)
