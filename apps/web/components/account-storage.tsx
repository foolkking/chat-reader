"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { authenticationGeneration } from "../lib/offline-access";
import { supportFetch } from "../lib/support-client";
import { usePreferences } from "./preferences-provider";

export type StorageSummary = {
  enabled: boolean; used_bytes: number; available_bytes: number | null;
  default_bytes: number; override_bytes: number | null; limit_bytes: number | null;
  breakdown: Record<"attachments" | "messages" | "notes" | "context" | "skills", number>;
};
type StoragePage = StorageSummary & { has_more: boolean; items: {
  name: string; size: number; references: number;
  conversations: { id: string; title: string; deleting: boolean }[];
}[] };
const units = ["B", "KiB", "MiB", "GiB", "TiB"];
export function storageSize(bytes: number) {
  const unit = Math.max(0, Math.min(4, Math.floor(Math.log2(bytes || 1) / 10)));
  return `${Number((bytes / 1024 ** unit).toFixed(2))} ${units[unit]}`;
}

export function StorageLimit({ value, onChange, zh, inherited, disabled }: {
  value: number | null; onChange: (amount: number | null) => void; zh: boolean; inherited?: number; disabled?: boolean;
}) {
  const initial = value ? units.findLastIndex((_, i) => value % 1024 ** i === 0) : 3;
  const [unit, setUnit] = useState(initial);
  const mode = value === null ? "inherit" : value === 0 ? "unlimited" : "limit";
  const amount = value && Number.isFinite(value) ? value / 1024 ** unit : "";
  const label = inherited == null ? (zh ? "每用户存储上限" : "Storage per account") : (zh ? "此账户存储上限" : "Account storage limit");
  const effective = value ?? inherited;
  const valid = Number.isSafeInteger(effective) && Number(effective) >= 0;
  return <fieldset disabled={disabled} className="min-w-0 space-y-2 text-sm">
    <legend className="font-medium text-primary">{label}</legend>
    <div className="flex flex-wrap gap-2">
      <select aria-label={label} className="input-base min-h-11 min-w-0 max-w-full px-3" value={mode}
        onChange={e => onChange(e.target.value === "inherit" ? null : e.target.value === "unlimited" ? 0 : NaN)}>
        {inherited != null && <option value="inherit">{zh ? "继承系统" : "Inherit"}</option>}
        <option value="unlimited">{zh ? "不限" : "Unlimited"}</option>
        <option value="limit">{zh ? "指定容量" : "Set a limit"}</option>
      </select>
      {mode === "limit" && <>
        <input aria-label={zh ? "容量" : "Capacity"} type="number" step="any" inputMode="decimal" required
          className="input-base min-h-11 w-32 min-w-0 grow px-3" value={amount} aria-invalid={!valid}
          onChange={e => onChange(e.target.valueAsNumber > 0 ? e.target.valueAsNumber * 1024 ** unit : NaN)} />
        <select className="input-base min-h-11 px-3" aria-label={zh ? "容量单位" : "Capacity unit"} value={unit}
          onChange={e => { const next = Number(e.target.value); setUnit(next); onChange(amount ? amount * 1024 ** next : NaN); }}>
          {units.map((name, i) => <option key={name} value={i}>{name}</option>)}
        </select>
      </>}
    </div>
    {!valid ? <p role="alert" className="text-xs text-[var(--danger)]">{zh ? "请填写容量，换算后须为正整数字节。" : "Enter a capacity in whole positive bytes."}</p>
      : <p className="text-xs text-secondary">{zh ? "保存后：" : "After saving: "}{effective ? `${storageSize(effective)} · ${effective.toLocaleString()} B` : zh ? "不限" : "Unlimited"}</p>}
  </fieldset>;
}

