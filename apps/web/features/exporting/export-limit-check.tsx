"use client";

import { useEffect, useRef, useState } from "react";
import { readAccountCapabilities, type AccountCapabilities } from "../../lib/auth-client";
import { assertOfflineAccess, authenticationGeneration } from "../../lib/offline-access";
import type { QuotaInstanceName } from "../../lib/quota-fields";

export type ExportLimit = "size" | "request" | "selection" | "catalog" | "part" | "part-size" | "canonical";

export function exportLimit(status: number, detail: unknown, code?: string): ExportLimit | null {
  if (status === 413) {
    if (code === "CONTENT_REQUEST_TOO_LARGE") return "request";
    if (detail === "PLAIN_EXPORT_LIMIT") return "canonical";
    return "size";
  }
  if (status === 422 && typeof detail === "string" &&
      /^Select at most \d+ messages or export the whole conversation\.$/.test(detail)) return "selection";
  if (status === 422 && Array.isArray(detail) && detail.length === 1 &&
      detail[0]?.loc?.at?.(-1) === "annotation_ids" && typeof detail[0].msg === "string" &&
      /^(?:Value error, )?Configured export_selected_count quota exceeded \(\d+\)\.$/.test(detail[0].msg)) return "selection";
  return null;
}

export function failedExportLimit(code: string | null | undefined): ExportLimit {
  if (code === "CONTEXT_SPLIT_CATALOG_LIMIT") return "catalog";
  if (code === "CONTEXT_SPLIT_MEMBER_TOO_LARGE") return "part";
  if (code === "CONTEXT_SPLIT_SIZE_MISMATCH") return "part-size";
  return "size";
}

type Scope = {
  limit: ExportLimit;
  selected?: number;
  canonical?: boolean;
  archive?: boolean;
  attachments?: boolean;
  split?: boolean;
};

function relevantLimits(scope: Scope): QuotaInstanceName[] {
  if (scope.limit === "selection") return ["maximum_export_selected_count"];
  if (scope.limit === "request") return ["maximum_content_request_mb"];
  if (scope.limit === "catalog") return ["maximum_archive_catalog_mb"];
  if (scope.limit === "part-size") return ["maximum_context_part_mb"];
  if (scope.limit === "part") return ["maximum_context_part_mb", "maximum_bundle_compressed_mb"];
  if (scope.limit === "canonical") return ["maximum_canonical_messages", "maximum_canonical_line_mb"];
  const fields: QuotaInstanceName[] = ["maximum_bundle_expanded_mb"];
  if (scope.archive) fields.push("maximum_bundle_compressed_mb", "maximum_bundle_entries");
  if (scope.attachments) fields.push("maximum_bundle_objects", "maximum_bundle_object_mb");
  if (scope.canonical) fields.push("maximum_canonical_messages", "maximum_canonical_line_mb");
  if (scope.split) fields.push("maximum_context_part_mb");
  return fields;
}

// Only mounted after a definite rejection. A read never queues an export or
// retries the previous write. The API remains authoritative at submission.
export function ExportLimitCheck({ zh, onRaised, ...scope }: Scope & { zh: boolean; onRaised: () => void }) {
  const [baseline, setBaseline] = useState<AccountCapabilities | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "checking" | "unchanged" | "failed">("loading");
  const pending = useRef<AbortController | null>(null);
  const generation = useRef(authenticationGeneration());
  useEffect(() => {
    const controller = new AbortController();
    pending.current = controller;
    readAccountCapabilities(controller.signal).then(value => {
      assertOfflineAccess(generation.current);
      setBaseline(value);
      setState("ready");
    }).catch(() => { if (!controller.signal.aborted) setState("failed"); })
      .finally(() => { if (pending.current === controller) pending.current = null; });
    return () => pending.current?.abort();
  }, []);

  async function check() {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setState("checking");
    try {
      assertOfflineAccess(generation.current);
      const current = await readAccountCapabilities(controller.signal);
      assertOfflineAccess(generation.current);
      const count = current.maximum_export_selected_count;
      const admitsSelection = !scope.selected || count === 0 || (count !== undefined && count >= scope.selected);
      const raised = scope.limit === "selection" ? Boolean(scope.selected) : relevantLimits(scope).some(key => {
        const prior = baseline?.[key], next = current[key];
        return prior !== undefined && prior > 0 && next !== undefined && (next === 0 || next > prior);
      });
      // A member must fit both the decimal part target and the ZIP byte limit.
      const partBytes = (caps: AccountCapabilities | null) => Math.min(
        (caps?.maximum_context_part_mb || Infinity) * 1_000_000,
        (caps?.maximum_bundle_compressed_mb || Infinity) * 1024 ** 2);
      if (admitsSelection && raised && (scope.limit !== "part" || partBytes(current) > partBytes(baseline))) onRaised();
      else {
        if (!baseline) setBaseline(current);
        setState(baseline ? "unchanged" : "ready");
      }
    } catch {
      if (!controller.signal.aborted) setState("failed");
    } finally {
      if (pending.current === controller) pending.current = null;
    }
  }

  const busy = state === "loading" || state === "checking";
  return <div className="flex flex-wrap items-center gap-x-3 text-sm">
    <button type="button" className="min-h-11 text-accent underline" disabled={busy} onClick={() => void check()}>
      {busy ? (zh ? "正在核对额度…" : "Checking limits…") : (zh ? "核对导出额度" : "Check export limits")}
    </button>
    {state === "unchanged" && <span role="status" className="text-secondary">{zh ? "导出额度未提高或仍不足，请缩小范围或联系管理员。" : "Export limits have not increased enough. Reduce the scope or ask an administrator."}</span>}
    {state === "failed" && <span role="status" className="text-secondary">{zh ? "核对失败，原选项已保留。请稍后再试。" : "Could not check limits. Your options are retained. Try again later."}</span>}
  </div>;
}
