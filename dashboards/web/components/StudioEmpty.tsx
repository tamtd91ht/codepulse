"use client";

/** An empty knowledge says what to do next, on every tab that lives from it (docs/specs/38 §10). */

import Link from "next/link";
import type { ReactNode } from "react";

import { EmptyState } from "@/components/ui";
import { type StudioProject, studioHolds } from "@/lib/docstudio";

export function EmptyKnowledge({ project, title = "Kho nghiệp vụ trống", children }: { project: StudioProject; title?: string; children: ReactNode }) {
  return (
    <EmptyState icon="book" title={title}>
      <span className="studio-empty">
        <span>{children}</span>
        {studioHolds(project, "docstudio.use") ? (
          <Link className="button sm" href={`/docstudio?project=${project.id}&tab=imports`}>
            Tới tab Import
          </Link>
        ) : (
          <span>Người có quyền DocStudio sẽ đưa tài liệu vào.</span>
        )}
      </span>
    </EmptyState>
  );
}