export function StorageUsage({ value, zh }: { value: StorageSummary; zh: boolean }) {
  return <p className="flex flex-wrap gap-x-3 text-sm tabular-nums text-secondary">
    <span>{zh ? "已用 " : "Used "}{storageSize(value.used_bytes)}</span>
    {value.enabled && <span>{value.limit_bytes ? (zh ? `可用 ${storageSize(value.available_bytes ?? 0)} / 上限 ${storageSize(value.limit_bytes)}` : `${storageSize(value.available_bytes ?? 0)} free of ${storageSize(value.limit_bytes)}`) : zh ? "不限" : "Unlimited"}</span>}
    {value.limit_bytes && value.used_bytes > value.limit_bytes ? <span className="text-[var(--danger)]">{zh ? "超出 " : "Over by "}{storageSize(value.used_bytes - value.limit_bytes)}</span> : null}
  </p>;
}

export function AccountStorage({ compact = false }: { compact?: boolean }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const [offset, setOffset] = useState(0);
  const page = useQuery({ queryKey: ["account-storage", authenticationGeneration(), offset, compact],
    queryFn: ({signal}) => supportFetch<StoragePage>(`/api/me/storage?offset=${offset}&limit=${compact ? 0 : 20}`, undefined, signal),
    retry: false, gcTime: 0, refetchOnWindowFocus: true });
  const value = page.data;
  const refresh = <button type="button" disabled={page.isFetching} onClick={() => void page.refetch()} className="min-h-11 text-sm text-accent underline">{zh ? "刷新用量" : "Refresh usage"}</button>;
  if (page.isError) return <div role="alert" className="text-sm">{zh ? "无法读取账户用量。" : "Usage unavailable."} {refresh}</div>;
  if (!value) return <p role="status" className="text-xs text-secondary">{zh ? "正在读取账户用量…" : "Loading storage…"}</p>;
  if (compact) return <StorageUsage value={value} zh={zh} />;
  const parts = value.breakdown;
  return <section className="min-w-0 space-y-2 border-b border-ui pb-3" aria-busy={page.isFetching}>
    <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-sm font-semibold">{zh ? "账户存储" : "Account storage"}</h3>{refresh}</div>
    <StorageUsage value={value} zh={zh} />
    <p className="text-xs leading-5 text-secondary">{zh ? "附件 " : "Files "}{storageSize(parts.attachments)} · {zh ? "正文与历史 " : "Text & history "}{storageSize(parts.messages)} · {zh ? "笔记、接续与 Skill " : "Notes, context & Skills "}{storageSize(parts.notes + parts.context + parts.skills)}</p>
    <details><summary className="min-h-11 cursor-pointer py-3 text-sm">{zh ? "按大小查看附件和关联对话" : "Largest files and linked conversations"}</summary>
      <p className="text-xs leading-5 text-secondary">{zh ? "同一文件只计一次。打开对话管理文件，历史版本仍引用时不会释放；删除最后一份引用后刷新用量。" : "Files count once. Open a conversation to manage its files. Refresh after removing the last reference, including history."}</p>
      {!value.items.length && <p className="py-3 text-sm text-secondary">{zh ? "此页没有附件。" : "No files on this page."}</p>}
      <ul className="divide-y divide-[var(--border)]">{value.items.map((item, index) => <li key={offset + index} className="py-2 text-sm">
        <div className="flex flex-wrap justify-between gap-2"><span className="min-w-0 break-all">{item.name}</span><span className="text-secondary">{storageSize(item.size)} · {item.references}{zh ? " 处引用" : " references"}</span></div>
        <div className="flex flex-wrap gap-x-4">{item.conversations.map(link => link.deleting ? <span key={link.id} className="text-xs text-secondary">{zh ? "正在删除…" : "Deleting…"}</span> : <a key={link.id} className="inline-flex min-h-11 min-w-0 items-center break-all text-accent underline" href={`/conversations/${link.id}`} target="_blank" rel="noreferrer">{link.title || (zh ? "打开对话" : "Open conversation")} ↗</a>)}</div>
      </li>)}</ul>
      {(offset > 0 || value.has_more) && <div className="flex gap-3"><button type="button" className="btn-secondary min-h-11 px-3" disabled={!offset} onClick={() => setOffset(offset - 20)}>{zh ? "上一页" : "Previous"}</button><button type="button" className="btn-secondary min-h-11 px-3" disabled={!value.has_more} onClick={() => setOffset(offset + 20)}>{zh ? "下一页" : "Next"}</button></div>}
    </details>
  </section>;
}
