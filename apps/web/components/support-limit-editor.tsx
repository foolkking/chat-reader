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
    && (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) < min || Number(value) > max);
  const invalid = (capacity
    ? storage !== null && (!Number.isSafeInteger(storage) || storage < 0)
    : invalidNumber(importLimit, state?.hard_bounds.import_size_mb ?? 2147483647))
    || invalidNumber(mergeLimit, 2147483647)
    || quotaFields.some(([key,,,,lo,hi]) => visible.has(key) && invalidNumber(extra[key] ?? "", hi, Math.max(0, lo)));
  const integer = (value: string, onChange: (input: string) => void, max: number, min = 0) => {
    const bad = invalidNumber(value, max, min);
    return <>
      <input type="text" inputMode="numeric" role="spinbutton" min={min} max={max}
        aria-valuemin={min} aria-valuemax={max} aria-valuenow={bad || value === "" ? undefined : Number(value)}
        aria-invalid={bad} disabled={busy || uncertain} className={supportInputClass} value={value}
        placeholder={zh ? "留空继承" : "Blank to inherit"} onChange={e => onChange(e.target.value)} />
      {bad && <span className="block text-xs text-[var(--danger)]">{zh ? `请输入 ${min} 到 ${max} 的整数或留空。` : `Enter an integer from ${min} to ${max} or leave blank.`}</span>}
    </>;
  };
  const currentLimit = (value: number | undefined) => value != null && <span className="block text-xs text-secondary">
    {zh ? "当前生效 " : "Currently "}{value || (zh ? "不限" : "Unlimited")}
  </span>;
  const extraInput = (name: QuotaName) => {
    const [, , cn, en, lo, hi] = quotaFields.find(([key]) => key === name)!;
    const value = extra[name] ?? String(state?.extra_approved?.[name] ?? "");
    const change = (next: string) => setExtra(previous => ({ ...previous, [name]: next }));
    const effective = state?.extra_effective?.[name];
    if (name === "background_tasks") return <label key={name} className="min-w-0 text-sm">
      {zh ? "此账户后台并发" : "Background tasks for this account"}
      <select aria-label={zh ? "此账户后台并发" : "Background tasks for this account"} className={supportInputClass}
        value={value} disabled={busy || uncertain} onChange={event => change(event.target.value)}>
        <option value="">{zh ? "继承系统" : "Inherit"}</option>
        <option value="0">{zh ? "自动" : "Automatic"}</option>
        <option value="1">{zh ? "1 个，依次处理" : "1 at a time"}</option>
        <option value="2">{zh ? "最多 2 个" : "Up to 2"}</option>
      </select>
      <span className="block text-xs leading-5 text-secondary">{zh
        ? `当前最多 ${effective || 2} 个，不能超过全站并发。`
        : `Currently up to ${effective || 2}. The site limit always applies.`}</span>
    </label>;
    const hint = lo > 0 ? (zh ? `最小 ${lo}` : `Min ${lo}`) : (zh ? "0 为不限" : "0 = unlimited");
    return <label key={name} className="min-w-0 text-sm">{zh ? cn : en}
      <span className="ml-1 text-xs text-secondary">{hint}</span>
      {integer(value, change, hi, Math.max(0, lo))}
      {currentLimit(effective)}
    </label>;
  };
  return <details className="border-t border-ui" open={open} onToggle={e => { const next = e.currentTarget.open; setOpen(next); if (next && !state && !busy) void load(); }}><summary className="min-h-11 cursor-pointer py-3 text-sm text-secondary">{zh ? "账户限额调整" : "Account limit adjustment"}</summary><div className="space-y-3 pb-3">
    {state ? <form className="space-y-3" onSubmit={e => { e.preventDefault(); void save(); }}>
    {state.storage?.enabled ? <>
      <StorageUsage value={state.storage} zh={zh} />
      <StorageLimit zh={zh} value={storage} inherited={state.storage.default_bytes} onChange={setStorage} disabled={busy || uncertain} />
    </> : null}
    <p className="text-xs text-secondary">{zh ? "留空继承全站默认值。合并消息数填 0 表示不限。" : "Blank fields inherit site defaults. Use 0 for unlimited merged messages."}
      {!capacity && (zh ? "单文件导入同样适用。" : "The same applies to file size.")}</p>
    <div className="grid gap-3 sm:grid-cols-2">
      {!capacity && <div className="min-w-0 text-sm"><label>{zh ? "单文件导入（MiB）" : "Import per file (MiB)"}
        {integer(importLimit, setImportLimit, state.hard_bounds.import_size_mb ?? 2147483647)}
      </label>{currentLimit(state.effective.import_size_mb)}</div>}
      <div className="min-w-0 text-sm"><label>{zh ? "合并消息数" : "Merged messages"}{integer(mergeLimit, setMergeLimit, 2147483647)}</label>
        {currentLimit(state.effective.merge_message_count)}</div>
    </div>
    {state.extra_approved && visibleQuotaGroups(capacity).map(group => <details className="border-t border-ui" key={group.id} open={group.open}>
      <summary className="min-h-11 cursor-pointer py-3 text-sm">{zh ? group.zh : group.en}</summary>
      <div className="grid gap-3 pb-3 sm:grid-cols-2">{group.keys.map(extraInput)}</div>
    </details>)}
    <label className="block text-sm">{zh ? "调整原因" : "Reason"}<textarea required maxLength={2000} disabled={busy || uncertain} className={supportInputClass} value={reason} onChange={e => setReason(e.target.value)} /></label><button type="submit" className={supportButtonClass} disabled={busy || (!uncertain && (!dirty || !reason.trim() || invalid))}>{uncertain ? (zh ? "重试同一次保存" : "Retry this save") : (zh ? "保存限制" : "Save limits")}</button></form> : null}
    {busy ? <p role="status" className="text-sm text-secondary">{zh ? "处理中…" : "Working…"}</p> : null}
    {error ? <div role="alert" className="space-y-2 text-sm"><p>{supportErrorText(error, zh)}</p>{!uncertain ? <button type="button" className={supportButtonClass} onClick={() => { void (async () => { if (dirty && !(await confirm({ title: zh ? "重新读取限制？" : "Reload limits?", description: zh ? "当前尚未保存的调整会被替换。" : "This replaces the unsaved limit adjustment.", confirmLabel: zh ? "重新读取" : "Reload" }))) return; await load(); })(); }}>{zh ? "重新读取" : "Reload"}</button> : null}</div> : null}
  </div></details>;
}
