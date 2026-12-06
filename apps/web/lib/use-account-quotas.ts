"use client";
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ACCOUNT_CAPABILITIES_CHANGED_EVENT, readAccountCapabilities } from "./auth-client";
import { canUseServer, useServerSession } from "./server-session";
import type { QuotaInstanceName } from "./quota-fields";

/** A missing policy cannot forbid a draft. The server rechecks every write. */
export function useAccountQuotas(online = true) {
  const session = useServerSession();
  const client = useQueryClient();
  useEffect(() => {
    if (!online) return;
    const reload = () => { void client.invalidateQueries({ queryKey: ["account-capabilities", session.userId] }); };
    window.addEventListener(ACCOUNT_CAPABILITIES_CHANGED_EVENT, reload);
    return () => window.removeEventListener(ACCOUNT_CAPABILITIES_CHANGED_EVENT, reload);
  }, [client, online, session.userId]);
  const { data } = useQuery({
    queryKey: ["account-capabilities", session.userId],
    queryFn: ({ signal }) => readAccountCapabilities(signal),
    enabled: online && canUseServer(session.userId),
    staleTime: 30_000,
  });
  return (name: QuotaInstanceName) => {
    const value = data?.[name];
    return online && value && value > 0 ? value : Infinity;
  };
}
