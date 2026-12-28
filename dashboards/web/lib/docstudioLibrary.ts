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

/** Whether a document is about this function: made for it, for its module or for everything.
 * An uploaded one is about the places it was put at only (docs/specs/38 §12): a BRD hung at a
 * module is counted as a document, and does not stand for each function under the module. */
export const covers = (d: { imported: boolean; scope: string[] }, key: string) =>
  d.imported ? d.scope.includes(key) : wholeKnowledge(d) || d.scope.some((s) => key === s || key.startsWith(`${s}/`));

/** The sources to add in one go, each with the kind its name suggests: shown, and changed by
 * the person before anything is sent. */
export const proposed = <S extends { id: number; name: string }>(sources: S[]) => sources.map((s) => ({ ...s, kind: named(s.name) }));

/** The kind a name says, or none: in a list sent in one go, a file whose name says nothing is
 * left out until the person chooses. */
function named(name: string): UploadKind | "" {
  const kind = guessKind(name);
  return kind !== "brd" || /(^|[^a-z])brd([^a-z]|$)/i.test(name) ? kind : "";
}
