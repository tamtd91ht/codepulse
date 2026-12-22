"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";

import { Alert, Card, EmptyState, Loading, Message } from "@/components/ui";
import { ApiError, api, sensitiveAt, useApi } from "@/lib/api";
import type { CatalogPermission, PermissionCatalog, PermissionReview as Review, PermissionReviewRow, PermissionSetRow, UserPermissions } from "@/lib/types";

const personName = (p: { full_name: string | null; email: string | null }) => p.full_name ?? p.email ?? "?";

/**
 * Admin › Phân quyền › Rà soát (docs/specs/21 §19): the people whose rights do not work as
 * whoever gave them meant, each with what is wrong and the way to fix it.
 */
export function PermissionReview({ onOpenPerson }: { onOpenPerson: (userId: number) => void }) {
  const review = useApi<Review>("/admin/permissions/review");
  const sets = useApi<PermissionSetRow[]>("/admin/permission-sets");
  const catalog = useApi<PermissionCatalog>("/admin/permissions/catalog");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  if (!review.data || !sets.data || !catalog.data) return <Loading error={review.error ?? sets.error ?? catalog.error} rows={6} />;
  const data = review.data;
  const byKey: Record<string, CatalogPermission> = {};
  for (const g of catalog.data.groups) for (const p of g.permissions) byKey[p.key] = p;
  const labels = (keys: string[]) => keys.map((k) => byKey[k]?.label ?? k).join("; ");
  const total = data.role_gaps.length + data.unreached.length + data.no_project.length + data.no_set.length;

  /** Give one person one more set: the sets given to them now (read again, never a cached list:
   * sending a stale one would take a set from whoever got it since), and this one. */
  async function give(setId: number, person: PermissionReviewRow["user"]) {
    const set = sets.data?.find((s) => s.id === setId);
    if (!set) {
      setMessage("Lỗi: bộ quyền này không còn trong danh sách. Tải lại trang rồi thử lại.");
      return;
    }
    const sensitive = set.items.filter((i) => sensitiveAt(byKey[i.permission], i.scope)).map((i) => byKey[i.permission]?.label ?? i.permission);
    const ask = `Gán bộ "${set.name}" (${set.items.length} quyền) cho ${personName(person)}?${sensitive.length ? `\n\nBộ có quyền nhạy cảm (dữ liệu từng người): ${sensitive.join("; ")}.` : ""}`;
    if (!window.confirm(ask)) return;
    setBusy(true);
    setMessage(null);
    try {
      const held = await api.get<UserPermissions>(`/admin/users/${person.id}/permissions`);
      const given = held.sets.filter((s) => s.via === "given").map((s) => s.id);
      if (!given.includes(set.id))
        await api.put(`/admin/users/${person.id}/permission-sets`, {
          set_ids: [...given, set.id],
          // The set may have gained a sensitive right since the list was read: the question
          // above named what it held then, so only what was asked is confirmed.
          confirm_sensitive: sensitive.length > 0,
        });
      setMessage(`Đã gán bộ "${set.name}" cho ${personName(person)}.`);
      await Promise.all([review.mutate(), sets.mutate()]);
    } catch (e) {
      const text = e instanceof ApiError ? e.message : String(e);
      setMessage(
        text.includes("confirm_sensitive")
          ? "Lỗi: bộ quyền vừa được thêm quyền nhạy cảm. Bấm gán lại để xem và xác nhận."
          : `Lỗi: ${text}`,
      );
      await sets.mutate();
    } finally {
      setBusy(false);
    }
  }

  const open = (row: PermissionReviewRow) => (
    <button type="button" className="sm ghost" onClick={() => onOpenPerson(row.user.id)}>
      Mở quyền của người này
    </button>
  );
  const memberSet = sets.data.find((s) => s.auto_role === "member");

  return (
    <div className="stack">
      <Message text={message} onClose={() => setMessage(null)} />
      {total === 0 ? (
        <EmptyState icon="checkCircle" tone="good" title="Không có gì cần sửa">
          Mọi người đang hoạt động đều có bộ quyền hợp với vai trò, vào được ít nhất một dự án, và không quyền nào đặt ở phạm vi không với tới đâu.
        </EmptyState>
      ) : (
        <Alert tone="info">
          {total} dòng cần xem. Danh sách chỉ gồm người đang hoạt động, không tính admin (admin có mọi quyền). Dòng nào bạn cố ý để
          vậy thì cứ để: màn này chỉ nêu, không tự sửa.
        </Alert>
      )}
      <Section
        title="Có vai trò nhưng chưa có bộ quyền của vai trò đó"
        subtitle="Vai trò (Lead, Manager, quản lý dự án…) không tự cấp quyền: phải gán bộ. Không gán nếu bạn cố ý không cho."
        rows={data.role_gaps}
        what={(row) => `Thiếu bộ: ${row.missing.map((m) => m.name).join(", ")}`}
        action={(row) => (
          <>
            {row.missing.map((m) => (
              <button key={m.id} type="button" className="sm" disabled={busy} onClick={() => void give(m.id, row.user)}>
                Gán bộ {m.name}
              </button>
            ))}
          </>
        )}
      />
      <Section
        title="Có quyền ở phạm vi Dự án mình quản lý nhưng không quản lý dự án nào"
        subtitle="Quyền chưa có hiệu lực, hoặc chỉ còn tới việc của chính họ và team họ lead. Sửa: đổi phạm vi sang Tất cả, hoặc cấp qua bộ quyền riêng của dự án (Quản trị dự án)."
        rows={data.unreached}
        what={(row) =>
          [
            row.dead.length ? `Chưa có hiệu lực (${row.dead.length}): ${labels(row.dead)}` : "",
            row.narrowed.length ? `Chỉ còn việc của mình / team mình lead (${row.narrowed.length}): ${labels(row.narrowed)}` : "",
          ]
            .filter(Boolean)
            .join(" · ")
        }
        action={open}
      />
      <Section
        title="Có quyền nhưng không vào được dự án nào"
        subtitle="Gần như mọi màn chỉ hiện việc trong dự án mình vào được. Sửa: thêm người này vào dự án ở tab Quyền truy cập của dự án."
        rows={data.no_project}
        what={() => "Chưa được thêm vào dự án nào"}
        action={() => (
          <Link className="button sm ghost" href="/admin#repos">
            Mở Dự án &amp; Repo
          </Link>
        )}
      />
      <Section
        title="Không có bộ quyền nào"
        subtitle="Không được gán bộ nào (trực tiếp, qua team hay trong một dự án): không xem được cả việc của chính mình. Tài khoản bot không tính."
        rows={data.no_set}
        what={() => "Chưa được gán bộ quyền nào"}
        action={(row) =>
          memberSet ? (
            <button type="button" className="sm" disabled={busy} onClick={() => void give(memberSet.id, row.user)}>
              Gán bộ {memberSet.name}
            </button>
          ) : (
            open(row)
          )
        }
      />
    </div>
  );
}

function Section({
  title,
  subtitle,
  rows,
  what,
  action,
}: {
  title: string;
  subtitle: string;
  rows: PermissionReviewRow[];
  what: (row: PermissionReviewRow) => string;
  action: (row: PermissionReviewRow) => ReactNode;
}) {
  return (
    <Card title={`${title} (${rows.length})`} subtitle={subtitle} flush defaultCollapsed={rows.length === 0} collapsible>
      {rows.length === 0 ? (
        <p className="muted small adm-pad">Không có ai.</p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Người</th>
                <th>Vấn đề</th>
                <th>Sửa</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.user.id}>
                  <td>
                    {personName(row.user)}
                    {row.user.full_name && row.user.email && <div className="small muted">{row.user.email}</div>}
                  </td>
                  <td className="small">{what(row)}</td>
                  <td>
                    <span style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>{action(row)}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
