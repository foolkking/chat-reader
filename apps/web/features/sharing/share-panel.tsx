"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { ApiRequestError, createShare, findShareCreation, getConversationShares, previewShare, revokeShare, updateShare } from "../../lib/api";
import type { ShareCreateInput, SharePreviewResponse, ShareRead } from "../../lib/types";
import { authenticationGeneration } from "../../lib/offline-access";
import { usePreferences, useTranslations } from "../../components/preferences-provider";
import { useClipboardCopy } from "../../components/use-clipboard-copy";
import { beginShareIntent, currentShareIntent, updateShareIntent, useShareCreationIntent } from "./share-creation-intent";

export function SharePanel({
  conversationId,
  messageCount,
  selectedMessageIds,
  compact = false,
  sourceRevision,
}: {
  conversationId: string;
  messageCount: number;
  selectedMessageIds: string[];
  compact?: boolean;
  sourceRevision?: number;
}) {
  const preferences = usePreferences();
  const t = useTranslations();
  const zh = preferences.resolvedLocale === "zh-CN";
  const renderGeneration = authenticationGeneration();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [expiryMode, setExpiryMode] = useState<"7d" | "30d" | "never" | "custom">("7d");
  const [expiryError, setExpiryError] = useState<string | null>(null);
  const expiryInputRef = useRef<HTMLInputElement>(null);
  const expiryErrorId = useId();
  const selectionKey = JSON.stringify([conversationId, selectedMessageIds]);
  const [scope, setScope] = useState({ selectionKey, useSelection: selectedMessageIds.length > 0 });
  const scopeChanged = scope.selectionKey !== selectionKey;
  const useSelection = scope.useSelection;
  const invalidScope = scopeChanged || (useSelection && !selectedMessageIds.length);
  const scopeName = useId();
  const entireLabel = zh ? `整个对话（当前 ${messageCount} 条消息）` : `Entire conversation (currently ${messageCount} messages)`;
  const [includeToc, setIncludeToc] = useState(true);
  const [includeMetadata, setIncludeMetadata] = useState(true);
  const [includeDescription, setIncludeDescription] = useState(false);
  const [includeAnnotations, setIncludeAnnotations] = useState(false);
  const [includeNotebook, setIncludeNotebook] = useState(false);
  const [allowExport, setAllowExport] = useState(false);
  const [contentMode, setContentMode] = useState<"live" | "frozen">("live");
  const [passwordProtected, setPasswordProtected] = useState(false);
  const [sharePassword, setSharePassword] = useState("");
  const [sharePasswordConfirm, setSharePasswordConfirm] = useState("");
  const [shareTheme, setShareTheme] = useState<"light" | "dark">(preferences.resolvedTheme);
  const [shareLocale, setShareLocale] = useState<"zh-CN" | "en-US">(preferences.resolvedLocale);
  const [createdUrl, setCreatedUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [preview, setPreview] = useState<{ fingerprint: string; value: SharePreviewResponse } | null>(null);
  const intent = useShareCreationIntent(conversationId);
  const unresolved = intent && intent.phase !== "confirmed";
  const submitLock = useRef(false), mounted = useRef(true);
  const unknownCreation = intent?.phase === "unknown" || intent?.phase === "writing" || intent?.phase === "checking";
  const retryOriginal = intent?.phase === "absent";
  const originalCount = intent?.payload.selected_message_ids?.length ?? 0;
  const originalScope = intent?.payload.scope === "selected_messages"
    ? (zh ? `选中 ${originalCount} 条消息` : `${originalCount} selected messages`) : entireLabel;
  const fingerprint = JSON.stringify([authenticationGeneration(), conversationId, sourceRevision, title, description, expiryMode, expiresAt,
    scopeChanged, useSelection, useSelection ? selectedMessageIds : [], includeToc, includeMetadata, includeDescription,
    includeAnnotations, includeNotebook, allowExport, contentMode, passwordProtected, sharePassword, sharePasswordConfirm, shareTheme, shareLocale]);
  const currentPreview = useRef({ fingerprint, sequence: 0 });
  currentPreview.current.fingerprint = fingerprint;
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const sharesQuery = useQuery({
    queryKey: ["shares", conversationId],
    queryFn: () => getConversationShares(conversationId),
  });

  async function refreshShares(): Promise<boolean> {
    try {
      const result = await sharesQuery.refetch();
      return !result.isError;
    } catch {
      return false;
    }
  }

  function shareInput(): ShareCreateInput {
    return {
      title: title.trim() || null,
      description: description.trim() || null,
      scope: useSelection ? "selected_messages" : "conversation",
      selected_message_ids: useSelection ? [...selectedMessageIds] : [],
      include_toc: includeToc,
      include_metadata: includeMetadata,
      include_description: includeDescription,
      include_annotations: includeAnnotations,
      include_notebook: includeNotebook,
      allow_export: allowExport,
      content_mode: contentMode,
      expires_at: expiryValue(expiryMode, expiresAt),
      theme: shareTheme,
      locale: shareLocale,
      share_password: passwordProtected ? sharePassword : null,
    };
  }

  async function submit() {
    if (renderGeneration !== authenticationGeneration()) return;
    const retained = currentShareIntent(conversationId);
    if (submitLock.current || (retained && !["absent", "confirmed"].includes(retained.phase))) return;
    if (retryOriginal !== (retained?.phase === "absent") || (!retryOriginal && invalidScope)) return;
    setError(null);
    setExpiryError(null);
    if (!retryOriginal && expiryMode === "custom") {
      const validation = validateFutureExpiry(expiresAt);
      if (!validation.ok) {
        setExpiryError(zh ? validation.zh : validation.en);
        expiryInputRef.current?.focus();
        return;
      }
    }
    if (!retryOriginal && passwordProtected && sharePassword.length < 12) {
      setError(zh ? "分享密码至少需要 12 个字符。" : "Share passwords must be at least 12 characters.");
      return;
    }
    if (!retryOriginal && passwordProtected && sharePassword !== sharePasswordConfirm) {
      setError(zh ? "两次输入的分享密码不一致。" : "Share password confirmation does not match.");
      return;
    }
    setIsCreating(true);
    submitLock.current = true;
    const generation = authenticationGeneration();
    let owned = retained?.phase === "absent" ? retained : null;
    try {
      owned ??= beginShareIntent(conversationId, shareInput());
      updateShareIntent(conversationId, owned, { phase: "writing" });
      const response = await createShare(conversationId, owned.payload, owned.key);
      updateShareIntent(conversationId, owned, { phase: "confirmed", url: response.share_url, payload: { ...owned.payload, share_password: null } });
      if (!mounted.current || generation !== authenticationGeneration()) return;
      setCreatedUrl(response.share_url);
      if (!await refreshShares()) setError(shareRefreshError(zh, "create"));
    } catch (failure) {
      if (owned) updateShareIntent(conversationId, owned,
        !(failure instanceof ApiRequestError) || failure.status >= 500 || [408, 409, 429].includes(failure.status) ? { phase: "unknown" } : null);
      if (!mounted.current || generation !== authenticationGeneration()) return;
      setError(shareWriteError(failure, zh, "create"));
    } finally {
      submitLock.current = false;
      if (mounted.current) setIsCreating(false);
    }
  }

  async function checkCreation() {
    if (renderGeneration !== authenticationGeneration()) return;
    const owned = currentShareIntent(conversationId);
    if (!owned || ["writing", "checking"].includes(owned.phase) || submitLock.current) return;
    updateShareIntent(conversationId, owned, { phase: "checking" });
    submitLock.current = true; setIsCreating(true);
    const generation = authenticationGeneration();
    try {
      const result = await findShareCreation(conversationId, owned.key);
      updateShareIntent(conversationId, owned, result
        ? { phase: "confirmed", url: result.share_url, payload: { ...owned.payload, share_password: null } }
        : { phase: "absent" });
      if (!mounted.current || generation !== authenticationGeneration()) return;
      if (result) {
        setCreatedUrl(result.share_url);
        setError(null); await refreshShares();
      } else {
        setError(zh ? "暂未找到本次创建结果。可使用原选项和同一请求标识安全重试。" : "No result found. Retry the original options with the same request key.");
      }
    } catch {
      updateShareIntent(conversationId, owned, { phase: "unknown" });
      if (mounted.current && generation === authenticationGeneration()) setError(zh ? "核对失败，尚未重新创建链接。" : "Could not check the result. No creation was retried.");
    } finally { submitLock.current = false; if (mounted.current) setIsCreating(false); }
  }

  async function previewCurrentShare(anchorMessageId?: string) {
    if (unresolved || invalidScope || renderGeneration !== authenticationGeneration()) return;
    const generation = authenticationGeneration();
    const sequence = ++currentPreview.current.sequence;
    const owns = () => mounted.current && generation === authenticationGeneration()
      && currentPreview.current.sequence === sequence && currentPreview.current.fingerprint === fingerprint;
    setError(null);
    setExpiryError(null);
    if (expiryMode === "custom") {
      const validation = validateFutureExpiry(expiresAt);
      if (!validation.ok) {
        setExpiryError(zh ? validation.zh : validation.en);
        expiryInputRef.current?.focus();
        return;
      }
    }
    if (passwordProtected && sharePassword.length < 12) {
      setError(zh ? "分享密码至少需要 12 个字符。" : "Share passwords must be at least 12 characters.");
      return;
    }
    if (passwordProtected && sharePassword !== sharePasswordConfirm) {
      setError(zh ? "两次输入的分享密码不一致。" : "Share password confirmation does not match.");
      return;
    }
    setIsPreviewing(true);
    try {
      const result = await previewShare(conversationId, shareInput(), anchorMessageId);
      if (owns()) setPreview({ fingerprint, value: result });
    } catch (failure) {
      if (owns()) setError(shareWriteError(failure, zh, "preview"));
    } finally {
      if (mounted.current && currentPreview.current.sequence === sequence) setIsPreviewing(false);
    }
  }

  return (
    <section className="min-w-0 overflow-x-hidden">
      <div className="grid gap-4">
        <fieldset disabled={Boolean(unresolved)} hidden={Boolean(unresolved)} className={unresolved ? "hidden" : "grid min-w-0 gap-4"}>
        <div className={compact ? "hidden" : "grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-3"}>
          <label className="text-sm text-secondary">{t("shareTheme")}<select value={shareTheme} onChange={(event) => setShareTheme(event.target.value as "light" | "dark")} className="mt-1 w-full rounded-lg border border-ui bg-surface px-3 py-2"><option value="light">{t("light")}</option><option value="dark">{t("dark")}</option></select></label>
          <label className="text-sm text-secondary">{t("shareLanguage")}<select value={shareLocale} onChange={(event) => setShareLocale(event.target.value as "zh-CN" | "en-US")} className="mt-1 w-full rounded-lg border border-ui bg-surface px-3 py-2"><option value="zh-CN">{t("chinese")}</option><option value="en-US">{t("english")}</option></select></label>
        </div>
        <input
          data-dialog-initial-focus
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          placeholder={zh ? "分享标题（可选）" : "Share title (optional)"}
          className="rounded-lg border border-ui bg-surface px-3 py-2 text-sm text-primary outline-none focus:ring-2 focus:ring-[var(--focus)]"
        />
        {!compact ? <textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          placeholder={zh ? "说明（可选）" : "Description (optional)"}
          className="min-h-20 rounded-lg border border-ui bg-surface px-3 py-2 text-sm text-primary outline-none focus:ring-2 focus:ring-[var(--focus)]"
        /> : null}
        {!compact ? <div>
          <p className="mb-2 text-sm text-secondary">{t("expiry")}</p>
          <div className="grid grid-cols-4 rounded-lg bg-subtle p-1">
            {([{"label":t("sevenDays"),"value":"7d"},{"label":t("thirtyDays"),"value":"30d"},{"label":t("never"),"value":"never"},{"label":t("custom"),"value":"custom"}] as const).map((item) => <button key={item.value} type="button" aria-pressed={expiryMode === item.value} onClick={() => { setExpiryMode(item.value); setExpiryError(null); }} className={`min-h-11 rounded-md text-xs ${expiryMode === item.value ? "bg-surface font-medium shadow-sm" : "text-secondary"}`}>{item.label}</button>)}
          </div>
        </div> : null}
        {!compact && expiryMode === "custom" ? <label className="text-sm text-[#374151]">
          {zh ? "到期时间" : "Expiry date"}
          <input
            ref={expiryInputRef}
            type="datetime-local"
            value={expiresAt}
            min={minimumDatetimeLocalValue()}
            aria-invalid={Boolean(expiryError)}
            aria-describedby={expiryError ? expiryErrorId : undefined}
            onChange={(event) => { setExpiresAt(event.target.value); setExpiryError(null); }}
            className="mt-1 block w-full rounded-xl border border-[#d1d5db] px-3 py-2 text-sm outline-none focus:border-[#111827] focus:ring-2 focus:ring-[#111827]/10"
          />
          {expiryError ? <span id={expiryErrorId} role="alert" className="mt-1 block text-xs text-red-700">{expiryError}</span> : null}
        </label> : null}
        <fieldset className="grid min-w-0 border-t border-ui pt-1 text-sm text-primary">
          <legend className="px-1 text-xs font-semibold text-secondary">{zh ? "分享范围" : "Share scope"}</legend>
          {scopeChanged ? <p role="alert" className="text-[var(--danger)]">{zh ? "所选消息已变化，请重新确认分享范围。" : "Your selection changed. Choose the share scope again."}</p> : null}
          {selectedMessageIds.length > 0 ? <label className="flex min-h-11 items-center gap-2">
            <input type="radio" name={scopeName} checked={!scopeChanged && useSelection}
              onChange={() => setScope({ selectionKey, useSelection: true })} />
            {zh ? `仅分享所选消息（${selectedMessageIds.length} 条）` : `Share selected messages only (${selectedMessageIds.length})`}
          </label> : null}
          {selectedMessageIds.length || scopeChanged ? <label className="flex min-h-11 items-center gap-2">
            <input type="radio" name={scopeName} checked={!scopeChanged && !useSelection}
              onChange={() => setScope({ selectionKey, useSelection: false })} />
            {entireLabel}
          </label> : <p>{entireLabel}</p>}
        </fieldset>
        {!compact ? <label className="flex items-center gap-2 text-sm text-primary"><input type="checkbox" checked={includeToc} onChange={(event) => setIncludeToc(event.target.checked)} />{zh ? "包含章节目录" : "Include section contents"}</label> : null}
        {!compact ? <label className="flex items-center gap-2 text-sm text-primary"><input type="checkbox" checked={includeMetadata} onChange={(event) => setIncludeMetadata(event.target.checked)} />{zh ? "包含元数据" : "Include metadata"}</label> : null}
        {!compact ? <label className="flex items-center gap-2 text-sm text-primary"><input type="checkbox" checked={allowExport} disabled={contentMode === "frozen"} onChange={(event) => setAllowExport(event.target.checked)} />{zh ? "允许导出" : "Allow export"}</label> : null}
        {!compact ? <fieldset className="grid gap-2 border-y border-ui py-3">
          <legend className="px-1 text-xs font-semibold text-secondary">{zh ? "内容生命周期" : "Content lifecycle"}</legend>
          <label className="flex items-start gap-2 text-sm text-primary">
            <input type="radio" name={`share-content-mode-${conversationId}`} checked={contentMode === "live"} onChange={() => setContentMode("live")} />
            <span><span className="block">{zh ? "跟随原文更新" : "Follow source updates"}</span><span className="block text-xs text-secondary">{zh ? "旧链接保持原有实时分享语义。" : "Existing live-share semantics are preserved."}</span></span>
          </label>
          <label className="flex items-start gap-2 text-sm text-primary">
            <input type="radio" name={`share-content-mode-${conversationId}`} checked={contentMode === "frozen"} onChange={() => { setContentMode("frozen"); setIncludeAnnotations(false); setIncludeNotebook(false); setAllowExport(false); }} />
            <span><span className="block">{zh ? "冻结本次内容" : "Freeze this content"}</span><span className="block text-xs text-secondary">{zh ? "冻结正文快照：最多 5,000 条／24 MiB，当前不含附件、批注、笔记或访客导出；撤销和到期仍有效。" : "Text snapshot: up to 5,000 messages / 24 MiB; attachments, annotations, notes and visitor export are not yet supported. Revoke and expiry still apply."}</span></span>
          </label>
        </fieldset> : null}
        <fieldset className="grid gap-2 border-y border-ui py-3">
          <legend className="px-1 text-xs font-semibold text-secondary">{zh ? "访问权限" : "Access"}</legend>
          <label className="flex items-center gap-2 text-sm text-primary"><input type="radio" name={`share-access-${conversationId}-${compact ? "compact" : "full"}`} checked={!passwordProtected} onChange={() => setPasswordProtected(false)} />{zh ? "任何拥有链接的人" : "Anyone with the link"}</label>
          <label className="flex items-center gap-2 text-sm text-primary"><input type="radio" name={`share-access-${conversationId}-${compact ? "compact" : "full"}`} checked={passwordProtected} onChange={() => setPasswordProtected(true)} />{zh ? "需要密码" : "Password required"}</label>
          {passwordProtected ? <div className="grid gap-2 pl-6">
            <label className="text-xs text-secondary">{zh ? "分享密码" : "Share password"}<input type="password" autoComplete="new-password" value={sharePassword} onChange={(event) => setSharePassword(event.target.value)} className="mt-1 block w-full rounded-lg border border-ui bg-surface px-3 py-2 text-sm text-primary" /></label>
            <label className="text-xs text-secondary">{zh ? "确认密码" : "Confirm password"}<input type="password" autoComplete="new-password" value={sharePasswordConfirm} onChange={(event) => setSharePasswordConfirm(event.target.value)} className="mt-1 block w-full rounded-lg border border-ui bg-surface px-3 py-2 text-sm text-primary" /></label>
          </div> : null}
        </fieldset>
        {!compact ? <fieldset className="grid gap-2 border-y border-ui py-3">
          <legend className="px-1 text-xs font-semibold text-secondary">{zh ? "私人内容（默认不分享）" : "Private content (not shared by default)"}</legend>
          <PrivacyToggle label={zh ? "包含对话说明" : "Include description"} checked={includeDescription} onChange={setIncludeDescription} />
          <PrivacyToggle label={zh ? "包含批注" : "Include annotations"} checked={includeAnnotations} disabled={contentMode === "frozen"} onChange={setIncludeAnnotations} />
          <PrivacyToggle label={zh ? "包含整本精选笔记" : "Include the entire notebook"} checked={includeNotebook} disabled={contentMode === "frozen"} onChange={setIncludeNotebook} />
          {includeNotebook && useSelection ? <p className="text-xs text-secondary">{zh ? "消息只分享所选部分；笔记仍分享整本，不按消息范围裁剪。请先预览。" : "Only selected messages are shared, but the entire notebook is included. Preview first."}</p> : null}
        </fieldset> : null}
        </fieldset>
        {error ? <p role="alert" className="text-sm text-[var(--danger)]">{error}</p> : null}
        {unresolved ? <p role="status" className="text-sm text-secondary">{zh ? "本标签页保留了上一笔创建请求；先核对结果，再按原选项重试。关闭此面板不会另建链接，刷新页面会丢失暂存请求。" : "This tab retained the previous creation request. Check its result before retrying the original options. Closing this panel will not create another link; reloading the page loses the temporary request."}</p> : null}
        {unresolved ? <p className="text-sm font-medium text-primary">{zh ? "原请求范围" : "Original scope"} · {originalScope}</p> : null}
        {unresolved ? <details className="text-xs text-secondary"><summary className="min-h-11 cursor-pointer py-3">{zh ? "查看原请求选项" : "Review original request options"}</summary>
          <p>{intent.payload.title || (zh ? "未自定义标题" : "No custom title")}</p>
          <ul className="my-2 grid gap-1">{[
            [zh ? "目录" : "Contents", intent.payload.include_toc],
            [zh ? "元信息" : "Metadata", intent.payload.include_metadata],
            [zh ? "说明" : "Description", intent.payload.include_description],
            [zh ? "批注" : "Annotations", intent.payload.include_annotations],
            [zh ? "整本笔记" : "Entire notebook", intent.payload.include_notebook],
            [zh ? "允许访客导出" : "Visitor export", intent.payload.allow_export],
          ].map(([label, included]) => <li key={String(label)}>{String(label)} · {included ? (zh ? "包含／允许" : "Included / allowed") : (zh ? "不包含／禁止" : "Excluded / disabled")}</li>)}</ul>
          <p>{intent.payload.share_password ? (zh ? "访问需要密码" : "Access requires a password") : (zh ? "拥有链接即可访问" : "Anyone with the link can access")}</p>
          <p>{intent.payload.expires_at ? (zh ? `到期：${new Date(intent.payload.expires_at).toLocaleString()}` : `Expires: ${new Date(intent.payload.expires_at).toLocaleString()}`) : (zh ? "不过期" : "Never expires")}</p>
          <p>{zh ? "密码仅留在内存，不展示或写入本机存储。" : "Any password stays in memory and is never displayed or written to local storage."}</p>
        </details> : null}
        {unknownCreation ? <button type="button" disabled={isCreating || intent?.phase === "writing" || intent?.phase === "checking"} className="btn-secondary min-h-11 px-3 text-sm" onClick={() => void checkCreation()}>{intent?.phase === "writing" ? (zh ? "正在等待创建结果…" : "Waiting for the creation result…") : intent?.phase === "checking" ? (zh ? "正在核对…" : "Checking…") : zh ? "核对本次创建结果（不重试）" : "Check creation result (read only)"}</button> : null}
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => void previewCurrentShare()} disabled={Boolean(unresolved) || isPreviewing || isCreating || invalidScope} className="min-h-11 rounded-lg border border-ui px-3 py-2 text-sm font-medium text-primary disabled:opacity-45">
            {isPreviewing ? (zh ? "正在预览…" : "Previewing…") : (zh ? "预览访客视角" : "Preview visitor view")}
          </button>
          <button
            type="button"
            data-testid="create-share-button"
            onClick={submit}
            disabled={isCreating || isPreviewing || unknownCreation || (!retryOriginal && invalidScope)}
            className="rounded-lg bg-[var(--text)] px-3 py-2 text-sm font-medium text-[var(--surface)] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {isCreating ? t("creating") : retryOriginal ? (zh ? "按原选项重试" : "Retry original options") : t("createShare")}
          </button>
        </div>
        {preview && preview.fingerprint !== fingerprint ? <p role="status" className="text-sm text-secondary">{zh ? "选项或来源已变化，旧预览已失效，请重新预览。" : "Options or source changed. Preview again to review the current scope."}</p> : null}
        {preview?.fingerprint === fingerprint ? <SharePreviewCard preview={preview.value} zh={zh} onNavigate={(messageId) => void previewCurrentShare(messageId)} busy={isPreviewing} /> : null}
        {!unresolved && (createdUrl || intent?.url) ? (
          <div className="rounded-lg border border-ui bg-subtle p-3">
            {intent?.url && (!createdUrl || createdUrl === intent.url) ? <p className="mb-1 text-xs text-secondary">{zh ? "已创建链接的范围" : "Created link scope"} · {originalScope}</p> : null}
            <a
              data-testid="created-share-url"
              href={createdUrl ?? intent?.url}
              target="_blank"
              rel="noreferrer"
              className="break-all text-sm font-medium text-[#0f766e] hover:underline"
            >
              {createdUrl ?? intent?.url}
            </a>
            <div className="mt-2 flex gap-2">
              <a
                href={createdUrl ?? intent?.url}
                target="_blank"
                rel="noreferrer"
                className="rounded-lg border border-[#d1d5db] bg-white px-2.5 py-1.5 text-xs font-medium text-[#374151] hover:bg-[#f7f7f8]"
              >
                {t("open")}
              </a>
              <ShareUrlCopy key={createdUrl ?? intent?.url} value={(createdUrl ?? intent?.url)!} zh={zh} />
            </div>
          </div>
        ) : null}
      </div>

      {!compact ? <div className="mt-5 space-y-2">
        <h3 className="text-xs font-semibold text-secondary">{t("createdLinks")}</h3>
        {sharesQuery.isLoading ? <p className="text-sm text-secondary">{zh ? "正在加载分享链接…" : "Loading share links…"}</p> : null}
        {sharesQuery.isError ? (
          <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--danger)]">
            <p>
              {sharesQuery.data
                ? (zh ? "暂时无法更新分享链接列表，仍显示上次结果。" : "Unable to refresh share links; showing the previous results.")
                : (zh ? "无法读取分享链接列表。" : "Unable to read share links.")}
            </p>
            <button
              type="button"
              disabled={sharesQuery.isFetching}
              onClick={() => void sharesQuery.refetch()}
              className="min-h-10 underline disabled:opacity-60"
            >
              {sharesQuery.isFetching ? (zh ? "正在重试…" : "Retrying…") : (zh ? "重试" : "Retry")}
            </button>
          </div>
        ) : null}
        {(sharesQuery.data ?? []).map((share) => (
          <ShareManagementRow
            key={share.id}
            conversationId={conversationId}
            share={share}
            onCreatedUrl={setCreatedUrl}
            onChanged={refreshShares}
          />
        ))}
      </div> : null}
    </section>
  );
}

