import type { TaskSpace } from "@/lib/types";

/** docs/specs/21 §18: the parts of a dự án's Task setup, split off tasks.manage. */
export type TaskSpaceRight = "tasks.config" | "tasks.versions" | "tasks.version_delete" | "tasks.sprint_delete" | "tasks.automation" | "tasks.import";

/** Holds `key` over this dự án (the server's `rights`; an older server: tasks.manage). */
export function spaceCan(space: TaskSpace | undefined | null, key: TaskSpaceRight): boolean {
  if (!space) return false;
  return space.rights ? space.rights.includes(key) : space.can_manage;
}

/** Whether the ⚙ Cài đặt tab has anything for this person. */
export function canSetUp(space: TaskSpace | undefined | null): boolean {
  return spaceCan(space, "tasks.config") || spaceCan(space, "tasks.automation") || spaceCan(space, "tasks.import");
}
