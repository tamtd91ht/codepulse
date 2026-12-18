/** Web links into a repo, GitLab or GitHub style (docs/specs/34 §4; app/collector/links.py). */

export type RepoKind = "gitlab" | "github";
export type LinkTarget = "mr" | "commit" | "tree" | "blob" | "issue";

const GITLAB: Record<LinkTarget, string> = {
  mr: "-/merge_requests",
  commit: "-/commit",
  tree: "-/tree",
  blob: "-/blob",
  issue: "-/issues",
};
const GITHUB: Record<LinkTarget, string> = { mr: "pull", commit: "commit", tree: "tree", blob: "blob", issue: "issues" };

/** The source of a repo URL: the kind the API gave, else github.com by its host, else GitLab. */
export function repoKind(repoUrl: string, kind?: string | null): RepoKind {
  if (kind === "github" || kind === "gitlab") return kind;
  try {
    return new URL(repoUrl).hostname.replace(/^www\./, "") === "github.com" ? "github" : "gitlab";
  } catch {
    return "gitlab";
  }
}

export function repoLink(repoUrl: string, target: LinkTarget, ref: string | number, kind?: string | null): string {
  const paths = repoKind(repoUrl, kind) === "github" ? GITHUB : GITLAB;
  return `${repoUrl.replace(/\/$/, "")}/${paths[target]}/${ref}`;
}

export const repoHostName = (repoUrl: string, kind?: string | null) =>
  repoKind(repoUrl, kind) === "github" ? "GitHub" : "GitLab";
