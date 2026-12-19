"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Check, Search, UserRound } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { findArchiveAccountTargets, getArchiveAccountChoices, saveArchiveAccountChoice, type ArchiveAccountChoice } from "../lib/api";
import type { BackgroundTaskRead } from "../lib/types";
import { labels } from "../lib/feature-policy-labels";
import { archiveError } from "./archive-ui";
import { usePreferences } from "./preferences-provider";

const button = "btn-secondary min-h-11 px-3 text-sm";

export function SystemArchiveOwnership({ preview, online, busy, canRestore, onRestore, onBusyChange }: {
  preview: BackgroundTaskRead; online: boolean; busy: boolean; canRestore: boolean;
  onRestore: (revision: string, systemConfigurationChoice: "keep_target" | "merge_non_conflicting" | "adopt_features" | "adopt_features_and_skills") => Promise<void>;
  onBusyChange: (busy: boolean) => void;
}) {
  const { resolvedLocale } = usePreferences(), zh = resolvedLocale === "zh-CN", client = useQueryClient();
  const [offset, setOffset] = useState(0), [unresolvedOnly, setUnresolvedOnly] = useState(false);
  const [editing, setEditing] = useState<ArchiveAccountChoice | null>(null), [saving, setSaving] = useState(false);
  const [search, setSearch] = useState(""), [query, setQuery] = useState(""), [targetOffset, setTargetOffset] = useState(0);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [mergeSkills, setMergeSkills] = useState(false);
  const [adoptFeatures, setAdoptFeatures] = useState(false);
  const systemConfigurationChoice = adoptFeatures
    ? (mergeSkills ? "adopt_features_and_skills" : "adopt_features")
    : (mergeSkills ? "merge_non_conflicting" : "keep_target");
  const differences = preview.result.system_configuration_conflicts?.feature_changes ?? [];
  const grants = preview.result.system_configuration_conflicts?.account_overrides ?? 0;
  const format = (value: boolean | number) => typeof value === "boolean"
    ? (value ? (zh ? "开启" : "On") : (zh ? "关闭" : "Off")) : value.toLocaleString(resolvedLocale);
  const heading = useRef<HTMLHeadingElement>(null), searchInput = useRef<HTMLInputElement>(null);
  const accounts = useQuery({ queryKey: ["system-archive-accounts", preview.job_id, offset, unresolvedOnly],
    queryFn: () => getArchiveAccountChoices(preview.job_id, offset, unresolvedOnly), enabled: online, retry: false });
  const targets = useQuery({ queryKey: ["system-archive-targets", query, targetOffset],
    queryFn: () => findArchiveAccountTargets(query, targetOffset), enabled: online && !!editing, retry: false });
  const repeated = preview.result.already_restored === true;
  const skillConflicts = preview.result.system_configuration_conflicts?.system_skill_keys ?? 0;
  const archivedSystemSkills = Number(preview.result.counts?.system_skills ?? 0);
  useEffect(() => { onBusyChange(saving); }, [saving, onBusyChange]);
  useEffect(() => { if (editing) searchInput.current?.focus(); }, [editing]);
  useEffect(() => {
    if (accounts.data && offset > 0 && offset >= accounts.data.matched) setOffset(Math.max(0, Math.ceil(accounts.data.matched / 20) * 20 - 20));
  }, [accounts.data, offset]);

  function edit(row: ArchiveAccountChoice) {
    setEditing(row); setSearch(row.email ?? ""); setQuery(row.email ?? ""); setTargetOffset(0); setError(""); setNotice("");
  }
  function returnToList() { setEditing(null); requestAnimationFrame(() => heading.current?.focus()); }
  async function save(target: string | null) {
    if (!editing || !accounts.data || saving || busy) return;
    setSaving(true); setError(""); setNotice("");
    try {
      await saveArchiveAccountChoice(preview.job_id, editing.source_key, accounts.data.revision, target);
      await client.invalidateQueries({ queryKey: ["system-archive-accounts", preview.job_id] });
      setNotice(zh ? "归属选择已保存，确认恢复前不会创建或修改账户。" : "Ownership choice saved. Accounts remain unchanged until you confirm restoration.");
      returnToList();
    } catch (failure) {
      setError(archiveError(failure instanceof Error ? failure.message : "", zh));
      await client.invalidateQueries({ queryKey: ["system-archive-accounts", preview.job_id] });
    } finally { setSaving(false); }
  }
  const rowName = (row: ArchiveAccountChoice) => row.email || row.display_name || (row.role === "UNOWNED" ? (zh ? "尚未归属账户的资料" : "Materials without an owner") : (zh ? `旧账户 ${row.source_key.slice(0, 8)}` : `Legacy account ${row.source_key.slice(0, 8)}`));

  return <section className="grid min-w-0 gap-3 border-t border-ui pt-4" aria-labelledby="archive-ownership-title">
    <div><h4 id="archive-ownership-title" ref={heading} tabIndex={-1} className="text-sm font-semibold text-primary outline-none">{zh ? "确认账户归属" : "Review account ownership"}</h4><p className="mt-1 text-xs leading-5 text-secondary">{zh ? "对话、阅读状态和个人资料按账户新增。请逐一核对来源归属；再决定是否采纳系统设置。" : "Conversations, reading state and personal materials are added per account. Review each source mapping, then review system settings."}</p></div>
    {preview.result.configuration_included && !repeated ? <fieldset className="grid gap-2 rounded-lg border border-ui p-3">
      <legend className="px-1 text-sm font-medium text-primary">{zh ? "系统设置" : "System settings"}</legend>
      <p className="text-xs leading-5 text-secondary">{zh ? "默认保留当前设置。登录策略和已有账户的单独配额始终保留。" : "Current settings are kept by default. Sign-in rules and existing account quotas are preserved."}</p>
      <p className="text-xs leading-5 text-secondary">{zh
        ? `归档包含 ${archivedSystemSkills} 个系统 Skill；预检发现 ${skillConflicts} 个与目标匹配。恢复时会再次检查，目标项不会被替换。`
        : `The archive contains ${archivedSystemSkills} system Skills; preview found ${skillConflicts} matches on this instance. Matches are rechecked during restore and never replaced.`}</p>
      <label className="flex min-h-11 items-center gap-2 text-sm text-primary">
        <input type="radio" name={`system-configuration-${preview.job_id}`} value="keep_target"
          checked={!mergeSkills} disabled={busy || saving}
          onChange={() => setMergeSkills(false)} className="mt-1 accent-[var(--accent)]" />
        <span>{zh ? "不导入系统 Skill（默认）" : "Do not import system Skills (default)"}</span>
      </label>
      <label className="flex min-h-11 items-center gap-2 text-sm text-primary">
        <input type="radio" name={`system-configuration-${preview.job_id}`} value="merge_non_conflicting"
          checked={mergeSkills} disabled={busy || saving}
          onChange={() => setMergeSkills(true)} className="mt-1 accent-[var(--accent)]" />
        <span>{zh ? "只添加不冲突的系统 Skill；同名或同 Bundle 项保留目标值" : "Add only non-conflicting system Skills; keep target entries with matching keys or Bundles"}</span>
      </label>
      {differences.length > 0 ? <details className="border-t border-ui text-sm">
        <summary className="cursor-pointer py-3 text-primary">{zh ? `查看 ${differences.length} 项差异` : `Compare ${differences.length} changed settings`}</summary>
        <table className="w-full table-fixed text-left text-xs leading-5 text-secondary">
          <thead><tr><th className="w-1/2 font-medium">{zh ? "功能与默认值" : "Features & defaults"}</th><th>{zh ? "当前" : "Current"}</th><th>{zh ? "归档" : "Archive"}</th></tr></thead>
          <tbody>{differences.map(change => <tr key={change.field} className="border-t border-ui">
            <th className="break-words py-2 pr-2 font-normal">{labels.find(([key]) => key === change.field)?.[zh ? 1 : 2] ?? change.field}</th>
            <td className="break-all pr-2 tabular-nums">{format(change.current)}</td><td className="break-all text-primary tabular-nums">{format(change.incoming)}</td>
          </tr>)}</tbody>
        </table>
      </details> : null}
      {differences.length || grants ? <label className="flex min-h-11 items-center gap-2 text-sm text-primary">
        <input type="checkbox" checked={adoptFeatures} disabled={busy || saving}
          onChange={event => setAdoptFeatures(event.target.checked)} className="accent-[var(--accent)]" />
        <span>{zh ? "采用归档中的功能与默认值，并为新账户恢复单独配额" : "Use archived features and defaults, including quotas for new accounts"}</span>
      </label> : null}
    </fieldset> : null}
    {accounts.isPending ? <p role="status" className="text-sm text-secondary">{zh ? "正在读取账户归属…" : "Loading account ownership…"}</p> : null}
    {accounts.isError ? <div role="alert" className="grid gap-2 text-sm text-[var(--danger)]"><p>{zh ? "读取归属失败，请联网重试。" : "Unable to load ownership. Reconnect and retry."}</p><button type="button" className={button} disabled={!online} onClick={() => void accounts.refetch()}>{zh ? "重试读取归属" : "Retry ownership"}</button></div> : null}
    {repeated ? <p className="rounded-lg bg-subtle p-3 text-sm leading-6 text-primary">{zh ? "这份归档已有成功恢复记录。再次确认只返回原结果，不重复创建账户和资料。" : "This archive has already been restored. Confirming again returns the original result without creating accounts or materials again."}</p> : accounts.data ? <>
      <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm tabular-nums text-secondary">{zh ? `${accounts.data.total} 个来源 · ${accounts.data.unresolved} 个待确认` : `${accounts.data.total} sources · ${accounts.data.unresolved} need a choice`}</p><label className="flex min-h-11 items-center gap-2 text-sm text-primary"><input type="checkbox" disabled={saving || busy} checked={unresolvedOnly} onChange={(event) => { setUnresolvedOnly(event.target.checked); setOffset(0); returnToList(); }} className="h-4 w-4 accent-[var(--accent)]" />{zh ? "只看待确认" : "Only unresolved"}</label></div>
      {editing ? <div className="grid min-w-0 gap-3 rounded-lg bg-subtle p-3">
        <div><p className="break-words text-sm font-medium text-primary">{rowName(editing)}</p><p className="mt-1 text-xs leading-5 text-secondary">{zh ? "选择此来源资料在当前实例中归属的账户。" : "Choose the account that will own these materials in this instance."}</p></div>
        {editing.role === "USER" ? <button type="button" className={button} disabled={saving || busy || !online || !!editing.suggested_target} onClick={() => void save(null)}>{zh ? "使用此邮箱新建账户（需重设密码）" : "Create an account with this email (password reset required)"}</button> : null}
        {editing.suggested_target ? <p className="text-xs leading-5 text-secondary">{zh ? "该邮箱已存在，请明确选择资料归属，系统不会自动合并账户。" : "This email already exists. Choose ownership explicitly; accounts are never automatically merged."}</p> : null}
        <form className="flex items-end gap-2" onSubmit={(event) => { event.preventDefault(); setQuery(search.trim()); setTargetOffset(0); }}><label className="grid min-w-0 flex-1 gap-1 text-xs text-secondary">{zh ? "搜索目标账户" : "Search target accounts"}<input ref={searchInput} value={search} onChange={(event) => setSearch(event.target.value)} maxLength={200} className="input-base min-h-11 w-full px-3 text-sm" /></label><button type="submit" className={button} disabled={saving || !online}><Search aria-hidden="true" className="mr-1 inline h-4 w-4" />{zh ? "搜索" : "Search"}</button></form>
        {targets.isPending ? <p role="status" className="text-sm text-secondary">{zh ? "正在读取账户…" : "Loading accounts…"}</p> : targets.isError ? <button type="button" disabled={!online} className={button} onClick={() => void targets.refetch()}>{zh ? "读取失败，重试" : "Loading failed. Retry"}</button> : targets.data?.items.length ? <div className="divide-y divide-[var(--border)] border-y border-ui">{targets.data.items.map((target) => <button type="button" key={target.id} disabled={saving || busy || !online} onClick={() => void save(target.id)} className="flex min-h-14 w-full items-center gap-3 py-3 text-left hover:bg-surface"><UserRound aria-hidden="true" className="h-4 w-4 shrink-0 text-secondary" /><span className="min-w-0 flex-1 break-words text-sm text-primary">{target.email || target.display_name}<span className="mt-1 block text-xs text-secondary">{target.role === "ADMIN" ? "Root Admin" : (zh ? "普通账户" : "User account")}</span></span><span className="text-sm text-accent">{zh ? "选择" : "Choose"}</span></button>)}</div> : <p className="text-sm text-secondary">{zh ? "没有匹配账户，试试其他邮箱或名称。" : "No matching accounts. Try another email or name."}</p>}
        {targets.data && targets.data.total > 20 ? <div className="flex items-center justify-between gap-2"><button type="button" className={button} disabled={targetOffset === 0 || saving} onClick={() => setTargetOffset(targetOffset - 20)}>{zh ? "上一页账户" : "Previous accounts"}</button><button type="button" className={button} disabled={targetOffset + 20 >= targets.data.total || saving} onClick={() => setTargetOffset(targetOffset + 20)}>{zh ? "下一页账户" : "Next accounts"}</button></div> : null}
        <button type="button" disabled={saving} className="btn-ghost min-h-11 px-3 text-sm" onClick={returnToList}>{zh ? "返回归属清单" : "Back to ownership list"}</button>
      </div> : <>
        <div data-testid="system-archive-ownership-list" className="divide-y divide-[var(--border)] border-y border-ui">{accounts.data.items.map((row) => <div key={row.source_key} className="grid min-w-0 gap-2 py-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto] sm:items-center sm:gap-3">
          <div className="min-w-0"><p className="break-words text-sm text-primary">{rowName(row)}</p><p className="mt-1 text-xs text-secondary">{row.role === "ADMIN" ? "Root Admin" : row.role === "USER" ? (zh ? "归档中的账户" : "Archived account") : (zh ? "旧版归档来源" : "Earlier archive source")}</p></div><ArrowRight aria-hidden="true" className="hidden h-4 w-4 text-secondary sm:block" />
          <div className="min-w-0 break-words text-sm text-secondary">{row.decision === "ROOT" ? (zh ? "当前 Root Admin · 凭据保留" : "Current Root Admin · credentials retained") : row.decision === "NEW" ? <>{zh ? "新建账户" : "Create account"}<span className="mt-1 block text-xs">{zh ? "首次登录前需重设密码" : "Password reset before first login"}</span></> : row.decision === "EXISTING" && row.target ? <>{row.target.email || row.target.display_name}<span className="mt-1 block text-xs">{zh ? "使用已有账户" : "Use existing account"}</span></> : <span className="text-[var(--warning)]">{zh ? "请选择归属账户" : "Choose an owner"}</span>}</div>
          {row.decision === "ROOT" ? <Check aria-label={zh ? "已确认" : "Confirmed"} className="h-4 w-4 text-accent" /> : <button type="button" disabled={busy || saving || !online} className={button} onClick={() => edit(row)}>{row.decision === "UNSET" || !row.target && row.decision === "EXISTING" ? (zh ? "选择账户" : "Choose account") : (zh ? "更改归属" : "Change owner")}</button>}
        </div>)}</div>
        {!accounts.data.items.length ? <p className="text-sm text-secondary">{unresolvedOnly ? (zh ? "所有来源均已确认。" : "All sources have an ownership choice.") : (zh ? "这份归档没有需要映射的账户。" : "This archive has no accounts to map.")}</p> : null}
        {accounts.data.matched > 20 ? <div className="flex flex-wrap items-center justify-between gap-2"><button type="button" className={button} disabled={offset === 0 || saving || !online} onClick={() => setOffset(offset - 20)}>{zh ? "上一页来源" : "Previous sources"}</button><span className="text-xs tabular-nums text-secondary">{offset + 1}–{Math.min(offset + 20, accounts.data.matched)} / {accounts.data.matched}</span><button type="button" className={button} disabled={offset + 20 >= accounts.data.matched || saving || !online} onClick={() => setOffset(offset + 20)}>{zh ? "下一页来源" : "Next sources"}</button></div> : null}
      </>}
    </> : null}
    {error ? <p role="alert" className="break-words text-sm text-[var(--danger)]">{error}</p> : null}
    {notice ? <p role="status" className="text-sm text-accent">{notice}</p> : null}
    {!editing ? <div data-testid="system-archive-ownership-actions" className="grid gap-2 border-t border-ui pt-3"><p className="text-xs leading-5 text-secondary">{zh ? "归属选择自动保存。确认后只新增资料；目标内容和全局策略不被静默覆盖。重复提交同一归档不会重复创建。" : "Ownership choices save automatically. Restore adds material without silently replacing target content or global policies. Repeating the same archive creates no duplicates."}</p><button type="button" className="btn-primary min-h-11 px-4 text-sm" disabled={busy || saving || !online || accounts.isError || accounts.isFetching || !accounts.data || (!repeated && (!canRestore || accounts.data.unresolved > 0))} onClick={() => { setError(""); void onRestore(accounts.data!.revision, systemConfigurationChoice); }}>{busy ? (zh ? "正在提交恢复…" : "Submitting restore…") : repeated ? (zh ? "查看已有恢复结果" : "Retrieve previous restore result") : (zh ? "确认恢复系统归档" : "Restore system archive")}</button></div> : null}
  </section>;
}
