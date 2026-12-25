"use client";
import { useEffect, useRef, useState } from "react";
import { usePreferences } from "./preferences-provider";
import { useInteractionDialog } from "./interaction-dialog-provider";
import { supportButtonClass, supportInputClass } from "./support-request-form";
import { SupportError, supportErrorText, supportFetch, type SupportFlight, type SupportLimitState } from "../lib/support-client";

import { StorageLimit, StorageUsage } from "./account-storage";
import {quotaFields,visibleQuotaGroups,type QuotaName} from "../lib/quota-fields";

export function SupportLimitEditor({ userId, onChanged, onDirtyChange }: { userId: string; onChanged: () => void; onDirtyChange?: (value: boolean) => void }) {
  const { resolvedLocale } = usePreferences(), zh = resolvedLocale === "zh-CN", { confirm } = useInteractionDialog();
  const [open, setOpen] = useState(false), [state, setState] = useState<SupportLimitState | null>(null), [error, setError] = useState<unknown>(null);
  const [importLimit, setImportLimit] = useState(""), [mergeLimit, setMergeLimit] = useState(""), [reason, setReason] = useState(""), [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false);
  const [storage, setStorage] = useState<number | null>(null);
  const [extra,setExtra]=useState<Partial<Record<QuotaName,string>>>({});
  const flight = useRef<SupportFlight | null>(null);
  const path = `/api/admin/users/${encodeURIComponent(userId)}/limit-overrides`;
  const capacity = Boolean(state?.storage?.enabled);
  const visible = new Set<QuotaName>(visibleQuotaGroups(capacity).flatMap(group => group.keys));
  const dirty = Boolean(state && (storage !== (state.storage?.override_bytes ?? null) || Object.entries(extra).some(([k,v])=>v!==String(state.extra_approved?.[k as QuotaName]??"")) || reason || importLimit !== String(state.approved.import_size_mb ?? "") || mergeLimit !== String(state.approved.merge_message_count ?? ""))) || uncertain;
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  const load = async () => {
    setBusy(true); setError(null);
    try { const result = await supportFetch<SupportLimitState>(path); setState(result); setStorage(result.storage?.override_bytes ?? null); setExtra({}); setImportLimit(String(result.approved.import_size_mb ?? "")); setMergeLimit(String(result.approved.merge_message_count ?? "")); setReason(""); }
    catch (e) { setError(e); } finally { setBusy(false); }
  };
  const save = async () => {
    if (!state || busy || (!flight.current && invalid)) return;
    if (!flight.current && !(await confirm({ title: zh ? "更新此账户限制？" : "Update this account's limits?", description: zh ? "留空的项目会恢复系统默认值。保存后立即生效，历史申请记录不变。" : "Blank fields use the system default. Changes take effect immediately; request history stays intact.", confirmLabel: zh ? "保存限制" : "Save limits" }))) return;
    setBusy(true); setError(null);
    flight.current ??= { path, method: "PUT", key: crypto.randomUUID(), payload: {
      base_revision: state.revision, reason,
      limits: {
        ...(capacity ? { storage_bytes: storage } : { import_size_mb: importLimit ? Number(importLimit) : null }),
        ...Object.fromEntries(Object.entries(extra).filter(([key]) => visible.has(key as QuotaName))
          .map(([key, value]) => [key, value === "" ? null : Number(value)])),
        merge_message_count: mergeLimit ? Number(mergeLimit) : null,
      },
    } };
    setUncertain(true);
    try { const result = await supportFetch<SupportLimitState>(path, flight.current); setState(result); setStorage(result.storage?.override_bytes ?? null); setExtra({}); setImportLimit(String(result.approved.import_size_mb ?? "")); setMergeLimit(String(result.approved.merge_message_count ?? "")); setReason(""); flight.current = null; setUncertain(false); onChanged(); }
    catch (e) { setError(e); if (e instanceof SupportError && e.status >= 400 && e.status < 500 && e.status !== 401) { flight.current = null; setUncertain(false); } }
    finally { setBusy(false); }
  };
  const invalidNumber = (value: string, max: number, min = 0) => value !== ""
    && (!Number.isSafeInteger(Number(value)) || Number(value) < min || Number(value) > max);
  const invalid = (capacity
    ? storage !== null && (!Number.isSafeInteger(storage) || storage < 0)
    : invalidNumber(importLimit, state?.hard_bounds.import_size_mb ?? 2147483647))
    || invalidNumber(mergeLimit, 2147483647)
    || quotaFields.some(([key,,,,lo,hi]) => visible.has(key) && invalidNumber(extra[key] ?? "", hi, Math.max(0, lo)));
  return <details className="border-t border-ui" open={open} onToggle={e => { const next = e.currentTarget.open; setOpen(next); if (next && !state && !busy) void load(); }}><summary className="min-h-11 cursor-pointer py-3 text-sm text-secondary">{zh ? "账户限额调整" : "Account limit adjustment"}</summary><div className="space-y-3 pb-3">
    {state ? <form className="space-y-3" onSubmit={e => { e.preventDefault(); void save(); }}>
    {state.storage?.enabled ? <>
      <StorageUsage value={state.storage} zh={zh} />
      <StorageLimit zh={zh} value={storage} inherited={state.storage.default_bytes} onChange={setStorage} disabled={busy || uncertain} />
    </> : <p className="text-xs text-secondary">{zh ? "仅作用于此账户。留空继承系统额度，可标记 0 的额度为不限；解析预算及授权时效需为正数。" : "Applies only to this account. Blank inherits; 0 is unlimited where indicated; parser budgets and grant lifetime must be positive."}</p>}<div className="grid gap-3 sm:grid-cols-2">{!state.storage?.enabled && <label className="text-sm">{zh ? "单文件导入（MiB）" : "Import per file (MiB)"}<input type="number" step={1} min={0} max={state.hard_bounds.import_size_mb ?? undefined} disabled={busy || uncertain} className={supportInputClass} value={importLimit} onChange={e => setImportLimit(e.target.value)} /></label>}<label className="text-sm">{zh ? "合并消息数" : "Merged messages"}<input type="number" step={1} min={0} max={2147483647} disabled={busy || uncertain} className={supportInputClass} value={mergeLimit} onChange={e => setMergeLimit(e.target.value)} /></label></div>{state.extra_approved ? visibleQuotaGroups(Boolean(state.storage?.enabled)).map(group => <details className="border-t border-ui" key={group.id} open={group.open}><summary className="min-h-11 cursor-pointer py-3 text-sm">{zh ? group.zh : group.en}</summary><div className="grid gap-3 pb-3 sm:grid-cols-2">{group.keys.map(name => quotaFields.find(([key]) => key === name)!).map(([k,,cn,en,lo,hi]) => <label key={k} className="min-w-0 text-sm">{zh?cn:en}<span className="ml-1 text-xs text-secondary">{lo > 0 ? (zh?`最小 ${lo}`:`Min ${lo}`) : (zh?"0 为不限":"0 = unlimited")}</span><input type="number" min={Math.max(0,lo)} max={hi} step={1} disabled={busy||uncertain} className={supportInputClass} value={extra[k]??String(state.extra_approved?.[k]??"")} placeholder={(zh?"继承：":"Inherited: ")+String(state.extra_effective?.[k]??"—")} onChange={e=>setExtra({...extra,[k]:e.target.value})}/></label>)}</div></details>):null}<label className="block text-sm">{zh ? "调整原因" : "Reason"}<textarea required maxLength={2000} disabled={busy || uncertain} className={supportInputClass} value={reason} onChange={e => setReason(e.target.value)} /></label><button type="submit" className={supportButtonClass} disabled={busy || (!uncertain && (!dirty || !reason.trim() || invalid))}>{uncertain ? (zh ? "重试同一次保存" : "Retry this save") : (zh ? "保存限制" : "Save limits")}</button></form> : null}
    {busy ? <p role="status" className="text-sm text-secondary">{zh ? "处理中…" : "Working…"}</p> : null}
    {error ? <div role="alert" className="space-y-2 text-sm"><p>{supportErrorText(error, zh)}</p>{!uncertain ? <button type="button" className={supportButtonClass} onClick={() => { void (async () => { if (dirty && !(await confirm({ title: zh ? "重新读取限制？" : "Reload limits?", description: zh ? "当前尚未保存的调整会被替换。" : "This replaces the unsaved limit adjustment.", confirmLabel: zh ? "重新读取" : "Reload" }))) return; await load(); })(); }}>{zh ? "重新读取" : "Reload"}</button> : null}</div> : null}
  </div></details>;
}
