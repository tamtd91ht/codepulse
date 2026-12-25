/** Documents uploaded into the library (docs/specs/38 §11). Pure: tested without a page. */

export type UploadKind = "brd" | "srs" | "testcases" | "acceptance";

/** A guess from the file's name, to start from; the person decides. */
export function guessKind(name: string): UploadKind {
  const said = name
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/đ/g, "d");
  if (/(^|[^a-z])srs([^a-z]|$)|dac ta/.test(said)) return "srs";
  if (/test ?cases?|kiem thu|(^|[^a-z])tcs?([^a-z]|$)/.test(said)) return "testcases";
  if (/bien ban|nghiem thu|(^|[^a-z])uat([^a-z]|$)/.test(said)) return "acceptance";
  return "brd";
}

export const titleOf = (name: string) => name.replace(/\.[a-z]{2,4}$/i, "").trim() || name;

/** An uploaded document that hangs nowhere is not "about everything" as a generated one is. */
export const unplaced = (d: { imported: boolean; scope: string[] }, at: string[]) => d.imported && at.length === 0;
export const wholeKnowledge = (d: { imported: boolean; scope: string[] }) => !d.imported && d.scope.length === 0;

/** Whether a document is about this function: made for it, for its module or for everything. */
export const covers = (d: { imported: boolean; scope: string[] }, key: string) =>
  wholeKnowledge(d) || d.scope.some((s) => key === s || key.startsWith(`${s}/`));
