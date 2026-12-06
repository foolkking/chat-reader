"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState, useLayoutEffect, useRef } from "react";
import { adminApi, AdminRequestError, type FeaturePolicy, type FeaturePolicyPatch } from "../lib/admin-client";
import { ACCOUNT_CAPABILITIES_CHANGED_EVENT } from "../lib/auth-client";
import { authenticationGeneration } from "../lib/offline-access";
import { usePreferences } from "./preferences-provider";

import { quotaFields, quotaGroups } from "../lib/quota-fields";
import { AccountQuotaSettings } from "./admin-account-quotas";

const fields = [
  ["allow_share_links", "允许创建分享链接", "Allow new share links"],
  ["allow_public_share", "允许公开分享", "Allow public sharing"],
  ["allow_share_password", "允许分享密码", "Allow share passwords"],
  ["allow_user_skills", "允许用户 Skill", "Allow user Skills"],
  ["allow_skill_import", "允许导入 Skill", "Allow Skill import"],
  ["allow_user_import", "允许用户导入", "Allow user import"],
] as const;
const labels = [...fields, ...quotaFields.map(([_,k,cn,en])=>[k,cn,en] as const),
  ["maximum_import_size_mb", "单文件导入上限（MiB）", "Import limit per file (MiB)"],
  ["maximum_merge_message_count", "合并消息上限", "Merge message limit"],
  ["export_retention_minutes", "保留时间（分钟）", "Keep for (minutes)"],
  ["export_release_on_close", "关闭导出面板后提前清理", "Release when the export panel closes"],
] as const;
function changedPolicy(value: FeaturePolicy | null, base: FeaturePolicy | null): FeaturePolicyPatch {
  if (!value || !base) return {};
  return Object.fromEntries(labels.filter(([key]) => value[key] !== base[key]).map(([key]) => [key, value[key]]));
}

