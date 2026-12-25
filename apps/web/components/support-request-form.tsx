"use client";
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { StorageSummary } from "./account-storage";
import { usePreferences } from "./preferences-provider";
import { useInteractionDialog } from "./interaction-dialog-provider";
import { SupportMarkdownEditor } from "./support-markdown-editor";
import { useSupportDraft } from "./use-support-draft";
import { emptySupportDraft, supportDraftKey, SupportDraftConflict } from "../lib/support-drafts";
import {
  effectiveSupportLimit, exactStorageUnit, storageUnits, supportLimitLabel, supportLimitNames, supportLimitValue,
  SupportError, supportErrorText, supportFetch, supportInbox, supportKindText,
  type SupportAction, type SupportDetail, type SupportFlight, type SupportKind, type SupportLimits,
} from "../lib/support-client";
import { ACCOUNT_CAPABILITIES_CHANGED_EVENT, type AccountCapabilities } from "../lib/auth-client";
import { assertOfflineAccess, authenticationGeneration, captureOfflineAccess } from "../lib/offline-access";

export const supportInputClass = "mt-1 min-h-11 w-full rounded-md border border-ui bg-surface px-3 py-2 text-sm text-primary";
export const supportButtonClass = "btn-secondary min-h-11 px-3 text-sm";

function limitDraft(limits: SupportLimits) {
  const bytes = limits.storage_bytes;
  const storageUnit = bytes ? exactStorageUnit(bytes) : 3;
  return {
    importLimit: String(limits.import_size_mb ?? ""),
    mergeLimit: String(limits.merge_message_count ?? ""),
    storageLimit: bytes == null ? "" : String(bytes / 1024 ** storageUnit),
    storageUnit,
  };
}

