"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { getConversations } from "../lib/api";
import { authenticationGeneration } from "../lib/offline-access";

const pageSize = 20;

export function scanScopeError(detail: string, zh: boolean) {
  const maximum = /batch_action_count quota exceeded \((\d+)\)/i.exec(detail)?.[1];
  if (maximum) return zh
    ? `每次最多扫描 ${maximum} 个对话。请分批选择，或申请提高批量操作上限。`
    : `Scan up to ${maximum} conversations at a time. Select a smaller batch or request a higher batch limit.`;
  if (/only support active conversations/i.test(detail)) return zh
    ? "部分对话已归档或删除。请清空选择后重新选择活动对话。"
    : "Some conversations were archived or removed. Clear the selection and choose active conversations again.";
  if (/at least one active conversation/i.test(detail)) return zh
    ? "还没有可扫描的活动对话。请先导入或创建对话。"
    : "No active conversations to scan. Import or create a conversation first.";
  return null;
}

export function CleanupConversationPicker({ zh, selected, onChange, disabled }: {
  zh: boolean;
  selected: string[];
  onChange: Dispatch<SetStateAction<string[]>>;
  disabled: boolean;
}) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const checked = useMemo(() => new Set(selected), [selected]);
  const editing = text.trim() !== query;
  useEffect(() => {
    if (!editing) return;
    const timer = window.setTimeout(() => { setQuery(text.trim()); setOffset(0); }, 250);
    return () => window.clearTimeout(timer);
  }, [editing, text]);
  const candidates = useQuery({
    queryKey: ["content-cleanup-conversations", authenticationGeneration(), query, offset],
    queryFn: ({ signal }) => getConversations({
      q: query, offset, limit: pageSize + 1, statusScope: "active", sort: "title", direction: "asc",
    }, signal),
    enabled: !editing,
    retry: false,
    gcTime: 0,
  });
  const loading = editing || candidates.isPending;
  const items = !loading && !candidates.isError ? candidates.data ?? [] : [];
  const button = "btn-secondary min-h-11 px-3 text-xs disabled:opacity-50";
  return <fieldset disabled={disabled} className="min-w-0 space-y-2">
    <legend className="sr-only">{zh ? "选择活动对话" : "Select active conversations"}</legend>
    <div className="flex flex-wrap items-center gap-2">
      <input type="search" aria-label={zh ? "搜索活动对话标题" : "Search active conversation titles"}
        placeholder={zh ? "按标题搜索" : "Search by title"} maxLength={200}
        className="min-h-11 min-w-0 flex-1 basis-44 rounded-lg border border-ui bg-page px-3 text-sm text-primary"
        value={text} onChange={event => setText(event.target.value)} />
      <span role="status" className="text-xs text-secondary">{zh ? `已选 ${selected.length} 个` : `${selected.length} selected`}</span>
      <button type="button" className="btn-ghost min-h-11 px-2 text-xs text-accent disabled:opacity-50"
        onClick={() => onChange([])} disabled={!selected.length}>{zh ? "清空选择" : "Clear selection"}</button>
    </div>
    <div key={`${query}:${offset}`} className="max-h-60 divide-y divide-[var(--border)] overflow-y-auto border-y border-ui">
      {items.slice(0, pageSize).map(item => (
        <label key={item.id} className="flex min-h-11 items-center gap-3 px-2 py-2 text-sm text-primary hover:bg-subtle focus-within:bg-subtle">
          <input type="checkbox" className="h-4 w-4 shrink-0 accent-[var(--accent)]" checked={checked.has(item.id)}
            onChange={() => onChange(current => current.includes(item.id) ? current.filter(id => id !== item.id) : [...current, item.id])} />
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{item.display_title || item.title || (zh ? "未命名对话" : "Untitled conversation")}</span>
          <span className="shrink-0 text-xs text-secondary">{zh ? `${item.turn_count} 轮` : `${item.turn_count} turns`}</span>
        </label>
      ))}
      {loading ? <p role="status" className="py-3 text-sm text-secondary">{zh ? "正在读取对话…" : "Loading conversations…"}</p>
        : candidates.isError ? <div role="alert" className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
          <span>{zh ? "对话读取失败，已保留选择。" : "Could not load conversations. Your selection is kept."}</span>
          <button type="button" className={button} disabled={candidates.isFetching} onClick={() => void candidates.refetch()}>{zh ? "重试读取" : "Retry loading"}</button>
        </div> : !items.length ? <p role="status" className="py-3 text-sm text-secondary">
          {offset ? (zh ? "本页已无对话，请返回上一页。" : "This page is empty. Return to the previous page.")
            : query ? (zh ? "未找到匹配的活动对话。" : "No matching active conversations.")
              : (zh ? "暂无活动对话。" : "No active conversations.")}
        </p> : null}
    </div>
    {offset > 0 || items.length > pageSize ? <div className="flex items-center justify-between gap-2">
      <button type="button" className={button} disabled={loading || !offset} onClick={() => setOffset(offset - pageSize)}>{zh ? "上一页" : "Previous"}</button>
      <span role="status" className="text-xs text-secondary">{zh ? `第 ${offset / pageSize + 1} 页` : `Page ${offset / pageSize + 1}`}</span>
      <button type="button" className={button} disabled={loading || items.length <= pageSize} onClick={() => setOffset(offset + pageSize)}>{zh ? "下一页" : "Next"}</button>
    </div> : null}
  </fieldset>;
}