export function AdminFeaturesPanel({ onDirtyChange }: { onDirtyChange?: (dirty: boolean) => void }) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const client = useQueryClient();
  const [policy, setPolicy] = useState<FeaturePolicy | null>(null);
  const [saved, setSaved] = useState<FeaturePolicy | null>(null);
  const [busy, setBusy] = useState<"read" | "save" | null>(null);
  const [error, setError] = useState<"load" | "conflict" | "unknown" | "read" | "invalid" | "access" | null>(null);
  const [recovery, setRecovery] = useState<"review" | "check" | null>(null);
  const [comparison, setComparison] = useState<string[]>([]);
  const [notice, setNotice] = useState<"saved" | "matches" | "server" | "" >("");
  const request = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const generation = useRef(authenticationGeneration());
  const feedback = useRef<HTMLDivElement>(null);
  const active = useCallback(() => mounted.current && generation.current === authenticationGeneration(), []);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; request.current?.abort(); }; }, []);
  const [accountDirty,setAccountDirty]=useState(false);
  const dirty = Object.keys(changedPolicy(policy, saved)).length > 0;
  useLayoutEffect(() => { onDirtyChange?.(dirty || accountDirty); }, [dirty, accountDirty, onDirtyChange]);
  useLayoutEffect(() => { if (error || comparison.length || notice) feedback.current?.focus(); }, [error, comparison, notice]);
  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController(); request.current = controller;
    setBusy("read"); setError(null);
    try {
      const value = await adminApi.features(controller.signal);
      if (active() && !controller.signal.aborted) { setPolicy(value); setSaved(value); }
    } catch { if (active() && !controller.signal.aborted) setError("load"); }
    finally { if (active() && request.current === controller) { setBusy(null); request.current = null; } }
  }, [active]);
  useEffect(() => { void load(); }, [load]);

  const announcePolicy = () => {
    void client.invalidateQueries({ queryKey: ["account-capabilities"] });
    void client.invalidateQueries({ queryKey: ["capabilities"] });
    window.dispatchEvent(new Event(ACCOUNT_CAPABILITIES_CHANGED_EVENT));
  };
  const readLatest = async () => {
    if (request.current || !recovery || !policy || !saved) return;
    const patch = changedPolicy(policy, saved);
    const controller = new AbortController(); request.current = controller;
    setBusy("read"); setError(null);
    try {
      const value = await adminApi.features(controller.signal);
      if (!active() || controller.signal.aborted) return;
      const matches = Object.entries(patch).every(([key, val]) => value[key as keyof FeaturePolicyPatch] === val);
      setComparison(matches ? [] : labels.filter(([key]) => key in patch || saved[key] !== value[key]).map(([key]) => key));
      setSaved(value); setPolicy(matches ? value : { ...value, ...patch });
      setRecovery(null); setNotice(matches ? "matches" : "");
      announcePolicy();
    } catch (cause) {
      if (!active() || controller.signal.aborted) return;
      if (cause instanceof AdminRequestError && [401, 403, 404].includes(cause.status)) {
        setPolicy(null); setSaved(null); setRecovery(null); setComparison([]); setError("access");
      } else setError("read");
    } finally { if (active() && request.current === controller) { setBusy(null); request.current = null; } }
  };
  const save = async () => {
    if (!policy || !saved || !dirty || recovery || request.current) return;
    const controller = new AbortController(); request.current = controller;
    setBusy("save"); setError(null); setNotice(""); setComparison([]);
    try {
      const value = await adminApi.saveFeatures({ ...changedPolicy(policy, saved), base_revision: saved.revision }, controller.signal);
      if (!active() || controller.signal.aborted) return;
      setSaved(value); setPolicy(value); setNotice("saved"); announcePolicy();
    } catch (cause) {
      if (!active() || controller.signal.aborted) return;
      if (cause instanceof AdminRequestError && cause.status === 409) { setRecovery("review"); setError("conflict"); }
      else if (cause instanceof AdminRequestError && [401, 403, 404].includes(cause.status)) {
        setPolicy(null); setSaved(null); setError("access");
      } else if (cause instanceof AdminRequestError && cause.status === 422) setError("invalid");
      else { setRecovery("check"); setError("unknown"); }
    } finally { if (active() && request.current === controller) { setBusy(null); request.current = null; } }
  };
  const errorCopy = {
    load: zh ? "无法读取功能策略，请重试。" : "Unable to load feature policy. Retry.",
    conflict: zh ? "策略已在其他窗口更改。输入已保留，请读取最新策略后再保存。" : "Policy changed in another window. Your input is preserved. Read the latest policy before saving.",
    unknown: zh ? "尚未确认保存结果。输入已保留，请先检查当前策略。" : "Save is not confirmed. Your input is preserved. Check the current policy first.",
    read: zh ? "读取失败，输入已保留。请重试，尚未再次提交。" : "Read failed. Your input is preserved. Retry; no changes were resubmitted.",
    invalid: zh ? "设置未被接受，请检查输入后再保存。" : "Settings were not accepted. Check your input before saving.",
    access: zh ? "当前账户无法管理功能策略。" : "This account cannot manage feature policy.",
  };
  const display = (value: boolean | number | undefined) => typeof value === "boolean" ? (value ? (zh ? "允许" : "On") : (zh ? "关闭" : "Off")) : String(value);
  const valid = policy && Number.isInteger(policy.maximum_import_size_mb) && policy.maximum_import_size_mb >= 0 && policy.maximum_import_size_mb <= 2147483647 && Number.isInteger(policy.maximum_merge_message_count) && (policy.maximum_merge_message_count === 0 || policy.maximum_merge_message_count >= 2) && policy.maximum_merge_message_count <= 2147483647 && quotaFields.every(([,k,,,lo,hi]) => policy[k] == null || (Number.isInteger(policy[k]) && policy[k]! >= lo && policy[k]! <= hi)) && Number.isInteger(policy.export_retention_minutes) && policy.export_retention_minutes >= 1 && policy.export_retention_minutes <= 60;
  return <section className="space-y-4" aria-label={zh ? "功能与默认值" : "Features & defaults"}>

    {!policy && busy ? <p role="status">{zh ? "正在读取…" : "Loading…"}</p> : null}
    {policy ? <fieldset disabled={Boolean(busy || recovery)} className="space-y-4">
      {fields.map(([key, cn, en]) => <label key={key} className="flex min-h-11 items-center justify-between gap-3 border-b border-ui py-2 text-sm text-primary"><span>{zh ? cn : en}</span><input type="checkbox" checked={policy[key]} onChange={(event) => { setNotice(""); setPolicy({ ...policy, [key]: event.target.checked }); }} /></label>)}
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="text-sm text-secondary">{zh ? "普通导入单文件（MiB，0 为不限）" : "Ordinary import per file (MiB; 0 for no product quota)"}<input type="number" min={0} max={2147483647} value={policy.maximum_import_size_mb} onChange={(event) => { setNotice(""); setPolicy({ ...policy, maximum_import_size_mb: Number(event.target.value) }); }} className="input-base mt-2 min-h-11 w-full px-3 text-base" /></label>
        <label className="text-sm text-secondary">{zh ? "合并消息上限（0 为不限）" : "Merge message limit (0 for no limit)"}<input type="number" min={0} max={2147483647} value={policy.maximum_merge_message_count} onChange={(event) => { setNotice(""); setPolicy({ ...policy, maximum_merge_message_count: Number(event.target.value) }); }} className="input-base mt-2 min-h-11 w-full px-3 text-base" /></label>

      </div>
      {quotaGroups.map(group => <details key={group.id} open={group.open} className="border-t border-ui">
        <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium text-primary">{zh ? group.zh : group.en}</summary>
        <div className="grid gap-4 pb-4 sm:grid-cols-2">
          {group.keys.map(name => quotaFields.find(([key]) => key === name)!).map(([,k,cn,en,lo,hi]) => policy[k] === undefined ? null : <label key={k} className="min-w-0 text-sm text-secondary">{zh ? cn : en}
            <span className="ml-1 text-xs">{lo > 0 ? (zh ? `最小 ${lo}` : `Min ${lo}`) : lo < 0 ? (zh ? "−1 跟随单文件；0 为不限" : "−1 inherits per-file; 0 = unlimited") : (zh ? "0 为不限" : "0 = unlimited")}</span>
            <input type="number" min={lo} max={hi} step={1} value={policy[k]} onChange={e => {setNotice("");setPolicy({...policy,[k]:Number(e.target.value)})}} className="input-base mt-2 min-h-11 w-full px-3 text-base" />
          </label>)}
        </div>
      </details>)}
      {policy.deployment_bounds?<details className="text-xs text-secondary"><summary className="min-h-11 cursor-pointer content-center">{zh?"额度取值与服务器边界":"Quota values and server boundaries"}</summary>
        <p>{zh?"标有“0 为不限”的额度可取消；解析预算及授权时效需为正数。单文件与批次总量独立生效。账户留空继承系统值，可单独提高、降低或设为不限。追加和插件上传的 −1 跟随普通单文件额度。授权天数用于新配对，已有设备在账户中调整。实际空间、内存及格式安全校验仍会执行。":"Quotas marked “0 = unlimited” can be removed; parser budgets and grant lifetime require a positive value. Per-file and batch limits are independent. Blank account overrides inherit; accounts can have higher, lower or unlimited quotas. −1 follows the ordinary per-file quota. Grant days apply to new pairings. Actual storage, memory and format safety checks remain active."}</p>
        <p>{zh?"磁盘余量、内存、归档解压安全和单份 multipart 请求的解析预算不能由账户配额关闭。":"Quotas do not disable disk, memory, archive safety or multipart parser safeguards."}</p></details>:null}
      <div className="space-y-3 border-t border-ui pt-4">
        <h3 className="text-sm font-medium text-primary">{zh ? "临时导出文件" : "Temporary exports"}</h3>
        <label className="flex min-h-11 flex-wrap items-center justify-between gap-3 text-sm text-secondary">
          <span>{zh ? "保留时间（分钟，1–60）" : "Keep for (minutes, 1–60)"}</span>
          <input type="number" min={1} max={60} step={1} value={policy.export_retention_minutes} onChange={(event) => { setNotice(""); setPolicy({ ...policy, export_retention_minutes: Number(event.target.value) }); }} className="input-base min-h-11 w-24 px-3 text-base" />
        </label>
        <label className="flex min-h-11 items-center justify-between gap-3 text-sm text-primary">
          <span>{zh ? "关闭导出面板后提前清理" : "Release when the export panel closes"}</span>
          <input type="checkbox" checked={policy.export_release_on_close} onChange={(event) => { setNotice(""); setPolicy({ ...policy, export_release_on_close: event.target.checked }); }} />
        </label>
        <p className="text-xs leading-5 text-secondary">{zh ? "适用于新生成的文件；正在下载的文件会保留到传输结束。" : "Applies to new exports. Downloads already in progress can finish."}</p>
      </div>
      {!valid ? <p role="alert" className="text-sm text-[var(--danger)]">{zh ? "请输入范围内的整数。" : "Enter whole numbers within the stated ranges."}</p> : null}
    </fieldset> : null}
    <div ref={feedback} tabIndex={-1} className="space-y-3 outline-none">
      {error ? <p role="alert" className="text-sm text-[var(--danger)]">{errorCopy[error]}</p> : null}
      {error === "load" ? <button type="button" disabled={Boolean(busy)} onClick={() => void load()} className="btn-secondary min-h-11 px-4 text-sm">{zh ? "重试" : "Retry"}</button> : null}
      {recovery ? <button type="button" disabled={Boolean(busy)} onClick={() => void readLatest()} className="btn-secondary min-h-11 px-4 text-sm">{busy === "read" ? (zh ? "正在读取…" : "Loading…") : recovery === "check" ? (zh ? "检查保存结果" : "Check save result") : (zh ? "读取最新策略" : "Read latest policy")}</button> : null}
      {comparison.length && policy && saved ? <section aria-label={zh ? "比较功能策略" : "Compare feature policy"} className="space-y-3 border-t border-ui pt-3 text-sm">
        <p className="text-primary">{zh ? "已读取最新策略；仅保留本次修改，确认后再保存。" : "Latest policy loaded. Only your edits are retained; review them before saving."}</p>
        <dl>{labels.filter(([key]) => comparison.includes(key)).map(([key, cn, en]) => <div key={key} className="space-y-1 border-b border-ui py-2">
          <dt className="text-primary">{zh ? cn : en}</dt>
          <dd className="flex flex-wrap gap-x-5 gap-y-1 text-secondary"><span>{zh ? "服务器：" : "Server: "}{display(saved[key])}</span><span>{zh ? "待保存：" : "Pending: "}{display(policy[key])}</span></dd>
        </div>)}</dl>
      </section> : null}
      {notice ? <p role="status" className="text-sm text-primary">{notice === "saved" ? (zh ? "功能策略已保存。" : "Feature policy saved.") : notice === "matches" ? (zh ? "当前策略与本次提交一致。" : "Current policy matches your submitted changes.") : (zh ? "已使用读取到的服务器策略。" : "Using the server policy you just read.")}</p> : null}
      {policy ? <div className="flex flex-wrap gap-2">
        <button type="button" disabled={!dirty || !valid || Boolean(busy || recovery)} onClick={() => void save()} className="btn-primary min-h-11 px-4 text-sm">{busy === "save" ? (zh ? "保存中…" : "Saving…") : (zh ? "保存功能策略" : "Save feature policy")}</button>
        {comparison.length && saved ? <button type="button" disabled={Boolean(busy)} className="btn-secondary min-h-11 px-4 text-sm" onClick={() => { setPolicy(saved); setComparison([]); setNotice("server"); setError(null); }}>{zh ? "使用服务器策略" : "Use server policy"}</button> : null}
      </div> : null}
    </div>
    {policy?.deployment_bounds?<AccountQuotaSettings zh={zh} onDirtyChange={setAccountDirty}/>:null}
  </section>;
}