function ShareManagementRow({
  conversationId,
  share,
  onCreatedUrl,
  onChanged,
}: {
  conversationId: string;
  share: ShareRead;
  onCreatedUrl: (url: string) => void;
  onChanged: () => Promise<boolean>;
}) {
  const t = useTranslations();
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [expiresAt, setExpiresAt] = useState(toDatetimeLocalValue(share.expires_at));
  const [neverExpires, setNeverExpires] = useState(!share.expires_at);
  const [expiryError, setExpiryError] = useState<string | null>(null);
  const expiryInputRef = useRef<HTMLInputElement>(null);
  const expiryErrorId = useId();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [theme, setTheme] = useState(share.theme);
  const [locale, setLocale] = useState(share.locale);
  const [newPassword, setNewPassword] = useState("");
  const [newPasswordConfirm, setNewPasswordConfirm] = useState("");

  async function saveExpiry() {
    const validation = neverExpires ? { ok: true as const } : validateFutureExpiry(expiresAt);
    if (!validation.ok) {
      setExpiryError(zh ? validation.zh : validation.en);
      expiryInputRef.current?.focus();
      return;
    }
    setExpiryError(null);
    setBusy("save");
    setError(null);
    try {
      await updateShare(share.id, {
        expires_at: neverExpires ? null : new Date(expiresAt).toISOString(),
        theme,
        locale,
      });
      if (!await onChanged()) setError(shareRefreshError(zh, "update"));
    } catch (failure) {
      setError(shareWriteError(failure, zh, "update"));
    } finally {
      setBusy(null);
    }
  }

  async function savePassword(value: string | null) {
    if (value !== null && value.length < 12) {
      setError(zh ? "分享密码至少需要 12 个字符。" : "Share passwords must be at least 12 characters.");
      return;
    }
    if (value !== null && value !== newPasswordConfirm) {
      setError(zh ? "两次输入的分享密码不一致。" : "Share password confirmation does not match.");
      return;
    }
    setBusy("password");
    setError(null);
    try {
      await updateShare(share.id, { share_password: value });
      setNewPassword("");
      setNewPasswordConfirm("");
      if (!await onChanged()) setError(shareRefreshError(zh, "update"));
    } catch (failure) {
      setError(shareWriteError(failure, zh, "update"));
    } finally {
      setBusy(null);
    }
  }

  async function regenerateShareLink() {
    setBusy("regenerate");
    setError(null);
    try {
      const response = await createShare(conversationId, {
        title: share.title ?? null,
        description: share.description ?? null,
        scope: share.scope === "selected_messages" ? "selected_messages" : "conversation",
        selected_message_ids: share.selected_message_ids ?? [],
        include_toc: share.include_toc,
        include_metadata: share.include_metadata,
        include_description: share.include_description,
        include_annotations: share.include_annotations,
        include_notebook: share.include_notebook,
        allow_export: share.allow_export,
        expires_at: share.expires_at ?? null,
        content_mode: share.content_mode,
      });
      onCreatedUrl(response.share_url);
      if (!await onChanged()) setError(shareRefreshError(zh, "regenerate"));
    } catch (failure) {
      setError(shareWriteError(failure, zh, "regenerate"));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="rounded-xl border border-[#e5e5e5] p-3 text-sm">
      <div className="flex flex-col gap-3">
        <div className="min-w-0">
          <p className="truncate font-medium text-[#111827]">{share.title || share.token_prefix}</p>
          <p className="text-xs text-[#6b7280]">
            {share.scope === "selected_messages" ? (zh ? "所选消息" : "Selected messages") : (zh ? "整个对话" : "Conversation")} · {zh ? `${share.access_count} 次打开` : `${share.access_count} opens`}
            {" · "}{share.content_mode === "frozen" ? (zh ? "冻结" : "frozen") : (zh ? "实时" : "live")}
            {share.revoked_at ? (zh ? " · 已撤销" : " · revoked") : ""}
          </p>
          {share.share_url ? (
            <a href={share.share_url} target="_blank" rel="noreferrer" className="mt-1 block truncate text-xs text-[#0f766e] hover:underline">
              {share.share_url}
            </a>
          ) : (
            <p className="mt-1 text-xs text-amber-700">{zh ? "旧分享没有可管理网址，请重新生成链接。" : "URL unavailable for older shares; regenerate a managed link."}</p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {share.share_url ? (
            <>
              <a
                href={share.share_url}
                target="_blank"
                rel="noreferrer"
                className="rounded-lg border border-[#d1d5db] px-2.5 py-1.5 text-xs font-medium text-[#374151] hover:bg-[#f7f7f8]"
              >
                {t("open")}
              </a>
              <ShareUrlCopy key={share.share_url} value={share.share_url} zh={zh} />
            </>
          ) : null}
          {!share.share_url && !share.revoked_at && !share.password_required ? (
            <button
              type="button"
              onClick={() => void regenerateShareLink()}
              disabled={busy !== null}
              className="rounded-lg border border-[#d1d5db] px-2.5 py-1.5 text-xs font-medium text-[#374151] hover:bg-[#f7f7f8] disabled:cursor-wait disabled:opacity-60"
            >
              {busy === "regenerate" ? t("creating") : (zh ? "重新生成链接" : "Regenerate link")}
            </button>
          ) : null}
          <button
            type="button"
            onClick={async () => {
              setBusy("revoke");
                setError(null);
              try {
                await revokeShare(share.id);
                if (!await onChanged()) setError(shareRefreshError(zh, "revoke"));
              } catch (failure) {
                setError(shareWriteError(failure, zh, "revoke"));
              } finally {
                setBusy(null);
              }
            }}
            disabled={Boolean(share.revoked_at) || busy !== null}
            className="rounded-lg border border-[#d1d5db] px-2.5 py-1.5 text-xs font-medium text-[#374151] hover:bg-[#f7f7f8] disabled:text-[#9ca3af]"
          >
            {share.revoked_at ? t("revoked") : t("revoke")}
          </button>
        </div>
      </div>
      <div className="mt-3 grid gap-2 rounded-lg bg-subtle p-2">
        <p className="text-xs font-medium text-secondary">{share.password_required ? (zh ? "需要分享密码" : "Password required") : (zh ? "任何拥有链接的人" : "Anyone with the link")}</p>
        {!share.revoked_at && share.password_required ? <button type="button" onClick={() => void savePassword(null)} disabled={busy !== null} className="min-h-8 rounded-lg border border-ui px-2.5 text-xs font-medium text-primary disabled:opacity-60">{busy === "password" ? t("saving") : (zh ? "移除密码" : "Remove password")}</button> : null}
        {!share.revoked_at ? <>
          <input type="password" autoComplete="new-password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} placeholder={share.password_required ? (zh ? "新分享密码" : "New share password") : (zh ? "设置分享密码" : "Set share password")} className="rounded-lg border border-ui bg-surface px-2.5 py-1.5 text-sm text-primary" />
          <input type="password" autoComplete="new-password" value={newPasswordConfirm} onChange={(event) => setNewPasswordConfirm(event.target.value)} placeholder={zh ? "确认分享密码" : "Confirm share password"} className="rounded-lg border border-ui bg-surface px-2.5 py-1.5 text-sm text-primary" />
          <button type="button" onClick={() => void savePassword(newPassword)} disabled={busy !== null || !newPassword} className="min-h-8 rounded-lg bg-[var(--text)] px-2.5 text-xs font-medium text-[var(--surface)] disabled:opacity-60">{busy === "password" ? t("saving") : (zh ? "保存密码" : "Save password")}</button>
        </> : null}
      </div>
      <div className="mt-3 grid gap-2">
        <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-2"><label className="min-w-0 text-xs font-medium text-secondary">{t("shareTheme")}<select value={theme} onChange={(event) => setTheme(event.target.value as "light" | "dark")} className="mt-1 block w-full min-w-0 rounded-lg border border-ui bg-surface px-2.5 py-1.5 text-sm"><option value="light">{t("light")}</option><option value="dark">{t("dark")}</option></select></label><label className="min-w-0 text-xs font-medium text-secondary">{t("shareLanguage")}<select value={locale} onChange={(event) => setLocale(event.target.value as "zh-CN" | "en-US")} className="mt-1 block w-full min-w-0 rounded-lg border border-ui bg-surface px-2.5 py-1.5 text-sm"><option value="zh-CN">{t("chinese")}</option><option value="en-US">{t("english")}</option></select></label></div>
        <label className="flex min-h-11 items-center gap-2 text-xs text-secondary"><input type="checkbox" checked={neverExpires} disabled={Boolean(share.revoked_at) || busy !== null} onChange={(event) => { setNeverExpires(event.target.checked); setExpiryError(null); }} />{zh ? "永不过期" : "Never expires"}</label>
        <label className="text-xs font-medium text-[#6b7280]">
          {zh ? "延长有效期" : "Extend expiry"}
          <input
            type="datetime-local"
            ref={expiryInputRef}
            value={expiresAt}
            min={minimumDatetimeLocalValue()}
            aria-invalid={Boolean(expiryError)}
            aria-describedby={expiryError ? expiryErrorId : undefined}
            onChange={(event) => { setExpiresAt(event.target.value); setExpiryError(null); }}
            disabled={Boolean(share.revoked_at) || neverExpires || busy !== null}
            className="mt-1 block w-full rounded-lg border border-[#d1d5db] px-2.5 py-1.5 text-sm text-[#111827] outline-none focus:border-[#10a37f] focus:ring-2 focus:ring-[#10a37f]/10 disabled:bg-[#f7f7f8]"
          />
          {expiryError ? <span id={expiryErrorId} role="alert" className="mt-1 block text-xs text-[var(--danger)]">{expiryError}</span> : null}
        </label>
        <button
          type="button"
          onClick={() => void saveExpiry()}
          disabled={busy !== null || Boolean(share.revoked_at)}
          className="min-h-9 rounded-lg bg-[#111827] px-3 text-xs font-medium text-white disabled:cursor-wait disabled:opacity-60"
        >
          {busy === "save" ? t("saving") : (zh ? "保存有效期" : "Save expiry")}
        </button>
      </div>
      {share.expires_at ? <p className="mt-1 text-xs text-secondary">{zh ? "当前有效期" : "Current expiry"}：{new Date(share.expires_at).toLocaleString(resolvedLocale)}</p> : null}
      {error ? <p className="mt-2 text-xs text-red-700">{error}</p> : null}
    </div>
  );
}

type ShareWriteAction = "create" | "update" | "regenerate" | "revoke" | "preview";

function shareRefreshError(zh: boolean, action: ShareWriteAction): string {
  if (action === "create") {
    return zh
      ? "分享已创建，但列表刷新失败。已生成的链接仍在上方，请刷新列表核对。"
      : "The share was created, but the list could not refresh. The generated link remains above; refresh the list to verify.";
  }
  if (action === "regenerate") {
    return zh
      ? "新链接已生成，但列表刷新失败。请刷新列表核对当前分享状态。"
      : "A new link was generated, but the list could not refresh. Refresh the list to verify the current share state.";
  }
  if (action === "preview") {
    return zh ? "预览结果未确认，请稍后重试。" : "The preview was not confirmed. Try again shortly.";
  }
  return zh
    ? "操作已完成，但列表刷新失败。请刷新列表核对当前分享状态。"
    : "The action completed, but the list could not refresh. Refresh the list to verify the current share state.";
}

function SharePreviewCard({ preview, zh, onNavigate, busy }: { preview: SharePreviewResponse; zh: boolean; onNavigate: (messageId: string) => void; busy: boolean }) {
  const turn = preview.sampled_turn;
  return <div className="rounded-lg border border-ui bg-subtle p-3 text-sm" data-testid="share-preview">
    <p className="font-medium text-primary">{zh ? "访客将看到的内容" : "What visitors will see"}</p>
    <p className="mt-1 text-xs text-secondary">
      {zh ? `${preview.message_count} 条消息，${preview.turn_count} 个轮次` : `${preview.message_count} messages, ${preview.turn_count} turns`}
    {preview.message_count > 0 ? (zh ? " · 按完整轮次抽样核对" : " · inspect one complete turn at a time") : ""}
    </p>
    {preview.description_markdown ? <p className="mt-2 whitespace-pre-wrap text-xs text-secondary">{preview.description_markdown}</p> : null}
    {preview.notebook_scope === "entire_notebook" ? <details className="mt-3 text-xs">
      <summary className="min-h-10 cursor-pointer">{zh ? `包含整本笔记 · ${preview.notebook_block_count ?? 0} 项` : `Entire notebook included · ${preview.notebook_block_count ?? 0} blocks`}</summary>
      {preview.notebook_preview?.map((value, index) => <p key={index} className="my-2 whitespace-pre-wrap break-words">{value}</p>)}
      {preview.notebook_preview_truncated ? <p>{zh ? "此处为有界预览，实际分享整本笔记。" : "This preview is bounded; the entire notebook will be shared."}</p> : null}
    </details> : null}
    {turn ? <div className="mt-2 grid gap-2">{turn.items.map(item => <article key={item.id} className="rounded-md border border-ui bg-surface p-2"><p className="text-[11px] uppercase text-secondary">{item.role}</p><p className="mt-1 line-clamp-6 whitespace-pre-wrap text-xs text-primary">{item.current_version?.display_text || ""}</p></article>)}</div> : <p className="mt-2 text-xs text-secondary">{zh ? "当前范围没有可展示的消息。" : "There are no messages in the selected scope."}</p>}
    {preview.toc?.items.length ? <p className="mt-2 text-xs text-secondary">{zh ? `目录包含 ${preview.toc.items.length} 项` : `${preview.toc.items.length} contents items included`}</p> : null}
    {turn ? <div className="mt-3 flex items-center justify-between gap-2">
      <button type="button" disabled={busy || !turn.previous_anchor_message_id || !preview.has_previous_turn} onClick={() => onNavigate(turn.previous_anchor_message_id!)} className="min-h-9 rounded-md border border-ui px-3 text-xs disabled:opacity-40">{zh ? "上一轮" : "Previous turn"}</button>
      <span className="text-[11px] text-secondary">{zh ? `第 ${turn.start_offset + 1}–${turn.end_offset} 条` : `Messages ${turn.start_offset + 1}–${turn.end_offset}`}</span>
      <button type="button" disabled={busy || !turn.next_anchor_message_id || !preview.has_next_turn} onClick={() => onNavigate(turn.next_anchor_message_id!)} className="min-h-9 rounded-md border border-ui px-3 text-xs disabled:opacity-40">{zh ? "下一轮" : "Next turn"}</button>
    </div> : null}
  </div>;
}

function shareWriteError(failure: unknown, zh: boolean, action: ShareWriteAction): string {
  if (failure instanceof ApiRequestError) {
    if (failure.code === "FROZEN_SHARE_TEXT_ONLY") return zh ? "冻结分享暂不支持附件；请缩小选区或改为跟随原文更新。" : "Frozen shares do not support attachments yet. Select text-only messages or use a live share.";
    if (failure.code === "FROZEN_SHARE_LIMIT") return zh ? "冻结内容超出 5,000 条消息／5,000 个标题／24 MiB 上限，请缩小选区或使用实时分享。" : "The snapshot exceeds 5,000 messages / 5,000 headings / 24 MiB. Select less content or use a live share.";
    if (failure.code === "FROZEN_SHARE_UNSUPPORTED_OPTIONS") return zh ? "冻结分享暂不支持批注、笔记或访客导出；请关闭这些选项。" : "Frozen shares do not support annotations, notes or visitor export. Turn off these options.";
    if (failure.status === 401) return zh ? "登录已过期，请重新登录后继续。" : "Your session expired. Sign in again to continue.";
    if (failure.status === 403) return zh ? "当前权限不允许此操作。" : "Your current permissions do not allow this action.";
    if (failure.status === 404) return zh ? "分享或所属对话已不存在，请刷新列表确认。" : "The share or its conversation is no longer available. Refresh the list to confirm.";
    if (failure.status === 409) return zh ? "分享状态已发生变化，请刷新列表后重试。" : "The share changed elsewhere. Refresh the list before retrying.";
    if (failure.status === 410) return zh ? "此分享已撤销或过期，不能继续修改。" : "This share was revoked or has expired and cannot be changed.";
    if (failure.status === 422) return zh ? "分享设置无效，请检查所选消息、有效期和密码。" : "The share settings are not valid. Check the selected messages, expiry and password.";
    if (failure.status === 429) return zh ? "操作过于频繁，请稍后重试。" : "Too many requests. Try again shortly.";
  }
  if (action === "revoke") {
    return zh
      ? "撤销结果尚未确认。请刷新列表核对后再决定是否重试。"
      : "The revoke result is not confirmed. Refresh the list before deciding whether to retry.";
  }
  return zh
    ? "操作结果尚未确认。请刷新列表核对后再决定是否重试。"
    : "The action result is not confirmed. Refresh the list before deciding whether to retry.";
}

function PrivacyToggle({ label, checked, disabled = false, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: (value: boolean) => void }) {
  return (
    <label className="flex min-h-9 items-center justify-between gap-3 text-sm text-primary">
      <span>{label}</span>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} className="h-4 w-4 shrink-0 accent-[var(--accent)] disabled:opacity-50" />
    </label>
  );
}

function ShareUrlCopy({ value, zh }: { value: string; zh: boolean }) {
  const clipboard = useClipboardCopy(value);
  return <div className="min-w-0">
    <button type="button" disabled={clipboard.state === "copying"} onClick={() => void clipboard.copy()}
      className="min-h-11 rounded-lg border border-ui bg-surface px-3 text-xs font-medium text-primary disabled:opacity-60">
      {clipboard.state === "copying" ? (zh ? "正在复制…" : "Copying…") : clipboard.state === "copied" ? (zh ? "已复制链接" : "Link copied") : (zh ? "复制链接" : "Copy link")}
    </button>
    {clipboard.state === "copied" ? <span className="sr-only" role="status">{zh ? "分享链接已复制。" : "Share link copied."}</span> : null}
    {clipboard.state === "failed" ? <label className="mt-2 block text-xs text-secondary" role="status">
      {zh ? "无法自动复制，请手动复制完整链接。" : "Automatic copying failed. Copy the full link manually."}
      <textarea ref={clipboard.manualRef} readOnly value={value} rows={3} className="mt-1 block w-full rounded-md border border-ui bg-surface p-2 text-sm text-primary" />
    </label> : null}
  </div>;
}

function toDatetimeLocalValue(value?: string | null): string {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "";
  }
  const offsetDate = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return offsetDate.toISOString().slice(0, 16);
}

function expiryValue(mode: "7d" | "30d" | "never" | "custom", customValue: string): string | null {
  if (mode === "never") return null;
  if (mode === "custom") return new Date(customValue).toISOString();
  const days = mode === "7d" ? 7 : 30;
  return new Date(Date.now() + days * 24 * 60 * 60 * 1000).toISOString();
}

function minimumDatetimeLocalValue(): string {
  const date = new Date(Date.now() + 60_000);
  const offsetDate = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return offsetDate.toISOString().slice(0, 16);
}

function validateFutureExpiry(value: string): { ok: true } | { ok: false; zh: string; en: string } {
  if (!value) return { ok: false, zh: "请选择到期时间。选择“永不过期”可不设置日期。", en: "Choose an expiry time, or select “Never” to keep the share permanent." };
  const date = new Date(value);
  const parts = value.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/);
  const actual = [date.getFullYear(), date.getMonth() + 1, date.getDate(), date.getHours(), date.getMinutes(), date.getSeconds()];
  if (Number.isNaN(date.getTime()) || !parts || actual.some((part, index) => part !== Number(parts[index + 1] ?? 0)))
    return { ok: false, zh: "到期时间格式无效或该本地时间不存在。", en: "The expiry time is invalid or does not exist in your local timezone." };
  if (date.getTime() <= Date.now()) return { ok: false, zh: "到期时间必须晚于当前时间。", en: "The expiry time must be in the future." };
  return { ok: true };
}
