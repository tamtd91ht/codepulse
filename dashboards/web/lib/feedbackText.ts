/* Phản ánh: helpers with no dependency, tested on their own (docs/specs/32 §12). */

/** What the person typed, one address per line (or separated by spaces), without repeats. */
export function splitLinks(text: string): string[] {
  return [...new Set(text.split(/\s+/).filter(Boolean))];
}

/** Why an address is not accepted, or null. The server checks the same things. */
export function linkProblem(raw: string): string | null {
  const said = raw.length > 60 ? `${raw.slice(0, 60)}…` : raw;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return `“${said}” chưa phải link: cần bắt đầu bằng http:// hoặc https://`;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return `“${said}” cần bắt đầu bằng http:// hoặc https://`;
  if (url.username || url.password) return "Link không được chứa tài khoản hoặc mật khẩu";
  if (!url.hostname.includes(".") && !url.hostname.includes(":") && url.hostname !== "localhost") return `“${said}” thiếu tên miền`;
  return null;
}

/** Every line that holds something that is no link, each said with its line number (#11): the
 * person sees which line to correct, and nothing is dropped silently. */
export function linkProblems(text: string): string[] {
  const out: string[] = [];
  text.split("\n").forEach((line, n) => {
    for (const raw of line.split(/\s+/).filter(Boolean)) {
      const problem = linkProblem(raw);
      if (problem) out.push(`Dòng ${n + 1}: ${problem}`);
    }
  });
  return out;
}

/** The questions to show: those of the last analysis, then answered ones it no longer asks. */
export function questionsOf<A extends { question: string }>(asked: string[], answers: A[]): { question: string; answer: A | null }[] {
  const clean = [...new Set(asked.map((q) => q.split(/\s+/).filter(Boolean).join(" ")).filter(Boolean))];
  const by = new Map(answers.map((a) => [a.question, a]));
  return [
    ...clean.map((question) => ({ question, answer: by.get(question) ?? null })),
    ...answers.filter((a) => !clean.includes(a.question)).map((a) => ({ question: a.question, answer: a })),
  ];
}
