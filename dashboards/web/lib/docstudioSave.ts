/** Saving the test cases as they are typed (docs/specs/38 §5): one request at a time, each on the
 * content the one before it left, and nothing said to be saved that is not. No React here. */

import type { StudioCase } from "./docstudio";

export type SaveState = "saved" | "waiting" | "saving" | "partial" | "refused" | "failed";
export interface Kept {
  hash: string;
  status: string;
  cases: StudioCase[];
}
type Send = (cases: StudioCase[], base: string, status: string) => Promise<{ hash: string; status: string }>;

type Tell = (state: SaveState, error?: { refused: boolean; cause: unknown }) => void;

type Unfit = (c: StudioCase) => string | null;

/** What can be sent now: a case that is not fit yet goes as the server has it, a new one waits. */
export function sendable(cases: StudioCase[], server: StudioCase[], unfit: Unfit): StudioCase[] {
  const had = new Map(server.map((c) => [c.id, c]));
  return cases.flatMap((c) => (unfit(c) ? (had.get(c.id) ?? []) : c));
}

const same = (a: StudioCase[], b: StudioCase[]) => a.length === b.length && a.every((c, i) => c === b[i]);

export class CaseQueue {
  /** On screen. */
  cases: StudioCase[];
  /** On screen when all of it was last on the server. */
  private clean: StudioCase[];
  private server: StudioCase[];
  private status: string;
  /** Contents this editor has moved on from: an answer that comes late may still carry one. */
  private past = new Set<string>();
  private running: Promise<unknown> | null = null;
  private stopped = false;
  base: string;

  private send: Send;
  private tell: Tell;
  private isRefusal: (cause: unknown) => boolean;
  private unfit: Unfit;

  constructor(from: Kept, send: Send, tell: Tell, isRefusal: (cause: unknown) => boolean, unfit: Unfit) {
    this.unfit = unfit;
    this.send = send;
    this.tell = tell;
    this.isRefusal = isRefusal;
    this.cases = this.clean = this.server = from.cases;
    this.base = from.hash;
    this.status = from.status;
  }

  get dirty() {
    return this.cases !== this.clean;
  }

  show(cases: StudioCase[]) {
    this.cases = cases;
    if (!this.stopped) this.tell(this.dirty ? "waiting" : "saved");
  }

  /** What the server now has. True: it takes the place of what is on screen. */
  accept(now: Kept): boolean {
    if (this.running) return false;
    if (now.hash === this.base) {
      this.status = now.status;
      return false;
    }
    // Unsaved text stays, to be saved or, after a refusal, copied.
    if (this.past.has(now.hash) || this.dirty) return false;
    this.moveTo(now.hash, now.status);
    this.cases = this.clean = this.server = now.cases;
    this.stopped = false;
    return true;
  }

  private moveTo(hash: string, status: string) {
    if (hash !== this.base) this.past.add(this.base);
    this.past.delete(hash);
    this.base = hash;
    this.status = status;
  }

  /** `call` alone: no save starts before it is done. */
  async alone<T>(call: () => Promise<T>): Promise<T> {
    while (this.running) await this.running;
    const mine = call();
    const held = mine.then(
      () => undefined,
      () => undefined,
    );
    this.running = held;
    try {
      return await mine;
    } finally {
      if (this.running === held) this.running = null;
    }
  }

  /** True once all that is on screen is on the server. */
  async flush(): Promise<boolean> {
    for (;;) {
      while (this.running) await this.running;
      if (!this.dirty) return true;
      if (this.stopped) return false;
      const screen = this.cases;
      const out = sendable(screen, this.server, this.unfit);
      const whole = same(out, screen);
      if (out.length && !same(out, this.server)) {
        if (!(await this.alone(() => this.put(out)))) return false;
      }
      if (this.cases !== screen) continue; // typed on meanwhile
      if (whole) this.clean = screen;
      this.tell(whole ? "saved" : "partial");
      return whole;
    }
  }

  private async put(out: StudioCase[]): Promise<boolean> {
    this.tell("saving");
    try {
      const done = await this.send(out, this.base, this.status);
      this.server = out;
      this.moveTo(done.hash, done.status);
      return true;
    } catch (cause) {
      const refused = this.isRefusal(cause);
      this.stopped = refused;
      this.tell(refused ? "refused" : "failed", { refused, cause });
      return false;
    }
  }

  /** Nothing more is sent: the person gives up what is left. */
  discard() {
    this.stopped = true;
  }
}
