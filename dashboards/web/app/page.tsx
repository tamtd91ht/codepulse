"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Loading } from "@/components/ui";
import { can, useApi } from "@/lib/api";
import type { Me } from "@/lib/types";

/** Whoever holds overview.view (docs/specs/21) lands on the overview; everyone else on their own page. */
export default function Home() {
  const router = useRouter();
  const { data: me, error } = useApi<Me>("/auth/me");

  useEffect(() => {
    if (!me) return;
    router.replace(can(me, "overview.view") ? "/overview" : `/members/${me.id}`);
  }, [me, router]);

  return <Loading error={error} />;
}