export function SupportRequestForm({ request, admin, kind = "QUESTION", initialLimits, capabilities, buildDiagnostics, onSaved, onLeave, onRefresh, onDirtyChange }: {
  request?: SupportDetail; admin: boolean; kind?: SupportKind; initialLimits?: SupportLimits; capabilities: AccountCapabilities | null;
  buildDiagnostics?: () => string; onSaved: (request: SupportDetail) => void; onLeave: () => void;
  onRefresh?: () => void; onDirtyChange?: (dirty: boolean) => void;
}) {
  const { resolvedLocale } = usePreferences(), zh = resolvedLocale === "zh-CN", { confirm } = useInteractionDialog();
  const store = useSupportDraft(supportDraftKey(request ? `reply:${request.id}` : "new"), { ...emptySupportDraft(kind, request?.revision), ...(!request && initialLimits ? limitDraft(initialLimits) : {}) }, onDirtyChange);
  const { draft } = store;
  const [online, setOnline] = useState(true), [busy, setBusy] = useState(false), [error, setError] = useState<unknown>(null);
  const mounted = useRef(true), submitting = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => { const update = () => setOnline(navigator.onLine); update(); window.addEventListener("online", update); window.addEventListener("offline", update); return () => { window.removeEventListener("online", update); window.removeEventListener("offline", update); }; }, []);
  const locked = !store.ready || busy || Boolean(draft.flight) || Boolean(store.error);
  const changed = request && draft.baseRevision !== request.revision;
  const closed = request && !["OPEN", "WAITING"].includes(request.status);
  const mailAvailable = request?.mail_available ?? capabilities?.support_mail_available ?? false;
  const showLimits = !request ? draft.kind === "LIMIT" : draft.action === "APPROVE";
  const capacity = Boolean(capabilities?.storage_quota_enabled);
  const storage = useQuery({
    queryKey: ["account-storage", authenticationGeneration(), 0, true],
    queryFn: ({ signal }) => supportFetch<StorageSummary>("/api/me/storage?offset=0&limit=0", undefined, signal),
    enabled: !request && showLimits && capacity && online, retry: false, gcTime: 0,
  });
  const storageUnit = draft.storageUnit ?? 3;
  const inputs = {
    import_size_mb: { value: draft.importLimit, change: (value: string) => store.change({ importLimit: value }) },
    merge_message_count: { value: draft.mergeLimit, change: (value: string) => store.change({ mergeLimit: value }) },
    storage_bytes: { value: draft.storageLimit ?? "", change: (value: string) => store.change({ storageLimit: value }) },
  };
  // Only displayed, explicitly filled fields belong to the request. A saved
  // draft may have been written under a different mode or before storage existed.
  const limits: SupportLimits = {};
  const fields = supportLimitNames.filter(name => request
    ? request.requested_limits[name] != null
    : name === "merge_message_count" || (capacity ? name === "storage_bytes" : name === "import_size_mb")
  ).map(name => {
    const input = inputs[name];
    const factor = name === "storage_bytes" ? 1024 ** storageUnit : 1;
    const requested = request?.requested_limits[name];
    const current = request ? effectiveSupportLimit(request.limits, name)
      : name === "storage_bytes" ? storage.data?.limit_bytes
      : name === "import_size_mb" ? capabilities?.maximum_import_size_mb : capabilities?.maximum_merge_message_count;
    const bound = name === "storage_bytes" ? Number.MAX_SAFE_INTEGER
      : (request?.limits.hard_bounds[name] ?? capabilities?.limit_hard_bounds?.[name] ?? 2147483647);
    const max = requested || bound;
    const amount = Number(input.value) * factor;
    const filled = input.value !== "";
    if (filled) limits[name] = amount;
    const invalid = filled && (!Number.isSafeInteger(amount) || amount < 0 || amount > max
      || (amount === 0 && (Boolean(requested) || !/^0+(?:\.0+)?$/.test(input.value))) || current === 0
      || (current != null && amount > 0 && amount <= current)
      || (current == null && (request || name === "storage_bytes")));
    return { ...input, name, current, requested, amount, invalid: Boolean(invalid), min: requested ? 1 / factor : 0, max: max / factor };
  });
  const invalidLimits = showLimits && (!Object.keys(limits).length
    || fields.some(field => field.invalid || (request && !field.value)));
  const actionLabel = (action: SupportAction) => ({ REPLY: zh ? "回复" : "Reply", APPROVE: zh ? "批准申请" : "Approve request", REJECT: zh ? "不批准" : "Decline", RESOLVE: zh ? "标记已解决" : "Resolve", REQUEST_INFO: zh ? "请用户补充" : "Request information", WITHDRAW: zh ? "撤回请求" : "Withdraw request" })[action];
  const body = draft.body.trim() + (draft.diagnostics ? `\n\n---\n\n\`\`\`json\n${draft.diagnostics}\n\`\`\`` : "");
  const bodyLimit = capabilities?.maximum_support_message_chars;
  const bodyOverLimit = Boolean(bodyLimit && Array.from(body).length > bodyLimit);
  const submit = async () => {
    if (submitting.current || busy) return;
    const access = captureOfflineAccess(); setError(null);
    let flight: SupportFlight | null = draft.flight;
    if (!flight) {
      if (invalidLimits || changed || closed || !draft.body.trim() || bodyOverLimit || (!request && !draft.title.trim())) return;
      if (request && draft.action !== "REPLY") {
        const changes = fields.map(f => `${supportLimitLabel(f.name, zh)} ${supportLimitValue(f.name, f.current, zh)} → ${supportLimitValue(f.name, f.amount, zh)}`).join(" · ");
        if (!(await confirm({
          title: `${actionLabel(draft.action)}？`,
          description: draft.action === "APPROVE"
            ? `${changes} ${zh ? "确认后立即生效，处理说明将保存在请求中。" : "Changes take effect immediately. Your explanation will be saved."}`
            : (zh ? "处理结果与说明会保存在此请求中。" : "The outcome and explanation will be recorded in this request."),
          confirmLabel: actionLabel(draft.action), danger: draft.action === "WITHDRAW" || draft.action === "REJECT",
        }))) return;
      }
      assertOfflineAccess(access);
      flight = { key: crypto.randomUUID(), method: "POST", path: request ? `${supportInbox(admin)}/${request.id}/${draft.action === "REPLY" ? "messages" : "decision"}` : "/api/me/requests", payload: request ? { base_revision: draft.baseRevision, body, notify: draft.notify, ...(draft.action !== "REPLY" ? { action: draft.action, limits: showLimits ? limits : {} } : {}) } : { kind: draft.kind, title: draft.title.trim(), body, limits: showLimits ? limits : {}, notify_admin: draft.notify, notify_replies: draft.notifyReplies } };
    }
    submitting.current = true; setBusy(true);
    try {
      await store.persist({ ...draft, flight });
      await store.flush(); assertOfflineAccess(access);
      const result = await supportFetch<SupportDetail>(flight.path, flight);
      if (!result.id || !Number.isInteger(result.revision) || !Array.isArray(result.messages)) throw new SupportError("INVALID_RESPONSE", 502);
      assertOfflineAccess(access);
      await store.remove();
      assertOfflineAccess(access);
      window.dispatchEvent(new Event(ACCOUNT_CAPABILITIES_CHANGED_EVENT));
      if (mounted.current) { onDirtyChange?.(false); onSaved(result); }
    } catch (e) {
      if (mounted.current) setError(e);
      // Only explicit rejection is safe to turn back into an editable draft.
      // Network/5xx/invalid responses retain the exact flight for replay.
      if (e instanceof SupportError && e.status >= 400 && e.status < 500 && e.status !== 401 && e.code !== "IDEMPOTENCY_CONFLICT") {
        await store.persist({ ...draft, flight: null }).catch(() => undefined);
        if (mounted.current && ["REQUEST_CHANGED", "REQUEST_CLOSED", "LIMIT_CHANGED"].includes(e.code)) onRefresh?.();
        if (mounted.current && e.code === "REQUEST_MUST_INCREASE_LIMIT" && capacity) void storage.refetch();
      }
    } finally { submitting.current = false; if (mounted.current) setBusy(false); }
  };
  const leave = async () => { try { await store.flush(); onDirtyChange?.(false); onLeave(); } catch (e) { setError(e); } };
  const discard = async () => {
    if (draft.flight) return;
    if (!(await confirm({ title: zh ? "删除这份草稿？" : "Delete this draft?", confirmLabel: zh ? "删除草稿" : "Delete draft", danger: true }))) return;
    try { await store.remove(); onDirtyChange?.(false); onLeave(); } catch (e) { setError(e); }
  };
  return <form className="space-y-4" aria-label={request ? (zh ? "回复与处理" : "Reply and decide") : (zh ? "新请求" : "New request")} onSubmit={event => { event.preventDefault(); void submit(); }}>
    {initialLimits && store.restored ? <p className="text-sm text-secondary">{zh ? "已恢复你之前的草稿，请确认申请项目和数值。" : "Your previous draft was restored. Review its requested limits before submitting."}</p> : null}
    {!store.ready && !store.error ? <p role="status" className="text-sm text-secondary">{zh ? "读取草稿…" : "Loading draft…"}</p> : null}
    {store.error ? <div role="alert" className="space-y-2 border-l-2 border-[var(--callout-warning-border)] pl-3 text-sm"><p>{store.error instanceof SupportDraftConflict ? (zh ? "另一窗口保存了草稿。你的输入仍在这里，可先复制再读取最新草稿。" : "Another window saved this draft. Your input remains here; copy it before loading the latest draft.") : (zh ? "草稿未能保存到本机。请保留此页面并重试。" : "The draft could not be saved locally. Keep this page open and retry.")}</p><button type="button" className={supportButtonClass} onClick={() => void (store.error instanceof SupportDraftConflict ? store.reload() : store.retry()).catch(setError)}>{store.error instanceof SupportDraftConflict ? (zh ? "读取最新草稿" : "Load latest draft") : (zh ? "重试保存" : "Retry saving")}</button></div> : null}
    {!request ? <>
      <label className="block text-sm">{zh ? "请求类型" : "Request type"}<select disabled={locked} className={supportInputClass} value={draft.kind} onChange={e => store.change({ kind: e.target.value as SupportKind })}>{(["QUESTION", "ISSUE", "LIMIT"] as const).map(k => <option key={k} value={k}>{supportKindText(k, zh)}</option>)}</select></label>
      <label className="block text-sm">{zh ? "标题" : "Title"}<input required maxLength={160} disabled={locked} className={supportInputClass} value={draft.title} onChange={e => store.change({ title: e.target.value })} /></label>
    </> : <label className="block text-sm">{zh ? "处理方式" : "Action"}<select className={supportInputClass} disabled={locked} value={draft.action} onChange={e => store.change({ action: e.target.value as SupportAction, ...(e.target.value === "APPROVE" ? limitDraft(request.requested_limits) : {}) })}>{(admin ? ["REPLY", ...(request.kind === "LIMIT" ? ["APPROVE", "REJECT"] : ["RESOLVE"]), "REQUEST_INFO"] : ["REPLY", "WITHDRAW"]).map(a => <option key={a} value={a}>{actionLabel(a as SupportAction)}</option>)}</select></label>}
    {showLimits ? <fieldset className="space-y-3 border-y border-ui py-3">
      <legend className="text-sm font-medium">{request ? (zh ? "批准后的上限" : "Approved limits") : (zh ? "希望调整为" : "Requested limits")}</legend>
      <p className="text-xs text-secondary">{request
        ? (zh ? "每项都要高于当前上限且不超过申请值。仅申请不限时可批准 0。" : "Increase each limit up to the amount requested. Approve 0 only for an unlimited request.")
        : (zh ? "只填写需要提高的项目。留空不申请，填 0 申请不限。" : "Leave unneeded fields blank. Enter 0 to request an unlimited allowance.")}</p>
      <div className="grid gap-3 sm:grid-cols-2">{fields.map(f => {
        const isStorage = f.name === "storage_bytes";
        const disabled = locked || (!request && f.current === 0 && !f.value);
        return <div key={f.name} className="min-w-0 space-y-1 text-xs text-secondary">
          <div className="flex items-end gap-2">
            <label className="min-w-0 flex-1 text-sm">{supportLimitLabel(f.name, zh)}
              <input type="number" inputMode={isStorage ? "decimal" : "numeric"} step={isStorage ? "any" : 1}
                min={f.min} max={f.max} required={Boolean(request)} disabled={disabled} aria-invalid={f.invalid}
                className={supportInputClass} value={f.value} onChange={e => f.change(e.target.value)} />
            </label>
            {isStorage && <select className="min-h-11 rounded-md border border-ui bg-surface px-2 text-sm text-primary"
              aria-label={zh ? "存储单位" : "Storage unit"} disabled={disabled} value={storageUnit}
              onChange={e => store.change({ storageUnit: Number(e.target.value) })}>
              {storageUnits.map((unit, index) => <option key={unit} value={index}>{unit}</option>)}
            </select>}
          </div>
          {isStorage && !request && !storage.data
            ? (storage.isError ? <button type="button" className={supportButtonClass} disabled={locked || !online} onClick={() => void storage.refetch()}>{zh ? "重新读取存储上限" : "Retry loading storage limit"}</button>
              : <p role="status">{zh ? "正在读取存储上限…" : "Loading storage limit…"}</p>)
            : <p>{zh ? "当前生效 " : "Effective "}{supportLimitValue(f.name, f.current, zh)}
              {request && <> · {zh ? "申请 " : "Requested "}{supportLimitValue(f.name, f.requested, zh)}</>}</p>}
          {isStorage && f.value && Number.isSafeInteger(f.amount) && f.amount > 0 && <p>{f.amount.toLocaleString()} B</p>}
          {f.invalid && <p role="alert" className="text-[var(--danger)]">{request
            ? (zh ? "无法按此值批准。请核对当前模式、上限和申请值。" : "Check the active mode, current limit and requested amount.")
            : (zh ? "请填写更高的有效上限或留空。" : "Enter a valid higher limit or leave this blank.")}</p>}
        </div>;
      })}</div>
    </fieldset> : null}
    <div><p className="mb-2 text-sm font-medium">{request ? (zh ? "回复或处理说明" : "Reply or decision note") : (zh ? "说明" : "Details")}</p><SupportMarkdownEditor value={draft.body} onChange={body => store.change({ body })} disabled={locked} /><p className="mt-1 text-right text-xs text-secondary">{draft.body.length.toLocaleString()} / 20,000</p></div>
    <details className="border-y border-ui"><summary className="min-h-11 cursor-pointer py-3 text-sm text-secondary">{zh ? "邮件与诊断（可选）" : "Email and diagnostics (optional)"}</summary><div className="space-y-3 pb-4 text-sm">
      {mailAvailable ? <><label className="flex min-h-11 items-center gap-2"><input type="checkbox" disabled={locked} checked={draft.notify} onChange={e => store.change({ notify: e.target.checked })} />{admin ? (zh ? "邮件通知用户" : "Notify the user by email") : (zh ? "邮件通知管理员" : "Notify the administrator by email")}</label>{!request ? <label className="flex min-h-11 items-center gap-2"><input type="checkbox" disabled={locked} checked={draft.notifyReplies} onChange={e => store.change({ notifyReplies: e.target.checked })} />{zh ? "回复时接收邮件" : "Email me when there is a reply"}</label> : null}</> : <p className="text-xs text-secondary">{zh ? "邮件暂不可用，请在此查看回复。" : "Email is unavailable. Check replies here."}</p>}
      {buildDiagnostics || draft.diagnostics ? <><label className="flex min-h-11 items-center gap-2"><input type="checkbox" disabled={locked} checked={Boolean(draft.diagnostics)} onChange={e => { try { store.change({ diagnostics: e.target.checked ? buildDiagnostics?.() ?? "" : "" }); } catch (failure) { setError(failure); } }} />{zh ? "附上脱敏诊断" : "Attach redacted diagnostics"}</label>{draft.diagnostics ? <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-all rounded border border-ui p-3 text-xs">{draft.diagnostics}</pre> : null}</> : null}
    </div></details>
    {changed && !draft.flight ? <div className="border-l-2 border-[var(--callout-warning-border)] pl-3 text-sm"><p>{zh ? "请求已更新。请查看上方最新回复，确认后继续。" : "This request has changed. Review the latest replies above before continuing."}</p><button type="button" disabled={locked} className={`${supportButtonClass} mt-2`} onClick={() => store.change({ baseRevision: request!.revision })}>{zh ? "已查看，继续使用我的输入" : "Reviewed; keep my input"}</button></div> : null}
    {closed && !draft.flight ? <p className="text-sm text-secondary">{zh ? "请求已结束。草稿仍可复制或删除，不能继续提交。" : "This request is closed. You can copy or delete the draft, but cannot submit it."}</p> : null}
    {draft.flight && !busy ? <p role="status" className="text-sm text-secondary">{zh ? "上次提交尚未确认，重试不会重复创建。" : "The previous submission is unconfirmed. Retrying will not create a duplicate."}</p> : null}
    {error ? <p role="alert" className="text-sm text-[var(--danger)]">{supportErrorText(error, zh)}</p> : null}
    {!online ? <p role="status" className="text-sm text-secondary">{zh ? "当前离线，草稿保存在本机。联网后请手动提交。" : "You are offline. The draft stays on this device; submit it manually when connected."}</p> : null}
    <p role="status" className="text-xs text-secondary">{store.saving ? (zh ? "正在保存草稿…" : "Saving draft…") : store.ready && !store.error ? (zh ? "草稿保存在本机" : "Draft saved on this device") : ""}</p>
    {bodyOverLimit ? <p role="alert" className="text-sm text-[var(--danger)]">{zh ? `内容超过账户上限 ${bodyLimit} 字符。` : `The content exceeds this account’s ${bodyLimit}-character limit.`}</p> : null}
    <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-ui pt-3"><div className="flex flex-wrap gap-2"><button type="button" className={supportButtonClass} disabled={busy || !store.ready} onClick={() => void leave()}>{zh ? "保存并返回" : "Save and back"}</button><button type="button" className="btn-ghost min-h-11 px-3 text-sm text-secondary" disabled={busy || !store.ready || Boolean(draft.flight)} onClick={() => void discard()}>{zh ? "删除草稿" : "Delete draft"}</button></div><button type="submit" className="btn-primary min-h-11 px-4 text-sm" disabled={busy || !store.ready || Boolean(store.error) || !online || (!draft.flight && (Boolean(changed) || Boolean(closed) || !draft.body.trim() || bodyOverLimit || (!request && !draft.title.trim()) || invalidLimits))}>{busy ? (zh ? "正在提交…" : "Submitting…") : draft.flight ? (zh ? "重试提交" : "Retry submission") : request ? actionLabel(draft.action) : (zh ? "提交请求" : "Submit request")}</button></footer>
  </form>;
}
