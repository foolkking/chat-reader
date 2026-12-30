"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState, useLayoutEffect, useRef } from "react";
import { adminApi, AdminRequestError, type FeaturePolicy, type FeaturePolicyPatch } from "../lib/admin-client";
import { ACCOUNT_CAPABILITIES_CHANGED_EVENT } from "../lib/auth-client";
import { authenticationGeneration } from "../lib/offline-access";
import { usePreferences } from "./preferences-provider";

import { StorageLimit } from "./account-storage";
import { useInteractionDialog } from "./interaction-dialog-provider";
import { visibleQuotaGroups, archiveProductQuotas, quotaFields, quotaGroups, type QuotaInstanceName, type QuotaName } from "../lib/quota-fields";
import { AccountQuotaSettings } from "./admin-account-quotas";

import { fields, labels } from "../lib/feature-policy-labels";

const capacityQuotas = new Set<QuotaName>(visibleQuotaGroups(true).flatMap(group => group.keys));
const hiddenInCapacity = new Set<string>([
  "maximum_import_size_mb",
  ...quotaFields.filter(([name]) => !capacityQuotas.has(name)).map(([, key]) => key),
]);
// Match the opt-in defaults for new installations. Never include format
// safeguards, device grants, account overrides or the host concurrency cap.
const conversationLimits: readonly QuotaName[] = [
  "message_edit_chars", "content_request_mb", "batch_action_count", "share_selected_count",
  "annotation_chars", "notebook_blocks", "notebook_block_chars",
];
const conversationLimitFields = [
  "maximum_merge_message_count",
  ...quotaFields.filter(([name]) => conversationLimits.includes(name)).map(([, key]) => key),
] as const;

type IntegerField = QuotaInstanceName | "maximum_import_size_mb" | "maximum_merge_message_count" | "export_retention_minutes";
type PolicyDraft = {
  [Key in keyof FeaturePolicy]: Key extends IntegerField ? FeaturePolicy[Key] | string : FeaturePolicy[Key];
};

// Keep the input string while editing so empty and unfinished signed values
// survive until the save-time range check.
function normalizeIntegerDraft(value: string) {
  return value.replace(/^−/, "-");
}

function integerValue(value: string | number | undefined) {
  if (typeof value !== "string") return value ?? NaN;
  const normalized = normalizeIntegerDraft(value);
  return /^(?:-1|\d+)$/.test(normalized) ? Number(normalized) : NaN;
}

function inRange(value: string | number | undefined, min: number, max: number) {
  const number = integerValue(value);
  return Number.isSafeInteger(number) && number >= min && number <= max;
}

function inactiveField(value: PolicyDraft, key: string) {
  return value.storage_quota_enabled ? hiddenInCapacity.has(key) : key === "maximum_storage_bytes";
}

function policyEdits(value: PolicyDraft | null, base: FeaturePolicy | null) {
  const patch: FeaturePolicyPatch = {};
  const inactive: Partial<PolicyDraft> = {};
  if (value && base) for (const [key] of labels) {
    const raw = value[key];
    const next = typeof raw === "string" ? integerValue(raw) : raw;
    if (next === base[key]) continue;
    // Keep unfinished strings out of the request and intact across a failed save.
    if (inactiveField(value, key)) Object.assign(inactive, { [key]: raw });
    else Object.assign(patch, { [key]: next });
  }
  return { patch, inactive };
}

function validPolicy(policy: PolicyDraft) {
  return (policy.storage_quota_enabled
    ? inRange(policy.maximum_storage_bytes ?? NaN, 0, Number.MAX_SAFE_INTEGER)
    : inRange(policy.maximum_import_size_mb, 0, 2147483647))
    && inRange(policy.maximum_merge_message_count, 0, 2147483647)
    && inRange(policy.export_retention_minutes, 1, 60)
    && quotaFields.every(([, key,,, lo, hi]) =>
      (policy.storage_quota_enabled && hiddenInCapacity.has(key))
      || policy[key] == null || inRange(policy[key], lo, hi));
}

export function AdminFeaturesPanel({ onDirtyChange }: { onDirtyChange?: (dirty: boolean) => void }) {
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const client = useQueryClient();
  const { confirm } = useInteractionDialog();
  const [policy, setPolicy] = useState<PolicyDraft | null>(null);
  const [saved, setSaved] = useState<FeaturePolicy | null>(null);
  const [busy, setBusy] = useState<"read" | "save" | null>(null);
  const [error, setError] = useState<"load" | "conflict" | "unknown" | "read" | "invalid" | "access" | null>(null);
  const [recovery, setRecovery] = useState<"review" | "check" | null>(null);
  const [comparison, setComparison] = useState<string[]>([]);
  const [notice, setNotice] = useState<"saved" | "matches" | "server" | "" >("");
  const [expandedQuotaGroups, setExpandedQuotaGroups] = useState<Record<string, boolean>>({});
  const request = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  const generation = useRef(authenticationGeneration());
  const feedback = useRef<HTMLDivElement>(null);
  const active = useCallback(() => mounted.current && generation.current === authenticationGeneration(), []);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; request.current?.abort(); }; }, []);
  const [accountDirty,setAccountDirty]=useState(false);
  const { patch, inactive: inactiveDraft } = policyEdits(policy, saved);
  const dirty = Object.keys(patch).length > 0;
  const inactiveLabels = labels.filter(([key]) => key in inactiveDraft).map(([, cn, en]) => zh ? cn : en);
  const unsaved = dirty || accountDirty || inactiveLabels.length > 0;
  const activeLimits = conversationLimitFields.filter(key => integerValue(policy?.[key]) > 0).length;
  useLayoutEffect(() => { onDirtyChange?.(unsaved); }, [unsaved, onDirtyChange]);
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
    const controller = new AbortController(); request.current = controller;
    setBusy("read"); setError(null);
    try {
      const value = await adminApi.features(controller.signal);
      if (!active() || controller.signal.aborted) return;
      const matches = Object.entries(patch).every(([key, val]) => value[key as keyof FeaturePolicyPatch] === val);
      // A concurrent mode change can hide the very field we tried to save.
      // Keep it in the comparison without switching the server mode back.
      setComparison(matches ? [] : labels.filter(([key]) =>
        key in patch || key in inactiveDraft || (!inactiveField(value, key) && saved[key] !== value[key]),
      ).map(([key]) => key));
      setSaved(value); setPolicy(matches ? value : { ...value, ...inactiveDraft, ...patch });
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
    if (!policy || !saved || !dirty || !validPolicy(policy) || recovery || request.current || accountDirty) return;
    const overrides = saved.transfer_override_accounts ?? 0;
    const impact = overrides > 0 ? (zh ? `其中 ${overrides} 个账户有单独设置。` : ` ${overrides} accounts have individual transfer limits.`) : "";
    const switching = policy.storage_quota_enabled !== saved.storage_quota_enabled;
    const inactiveWarning = inactiveLabels.length === 0 ? "" : zh
      ? `将放弃未保存的${inactiveLabels.join("、")}。可取消并切回原模式检查。`
      : ` Unsaved changes to ${inactiveLabels.join(", ")} will be discarded. Cancel and switch back to review them.`;
    const retained = activeLimits && policy.storage_quota_enabled
      ? (zh ? `仍有 ${activeLimits} 项对话操作上限生效。` : ` ${activeLimits} conversation limits remain active.`) : "";
    if ((switching || inactiveWarning) && !(await confirm({
      title: !switching ? (zh ? "仅保存当前模式的调整？" : "Save only this mode’s changes?")
        : policy.storage_quota_enabled ? (zh ? "改用账户存储上限？" : "Switch to account storage?") : (zh ? "恢复原来的分项限制？" : "Restore individual limits?"),
      description: (!switching ? "" : (policy.storage_quota_enabled
        ? (zh ? "已保存的导入、附件和导出分项限制及账户特例会停用并保留。超额账户仍可阅读、导出和清理。" : "Saved transfer limits and their overrides are retained but inactive. Reading, export and cleanup stay available.")
        : (zh ? "账户存储上限将停用，原有的分项设置及账户特例会重新生效。不会删除内容。" : "The previous limits and overrides will take effect again. No data will be removed.")) + impact + retained) + inactiveWarning,
      confirmLabel: switching ? (zh ? "确认切换" : "Switch policy") : (zh ? "确认保存" : "Save changes"),
    }))) return;
    if (!active() || request.current) return;
    const controller = new AbortController(); request.current = controller;
    setBusy("save"); setError(null); setNotice(""); setComparison([]);
    try {
      const value = await adminApi.saveFeatures({ ...patch, base_revision: saved.revision }, controller.signal);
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
  const display = (value: boolean | number | string | undefined) => typeof value === "boolean" ? (value ? (zh ? "允许" : "On") : (zh ? "关闭" : "Off")) : String(value);
  const valid = policy && validPolicy(policy);
  const integerInput = (key: IntegerField, min: number, max: number, className = "input-base mt-2 min-h-11 w-full px-3 text-base") => {
    if (!policy || policy[key] == null) return null;
    const invalid = !inRange(policy[key], min, max);
    const edit = (value: string) => {
      setNotice("");
      setPolicy(previous => previous ? { ...previous, [key]: normalizeIntegerDraft(value) } : previous);
    };
    const parsed = integerValue(policy[key]);
    return <>
      <input type="text" inputMode={min < 0 ? "decimal" : "numeric"} role="spinbutton"
        min={min} max={max} step={1} aria-valuemin={min} aria-valuemax={max}
        aria-valuenow={Number.isSafeInteger(parsed) ? parsed : undefined} required className={className}
        value={String(policy[key])} aria-invalid={invalid} aria-describedby={invalid ? `invalid-${key}` : undefined}
        onChange={event => edit(event.target.value)}
        onPaste={event => {
          const text = event.clipboardData.getData("text");
          const normalized = normalizeIntegerDraft(text.trim());
          if (normalized === text && /^-?\d*$/.test(normalized)) return;
          event.preventDefault();
          edit(/^-?\d*$/.test(normalized) ? normalized : "");
        }} />
      {invalid && <span id={`invalid-${key}`} className="text-xs text-[var(--danger)]">
        {zh ? `请输入 ${min} 到 ${max} 之间的整数。` : `Enter an integer from ${min} to ${max}.`}
      </span>}
    </>;
  };
  const quotaInput = (name: QuotaName) => {
    const [, key, cn, en, lo, hi] = quotaFields.find(([id]) => name === id)!;
    if (policy?.[key] == null) return null;
    if (name === "background_tasks") return (
      <label key={key} className="flex min-w-0 flex-col gap-2 text-sm text-secondary">
        {zh ? "全站同时运行的后台任务" : "Concurrent background tasks across the site"}
        <select className="input-base min-h-11 w-full px-3 text-base" value={policy[key]}
          onChange={event => { setNotice(""); setPolicy({ ...policy, [key]: Number(event.target.value) }); }}>
          <option value={0}>{zh ? "自动（最多 2 个）" : "Automatic (up to 2)"}</option>
          <option value={1}>{zh ? "1 个，依次处理" : "1 at a time"}</option>
          <option value={2}>{zh ? "最多 2 个" : "Up to 2"}</option>
        </select>
        <span className="text-xs leading-5">{zh ? "内存不足或任务互相影响时自动排队，空闲后继续。" : "Tasks queue automatically when memory is low or operations conflict."}</span>
      </label>
    );
    const hint = lo > 0 ? (zh ? `最小 ${lo}` : `Min ${lo}`) : lo < 0
      ? (zh ? "−1 跟随单文件；0 为不限" : "−1 inherits per-file; 0 = unlimited")
      : (zh ? "0 为不限" : "0 = unlimited");
    return <label key={key} className="flex min-w-0 flex-col justify-between text-sm text-secondary">
      <span>{zh ? cn : en} <span className="text-xs">{hint}</span></span>
      {integerInput(key, lo, hi)}
    </label>;
  };
  const archiveFields = archiveProductQuotas.map(name => `maximum_${name}` as const).filter(k => policy?.[k] != null);
  const activeArchiveQuotaCount = archiveFields.filter(key => integerValue(policy?.[key]) > 0).length;
  const operationFields = conversationLimitFields.filter(key => policy?.[key] != null);
  const invalidOperations = operationFields.some(key => !inRange(policy?.[key], 0, 2147483647));
  const mergeInput = <label className="min-w-0 text-sm text-secondary">{zh ? "合并消息上限（0 为不限）" : "Merge message limit (0 for no limit)"}{integerInput("maximum_merge_message_count", 0, 2147483647)}</label>;
  const groups = visibleQuotaGroups(Boolean(policy?.storage_quota_enabled))
    .filter(group => group.id !== "upload" && group.id !== "background")
    .map(group => policy?.storage_quota_enabled
      ? { ...group, keys: group.keys.filter(name => !conversationLimits.includes(name)) }
      : group);
  function setGroupLimits(keys: readonly IntegerField[], restore: boolean) {
    if (!policy || !saved) return;
    const patch = Object.fromEntries(keys.map(key => [key, restore ? saved[key] : 0]));
    setNotice(""); setPolicy({ ...policy, ...patch });
  }
  return <section className="space-y-4" aria-label={zh ? "功能与默认值" : "Features & defaults"}>

    {!policy && busy ? <p role="status">{zh ? "正在读取…" : "Loading…"}</p> : null}
    {policy ? <fieldset disabled={Boolean(busy || recovery)} className="min-w-0 space-y-4">
      {policy.storage_quota_enabled !== undefined && <div className="space-y-3">
        <label className="flex min-h-11 flex-wrap items-center justify-between gap-2 text-sm font-medium">
          {zh ? "容量管理" : "Storage policy"}
          <select className="input-base min-h-11 max-w-full px-3" disabled={accountDirty} value={policy.storage_quota_enabled ? "storage" : "legacy"}
            onChange={e => { setNotice(""); setPolicy({ ...policy, storage_quota_enabled: e.target.value === "storage" }); }}>
            <option value="legacy">{zh ? "沿用分项限制" : "Individual limits"}</option>
            <option value="storage">{zh ? "按账户存储" : "Account storage"}</option>
          </select>
        </label>
        {policy.storage_quota_enabled && <>
          <StorageLimit value={policy.maximum_storage_bytes ?? 0} onChange={value => { setNotice(""); setPolicy({ ...policy, maximum_storage_bytes: value ?? 0 }); }} zh={zh} />
          <p className="text-xs leading-5 text-secondary">{zh ? "按正文、历史版本和去重附件等实际保存内容计量。调低上限不会删除已有内容。" : "Counts saved text, history and unique files. Lowering the limit never deletes data."}</p>
        </>}
        {inactiveLabels.length > 0 && <p className="text-sm text-secondary">
          {zh ? `当前模式不保存以下修改，切回可继续编辑。${inactiveLabels.join("、")}` : `Switch back to edit unsaved fields excluded from this mode. ${inactiveLabels.join(", ")}`}
        </p>}
      </div>}
      {quotaInput("background_tasks")}
      {policy.storage_quota_enabled && <details className="border-y border-ui">
        <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium text-primary">
          {zh ? "对话操作上限" : "Conversation limits"}
          <span className={`ml-2 text-xs font-normal ${invalidOperations ? "text-[var(--danger)]" : "text-secondary"}`}>
            {invalidOperations ? (zh ? "请检查输入" : "Check entries")
              : activeLimits ? (zh ? `${activeLimits} 项已设上限` : `${activeLimits} active`)
              : (zh ? "不限" : "Unlimited")}
          </span>
        </summary>
        <p className="text-xs leading-5 text-secondary">
          {zh ? "这些上限独立于账户容量。设为不限只调整全站默认值，保留账户特例和格式安全检查。"
            : "These limits apply separately from account storage. Removing them changes only site defaults. Account overrides and format safeguards stay in place."}
        </p>
        <div className="my-3 flex flex-wrap items-center gap-3">
          <button type="button" className="btn-secondary min-h-11 px-3 text-sm" disabled={!activeLimits && !invalidOperations}
            onClick={() => setGroupLimits(operationFields, false)}>{zh ? "全部设为不限" : "Set all to unlimited"}</button>
          {operationFields.some(key => integerValue(policy[key]) !== saved?.[key]) && <button type="button"
            className="min-h-11 text-sm text-primary underline" onClick={() => setGroupLimits(operationFields, true)}>
            {zh ? "恢复已保存值" : "Restore saved values"}
          </button>}
        </div>
        <div className="grid gap-4 pb-4 sm:grid-cols-2">{mergeInput}{conversationLimits.map(quotaInput)}</div>
      </details>}
      <div className="space-y-2">
        <h3 className="text-sm font-medium text-primary">{zh ? "功能授权" : "Feature permissions"}</h3>
        <div className="grid gap-x-6 sm:grid-cols-2">
          {fields.map(([key, cn, en]) => <label key={key} className="flex min-h-11 items-center justify-between gap-3 border-b border-ui py-2 text-sm text-primary"><span>{zh ? cn : en}</span><input type="checkbox" checked={policy[key]} onChange={(event) => { setNotice(""); setPolicy({ ...policy, [key]: event.target.checked }); }} /></label>)}
        </div>
      </div>
      {!policy.storage_quota_enabled && <div className="space-y-3">
        <h3 className="text-sm font-medium text-primary">{zh ? "导入与附件" : "Import and attachments"}</h3>
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="min-w-0 text-sm text-secondary">{zh ? "普通导入单文件上限（MiB）" : "Ordinary import per-file maximum (MiB)"}<span className="ml-1 text-xs">{zh ? "0 为不限" : "0 = unlimited"}</span>{integerInput("maximum_import_size_mb", 0, 2147483647)}</label>
          {quotaGroups.find(g => g.id === "upload")!.keys.map(quotaInput)}
        </div>
      </div>}
      {groups.map(group => <details key={group.id}
        open={expandedQuotaGroups[group.id] ?? group.open}
        onToggle={event => {
          const isOpen = event.currentTarget.open;
          setExpandedQuotaGroups(previous => (previous[group.id] ?? group.open) === isOpen
            ? previous
            : { ...previous, [group.id]: isOpen });
        }}
        className="border-t border-ui">
        <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium text-primary">
          {policy.storage_quota_enabled && group.id === "reading"
            ? (zh ? "个人清单、标签与支持" : "Collections, tags and support")
            : (zh ? group.zh : group.en)}
          {group.id === "parsing" && archiveFields.length > 0 ? <span className="ml-2 text-xs font-normal text-secondary">
            {zh ? `${activeArchiveQuotaCount}/${archiveFields.length} 项上限启用` : `${activeArchiveQuotaCount}/${archiveFields.length} limits active`}
          </span> : null}
        </summary>
        {group.id === "parsing" && archiveFields.length === archiveProductQuotas.length ? <div className="mb-4 space-y-2">
          <p className="text-xs leading-5 text-secondary">{zh ? "这些是归档导入与导出的业务上限；设为 0 可取消该项上限。批量操作仅修改待保存值，页面底部保存后生效，也可恢复本次读取的原值。压缩比、路径/层级、校验、扫描及实际资源准入仍会执行。" : "These are product limits for archive import and export; set a value to 0 to remove that limit. Bulk changes are drafts until saved and can be restored to the values read here. Compression-ratio, path/depth, integrity, scanning and actual resource admission checks remain active."}</p>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn-secondary min-h-11 px-3 text-sm" disabled={!activeArchiveQuotaCount} onClick={() => setGroupLimits(archiveFields, false)}>{zh ? "取消归档大小与数量上限" : "Remove archive size and count limits"}</button>
            {archiveFields.some(k => integerValue(policy[k]) !== saved?.[k]) ? <button type="button" className="min-h-11 text-sm text-primary underline" onClick={() => setGroupLimits(archiveFields, true)}>{zh ? "恢复已保存的上限" : "Restore saved limits"}</button> : null}
          </div>
        </div> : null}
        <div className="grid gap-4 pb-4 sm:grid-cols-2">{group.keys.map(quotaInput)}</div>
      </details>)}
      {!policy.storage_quota_enabled && <div className="grid gap-4 sm:grid-cols-2">{mergeInput}</div>}
      {!policy.storage_quota_enabled && policy.deployment_bounds?<details className="text-xs text-secondary"><summary className="min-h-11 cursor-pointer content-center">{zh?"额度取值与服务器边界":"Quota values and server boundaries"}</summary>
        <p>{zh?"标有“0 为不限”的额度可取消；解析预算及授权时效需为正数。单文件与批次总量独立生效。账户留空继承系统值，可单独提高、降低或设为不限。追加和插件上传的 −1 跟随普通单文件额度。授权天数用于新配对，已有设备在账户中调整。实际空间、内存及格式安全校验仍会执行。":"Quotas marked “0 = unlimited” can be removed; parser budgets and grant lifetime require a positive value. Per-file and batch limits are independent. Blank account overrides inherit; accounts can have higher, lower or unlimited quotas. −1 follows the ordinary per-file quota. Grant days apply to new pairings. Actual storage, memory and format safety checks remain active."}</p>
        <p>{zh?"磁盘余量、内存、归档解压安全和单份 multipart 请求的解析预算不能由账户配额关闭。":"Quotas do not disable disk, memory, archive safety or multipart parser safeguards."}</p></details>:null}
      <div className="space-y-3 border-t border-ui pt-4">
        <h3 className="text-sm font-medium text-primary">{zh ? "临时导出文件" : "Temporary exports"}</h3>
        <label className="flex min-h-11 flex-wrap items-center justify-between gap-3 text-sm text-secondary">
          <span>{zh ? "保留时间（分钟，1–60）" : "Keep for (minutes, 1–60)"}</span>
          {integerInput("export_retention_minutes", 1, 60, "input-base min-h-11 w-24 px-3 text-base")}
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
        <button type="button" disabled={!dirty || !valid || accountDirty || Boolean(busy || recovery)} onClick={() => void save()} className="btn-primary min-h-11 px-4 text-sm">{busy === "save" ? (zh ? "保存中…" : "Saving…") : (zh ? "保存功能策略" : "Save feature policy")}</button>
        {comparison.length && saved ? <button type="button" disabled={Boolean(busy)} className="btn-secondary min-h-11 px-4 text-sm" onClick={() => { setPolicy(saved); setComparison([]); setNotice("server"); setError(null); }}>{zh ? "使用服务器策略" : "Use server policy"}</button> : null}
      </div> : null}
    </div>
    {accountDirty && dirty && <p className="text-sm text-secondary">{zh ? "请先完成下方的账户调整。" : "Finish the account change below first."}</p>}
    {policy?.deployment_bounds && policy.storage_quota_enabled === saved?.storage_quota_enabled ?<AccountQuotaSettings key={saved?.revision} zh={zh} onDirtyChange={setAccountDirty}/>:null}
  </section>;
}
