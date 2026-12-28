"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { liveQuery } from "dexie";
import { usePathname } from "next/navigation";
import { offlineDb } from "../lib/offline-db";
import { ApiRequestError, resolveArchivePreferenceAdoption as saveArchivePreferenceChoice } from "../lib/api";
import { effectivePreferences, flushPreferenceSync, initializePreferenceState, mergePreferenceSnapshot, queuePreferenceChanges, readPreferenceState, resolvePreferenceConflict, type PreferenceSyncState } from "../lib/preference-sync";
import { SERVER_SESSION_CHANGED } from "../lib/server-session";
import { resolveLocale, translate, type ResolvedLocale, type TranslationKey } from "../lib/i18n";
import type {
  ArchivePreferenceAdoptionRead,
  ArchivePreferenceDecision,
  ConversationSortMode,
  NavigationSort,
  LocaleMode,
  ProjectSortMode,
  ReaderDensityMode,
  ReaderWidthMode,
  SectionTocMode,
  SortDirection,
  ThemeMode,
  UserPreferenceRead,
  UserPreferenceUpdate,
  PreferenceField,
} from "../lib/types";

export const recommendedNavigation: NavigationSort = { all: { mode: "content_updated", direction: "desc" }, project_default: { mode: "imported", direction: "desc" }, unclassified: { mode: "imported", direction: "desc" }, blocks: "projects_first" };
function navigationOf(value: UserPreferenceRead): NavigationSort { return value.navigation_sort ?? { ...recommendedNavigation, all: { mode: value.conversation_sort_mode, direction: value.conversation_sort_direction }, project_default: { mode: value.conversation_sort_mode, direction: value.conversation_sort_direction }, unclassified: { mode: value.conversation_sort_mode, direction: value.conversation_sort_direction } }; }
type PreferencesContextValue = {
  navigationSort: NavigationSort;
  setNavigationSort: (value: NavigationSort, projects?: { mode: ProjectSortMode; direction: SortDirection }) => Promise<void>;
  themeMode: ThemeMode;
  localeMode: LocaleMode;
  readerWidthMode: ReaderWidthMode;
  readerDensityMode: ReaderDensityMode;
  readerFontSizePx: number;
  sectionTocMode: SectionTocMode;
  conversationSortMode: ConversationSortMode;
  conversationSortDirection: SortDirection;
  projectSortMode: ProjectSortMode;
  projectSortDirection: SortDirection;
  readerDefaultFocus: boolean;
  annotationDefaultPosition: "floating" | "docked";
  preferenceSync: PreferenceSyncState | null;
  preferenceStorageError: boolean;
  archivePreferenceAdoptions: ArchivePreferenceAdoptionRead[];
  resolveArchivePreferenceAdoption: (id: string, decision: ArchivePreferenceDecision) => Promise<void>;
  retryPreferenceSync: () => Promise<void>;
  persistPreferenceDraft: () => Promise<void>;
  resolvePreference: (field: PreferenceField, choice: "local" | "server", revision: number, sequence: number) => Promise<void>;
  resolvedTheme: "light" | "dark";
  resolvedLocale: ResolvedLocale;
  setThemeMode: (mode: ThemeMode) => Promise<void>;
  setLocaleMode: (mode: LocaleMode) => Promise<void>;
  setReaderWidthMode: (mode: ReaderWidthMode) => Promise<void>;
  setReaderDensityMode: (mode: ReaderDensityMode) => Promise<void>;
  setReaderFontSizePx: (size: number) => Promise<void>;
  setSectionTocMode: (mode: SectionTocMode) => Promise<void>;
  setConversationSort: (mode: ConversationSortMode, direction: SortDirection) => Promise<void>;
  setProjectSort: (mode: ProjectSortMode, direction: SortDirection) => Promise<void>;
  setReaderDefaultFocus: (value: boolean) => Promise<void>;
  setAnnotationDefaultPosition: (value: "floating" | "docked") => Promise<void>;
  t: (key: TranslationKey, values?: Record<string, string | number>) => string;
};

const PreferencesContext = createContext<PreferencesContextValue | null>(null);
const READER_LAYOUT_WILL_CHANGE_EVENT = "chat-reader:reader-layout-will-change";
const READER_LAYOUT_DID_CHANGE_EVENT = "chat-reader:reader-layout-did-change";

export function PreferencesProvider({
  children,
  initialPreferences,
  initialLocale,
}: {
  children: React.ReactNode;
  initialPreferences: UserPreferenceRead;
  initialLocale: ResolvedLocale;
}) {
  const [navigationSort, setNavigationSortState] = useState(() => navigationOf(initialPreferences));
  const [themeMode, setThemeModeState] = useState<ThemeMode>(initialPreferences.theme_mode);
  const [localeMode, setLocaleModeState] = useState<LocaleMode>(initialPreferences.locale_mode);
  const [readerWidthMode, setReaderWidthModeState] = useState<ReaderWidthMode>(initialPreferences.reader_width_mode ?? "standard");
  const [readerDensityMode, setReaderDensityModeState] = useState<ReaderDensityMode>(initialPreferences.reader_density_mode ?? "comfortable");
  const [readerFontSizePx, setReaderFontSizePxState] = useState(initialPreferences.reader_font_size_px ?? 17);
  const [sectionTocMode, setSectionTocModeState] = useState<SectionTocMode>(initialPreferences.section_toc_mode ?? "visible");
  const [conversationSortMode, setConversationSortMode] = useState<ConversationSortMode>(initialPreferences.conversation_sort_mode ?? "recent_read");
  const [conversationSortDirection, setConversationSortDirection] = useState<SortDirection>(initialPreferences.conversation_sort_direction ?? "desc");
  const [projectSortMode, setProjectSortMode] = useState<ProjectSortMode>(initialPreferences.project_sort_mode ?? "recent_read");
  const [projectSortDirection, setProjectSortDirection] = useState<SortDirection>(initialPreferences.project_sort_direction ?? "desc");
  const [readerDefaultFocus, setReaderDefaultFocusState] = useState(initialPreferences.reader_default_focus ?? false);
  const [annotationDefaultPosition, setAnnotationDefaultPositionState] = useState(initialPreferences.annotation_default_position ?? "floating");
  const [preferenceSync, setPreferenceSync] = useState<PreferenceSyncState | null>(null);
  const [preferenceStorageError, setPreferenceStorageError] = useState(false);
  const [bootAttempt, setBootAttempt] = useState(0);
  const unpersisted = useRef<UserPreferenceUpdate>({});
  const pathname = usePathname() ?? "/";
  const privatePage = !/^\/(?:share|login|register|verify-email|reset-password|password-reset|account-upgrade)(?:\/|$)/.test(pathname);
  const preferencesRef = useRef<UserPreferenceRead>(initialPreferences);
  const [systemDark, setSystemDark] = useState(false);
  const publicAccountPage = /^\/(?:login|register|verify-email|reset-password|password-reset|account-upgrade)(?:\/|$)/.test(pathname);
  // Public account pages follow this device, without reading another account's
  // stored appearance or requiring an authenticated preference write.
  const resolvedTheme = publicAccountPage || themeMode === "system" ? (systemDark ? "dark" : "light") : themeMode;
  const resolvedLocale = localeMode === "auto" ? initialLocale : resolveLocale(localeMode);

  useEffect(() => {
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const sync = () => setSystemDark(media.matches);
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = resolvedTheme;
    document.documentElement.lang = resolvedLocale;
    document.documentElement.style.colorScheme = resolvedTheme;
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", resolvedTheme === "dark" ? "#202120" : "#f7f7f5");
  }, [resolvedLocale, resolvedTheme]);

  const applyPreferences = useCallback((fresh: UserPreferenceRead) => {
      fresh = { ...fresh, ...unpersisted.current };
      const previous = preferencesRef.current;
      const changedLayout = previous.reader_width_mode !== fresh.reader_width_mode || previous.reader_density_mode !== fresh.reader_density_mode || previous.reader_font_size_px !== fresh.reader_font_size_px;
      const transitionId = crypto.randomUUID();
      if (changedLayout) window.dispatchEvent(new CustomEvent(READER_LAYOUT_WILL_CHANGE_EVENT, { detail: transitionId }));
      preferencesRef.current = fresh;
      setNavigationSortState(navigationOf(fresh));
      setThemeModeState(fresh.theme_mode);
      setLocaleModeState(fresh.locale_mode);
      setReaderWidthModeState(fresh.reader_width_mode ?? "standard");
      setReaderDensityModeState(fresh.reader_density_mode ?? "comfortable");
      setReaderFontSizePxState(fresh.reader_font_size_px ?? 17);
      setSectionTocModeState(fresh.section_toc_mode ?? "visible");
      setConversationSortMode(fresh.conversation_sort_mode ?? "recent_read");
      setConversationSortDirection(fresh.conversation_sort_direction ?? "desc");
      setProjectSortMode(fresh.project_sort_mode ?? "recent_read");
      setProjectSortDirection(fresh.project_sort_direction ?? "desc");
      setReaderDefaultFocusState(fresh.reader_default_focus ?? false);
      setAnnotationDefaultPositionState(fresh.annotation_default_position ?? "floating");
      if (changedLayout) window.requestAnimationFrame(() => window.requestAnimationFrame(() => window.dispatchEvent(new CustomEvent(READER_LAYOUT_DID_CHANGE_EVENT, { detail: transitionId }))));
  }, []);

  useEffect(() => {
    if (!privatePage) return;
    let active = true;
    let readGeneration = 0;
    const db = offlineDb;
    const subscription = liveQuery(() => readPreferenceState(db)).subscribe({ next: () => {
      // An observable notification is an invalidation, not a committed receipt.
      // Read behind pending writes so an optimistic/late bootstrap snapshot
      // cannot replace the account preferences already confirmed by the server.
      // Retire overlapping reads and preserve this subscription's account handle.
      const generation = ++readGeneration;
      void db.transaction("r", db.settings, () => readPreferenceState(db)).then((state) => {
        if (!active || generation !== readGeneration || !state) return;
        setPreferenceSync(state); applyPreferences(effectivePreferences(state));
      }).catch(() => { if (active && generation === readGeneration) setPreferenceStorageError(true); });
    }, error: () => { if (active) setPreferenceStorageError(true); } });
    void initializePreferenceState(initialPreferences).then(async () => {
      if (active) { setPreferenceStorageError(false); await flushPreferenceSync({ refresh: true }); }
    }).catch(() => { if (active) setPreferenceStorageError(true); });
    return () => { active = false; readGeneration += 1; subscription.unsubscribe(); };
  }, [applyPreferences, initialPreferences, privatePage, bootAttempt]);

  useEffect(() => {
    if (!privatePage) return;
    const refresh = () => { if (document.visibilityState === "visible") void flushPreferenceSync({ refresh: true }).catch(() => setPreferenceStorageError(true)); };
    window.addEventListener("online", refresh); window.addEventListener("focus", refresh); document.addEventListener("visibilitychange", refresh);
    window.addEventListener(SERVER_SESSION_CHANGED, refresh);
    return () => { window.removeEventListener("online", refresh); window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh); window.removeEventListener(SERVER_SESSION_CHANGED, refresh); };
  }, [privatePage]);

  useEffect(() => {
    if (!privatePage || !preferenceSync || preferenceSync.attempts >= 5 || preferenceSync.error === "AUTH" || preferenceSync.error === "INVALID") return;
    if (!preferenceSync.error && !preferenceSync.flight && !Object.keys(preferenceSync.changes).some((key) => !preferenceSync.conflicts[key as PreferenceField])) return;
    const timer = setTimeout(() => { void flushPreferenceSync({ refresh: Boolean(preferenceSync.error && !preferenceSync.flight) }).catch(() => setPreferenceStorageError(true)); }, preferenceSync.attempts ? Math.max(0, (preferenceSync.retryAfter ?? 0) - Date.now()) : 200);
    return () => clearTimeout(timer);
  }, [preferenceSync, privatePage]);

  const applyLocalUpdate = useCallback((input: UserPreferenceUpdate) => {
    const next: UserPreferenceRead = {
      ...preferencesRef.current,
      ...input,
    };
    applyPreferences(next);
    return next;
  }, [applyPreferences]);

  const syncPreferenceUpdate = useCallback(async (input: UserPreferenceUpdate) => {
    Object.assign(unpersisted.current, input);
    applyLocalUpdate(input);
    try {
      await queuePreferenceChanges(input);
      for (const key of Object.keys(input) as PreferenceField[]) if (unpersisted.current[key] === input[key]) delete unpersisted.current[key];
      setPreferenceStorageError(false);
    } catch {
      setPreferenceStorageError(true);
    }
  }, [applyLocalUpdate]);

  const retryPreferenceSync = useCallback(async () => {
    try {
      await initializePreferenceState(initialPreferences);
      if (Object.keys(unpersisted.current).length) await syncPreferenceUpdate({ ...unpersisted.current });
      await flushPreferenceSync({ refresh: true, retry: true });
      setBootAttempt((value) => value + 1);
    } catch { setPreferenceStorageError(true); }
  }, [initialPreferences, syncPreferenceUpdate]);
  const archivePreferenceAdoptions = preferenceSync?.server.archive_preference_adoptions ?? [];
  const resolveArchivePreferenceAdoption = useCallback(async (id: string, decision: ArchivePreferenceDecision) => {
    await flushPreferenceSync({ refresh: true, retry: true });
    const state = await readPreferenceState();
    if (!state || state.error || state.flight || Object.keys(state.changes).length) {
      throw new Error(resolvedLocale === "zh-CN"
        ? "请先联网并同步当前偏好；未解决的本机偏好变更不会被覆盖。"
        : "Connect and sync your current preferences first. Unsynced local changes will not be overwritten.");
    }
    const fresh = await saveArchivePreferenceChoice(id, decision);
    await mergePreferenceSnapshot(fresh);
    setPreferenceStorageError(false);
  }, [resolvedLocale]);
  const persistPreferenceDraft = useCallback(async () => {
    if (!Object.keys(unpersisted.current).length) return;
    await initializePreferenceState(initialPreferences);
    await syncPreferenceUpdate({ ...unpersisted.current });
    if (Object.keys(unpersisted.current).length) throw new Error(resolvedLocale === "zh-CN" ? "本机偏好尚未保存，请先重试偏好保存，再退出。" : "Local preferences are not saved. Retry saving them before signing out.");
  }, [initialPreferences, resolvedLocale, syncPreferenceUpdate]);
  useEffect(() => {
    if (!preferenceStorageError || !Object.keys(unpersisted.current).length) return;
    const protect = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", protect);
    return () => window.removeEventListener("beforeunload", protect);
  }, [preferenceStorageError]);

  const syncReaderLayoutPreference = useCallback((input: UserPreferenceUpdate) => {
    return syncPreferenceUpdate(input);
  }, [syncPreferenceUpdate]);

  const setThemeMode = useCallback(async (mode: ThemeMode) => {
    await syncPreferenceUpdate({ theme_mode: mode });
  }, [syncPreferenceUpdate]);
  const setLocaleMode = useCallback(async (mode: LocaleMode) => {
    await syncPreferenceUpdate({ locale_mode: mode });
  }, [syncPreferenceUpdate]);
  const setReaderWidthMode = useCallback(async (mode: ReaderWidthMode) => {
    await syncReaderLayoutPreference({ reader_width_mode: mode });
  }, [syncReaderLayoutPreference]);
  const setReaderDensityMode = useCallback(async (mode: ReaderDensityMode) => {
    await syncReaderLayoutPreference({ reader_density_mode: mode });
  }, [syncReaderLayoutPreference]);
  const setReaderFontSizePx = useCallback(async (size: number) => {
    await syncReaderLayoutPreference({ reader_font_size_px: Math.max(15, Math.min(22, Math.round(size))) });
  }, [syncReaderLayoutPreference]);
  const setSectionTocMode = useCallback(async (mode: SectionTocMode) => {
    await syncPreferenceUpdate({ section_toc_mode: mode });
  }, [syncPreferenceUpdate]);
  const setConversationSort = useCallback(async (mode: ConversationSortMode, direction: SortDirection) => {
    await syncPreferenceUpdate({ conversation_sort_mode: mode, conversation_sort_direction: direction });
  }, [syncPreferenceUpdate]);
  const setProjectSort = useCallback(async (mode: ProjectSortMode, direction: SortDirection) => {
    await syncPreferenceUpdate({ project_sort_mode: mode, project_sort_direction: direction });
  }, [syncPreferenceUpdate]);
  const setReaderDefaultFocus = useCallback((value: boolean) => syncPreferenceUpdate({ reader_default_focus: value }), [syncPreferenceUpdate]);
  const setAnnotationDefaultPosition = useCallback((value: "floating" | "docked") => syncPreferenceUpdate({ annotation_default_position: value }), [syncPreferenceUpdate]);

  const setNavigationSort = useCallback((value: NavigationSort, projects?: { mode: ProjectSortMode; direction: SortDirection }) => syncPreferenceUpdate({
    navigation_sort: value, ...(projects ? { project_sort_mode: projects.mode, project_sort_direction: projects.direction } : {}),
  }), [syncPreferenceUpdate]);

  const value = useMemo<PreferencesContextValue>(() => ({
    navigationSort, setNavigationSort,
    themeMode,
    localeMode,
    readerWidthMode,
    readerDensityMode,
    readerFontSizePx,
    sectionTocMode,
    conversationSortMode,
    conversationSortDirection,
    projectSortMode,
    projectSortDirection,
    readerDefaultFocus, annotationDefaultPosition, preferenceSync, preferenceStorageError, retryPreferenceSync, persistPreferenceDraft,
    archivePreferenceAdoptions, resolveArchivePreferenceAdoption,
    resolvePreference: resolvePreferenceConflict, setReaderDefaultFocus, setAnnotationDefaultPosition,
    resolvedTheme,
    resolvedLocale,
    setThemeMode,
    setLocaleMode,
    setReaderWidthMode,
    setReaderDensityMode,
    setReaderFontSizePx,
    setSectionTocMode,
    setConversationSort,
    setProjectSort,
    t: (key, values) => translate(resolvedLocale, key, values),
  }), [navigationSort, setNavigationSort, conversationSortDirection, conversationSortMode, localeMode, projectSortDirection, projectSortMode, readerDensityMode, readerFontSizePx, readerWidthMode, resolvedLocale, resolvedTheme, sectionTocMode, setConversationSort, setLocaleMode, setProjectSort, setReaderDensityMode, setReaderFontSizePx, setReaderWidthMode, setSectionTocMode, setThemeMode, themeMode, readerDefaultFocus, annotationDefaultPosition, preferenceSync, preferenceStorageError, retryPreferenceSync, persistPreferenceDraft, setReaderDefaultFocus, setAnnotationDefaultPosition, archivePreferenceAdoptions, resolveArchivePreferenceAdoption]);

  return <PreferencesContext.Provider value={value}>
    <ArchivePreferenceAdoptionNotice visible={privatePage} />
    {children}
  </PreferencesContext.Provider>;
}

function ArchivePreferenceAdoptionNotice({ visible }: { visible: boolean }) {
  const { archivePreferenceAdoptions, resolvedLocale, resolveArchivePreferenceAdoption } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [busy, setBusy] = useState<ArchivePreferenceDecision | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const regionRef = useRef<HTMLElement>(null);
  const pending = archivePreferenceAdoptions[0];
  const category = pending?.skill_category;
  const skillLabel = category && ({
    EXPORT_CONTEXT: zh ? "接续上下文" : "Continue context",
    CONVERSATION_RESCUE: zh ? "转换格式" : "Convert format",
    CONTEXT_MAINTENANCE: zh ? "维护上下文" : "Maintain context",
  })[category];
  const names = pending?.skill_names;
  const fallback = zh ? "系统默认" : "System default";
  const skillName = names && (names.en === names["zh-CN"] ? names.en :
    `中文 · ${names["zh-CN"] ?? fallback} / English · ${names.en ?? fallback}`);
  const pendingDate = pending ? new Date(pending.created_at) : null;
  const pendingDateLabel = pendingDate && !Number.isNaN(pendingDate.getTime())
    ? new Intl.DateTimeFormat(zh ? "zh-CN" : "en-US", { dateStyle: "medium", timeStyle: "short" }).format(pendingDate)
    : "";

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(""), 5000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  async function decide(decision: ArchivePreferenceDecision) {
    if (!pending || busy) return;
    setBusy(decision);
    setError("");
    setNotice("");
    try {
      await resolveArchivePreferenceAdoption(pending.id, decision);
      setNotice(decision === "adopt_skill"
        ? (zh ? "已应用归档中的 Skill 选择。" : "Archived Skill selection applied.")
        : decision === "adopt"
          ? (zh ? "已应用归档偏好。" : "Archived preferences applied.")
          : (zh ? "已保留当前设置。" : "Current settings kept."));
      window.requestAnimationFrame(() => regionRef.current?.focus());
    } catch (caught) {
      if (decision === "adopt_skill" && caught instanceof ApiRequestError && [403, 409].includes(caught.status)) {
        setError(zh
          ? "该 Skill 已变化或不可用。请保留当前设置，稍后在 Skill 设置中重新选择。"
          : "This Skill changed or is unavailable. Keep your current settings and choose a Skill in settings later.");
      } else setError(caught instanceof Error
        ? caught.message
        : (zh ? "保存选择失败，请重试。" : "Could not save your choice. Try again."));
    } finally {
      setBusy(null);
    }
  }

  if (!visible || (!pending && !notice)) return null;
  return (
    <aside
      ref={regionRef}
      tabIndex={-1}
      className="border-b border-ui bg-raised px-4 py-3 outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--focus)]"
      aria-label={zh ? "归档偏好选择" : "Archive preference choice"}
      aria-busy={Boolean(busy)}
    >
      <div className="mx-auto flex max-w-7xl flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-x-6">
        {pending ? (
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <p className="text-sm font-medium text-primary">
                {category
                  ? (zh ? `是否更换「${skillLabel}」的 Skill？` : `Change the Skill for ${skillLabel}?`)
                  : (zh ? "有一组归档偏好待你确认" : "Archived preferences need your decision")}
              </p>
              <p className="text-xs text-secondary">
                {zh
                  ? `待确认 ${archivePreferenceAdoptions.length} 份`
                  : `${archivePreferenceAdoptions.length} decision${archivePreferenceAdoptions.length === 1 ? "" : "s"} pending`}
                {archivePreferenceAdoptions.length > 1 ? (zh ? " · 从最早的一份开始" : " · oldest first") : ""}
                {pendingDateLabel ? ` · ${pendingDateLabel}` : ""}
              </p>
            </div>
            {category ? (
              <p className="mt-1 break-words text-sm leading-relaxed text-secondary [overflow-wrap:anywhere]">
                {zh ? "归档选择了 " : "The archive uses "}<bdi className="font-medium text-primary">{skillName}</bdi>
                {zh ? "。其他类别和阅读偏好保持不变。" : ". Other categories and reading preferences stay unchanged."}
              </p>
            ) : <p className="mt-1 text-sm leading-relaxed text-secondary">
              {zh
                ? "当前设置未被覆盖。应用会更新主题、语言、导航、阅读显示和排序偏好；不会更改对话、笔记或管理员设置。"
                : "Your settings are unchanged. Applying updates appearance, language, navigation, reading and sorting preferences—not conversations, notes or administrator settings."}
            </p>}
            {notice ? (
              <p role="status" aria-live="polite" className="mt-1 text-sm font-medium text-secondary">
                {notice}
              </p>
            ) : null}
          </div>
        ) : (
          <p role="status" aria-live="polite" className="text-sm text-secondary">
            {notice}
          </p>
        )}
        {pending ? (
          <div className="flex w-full shrink-0 flex-col gap-2 sm:w-auto sm:flex-row">
            <button
              type="button"
              className="btn-primary min-h-11 w-full px-4 text-sm sm:w-auto"
              disabled={Boolean(busy)}
              aria-busy={busy === "adopt" || busy === "adopt_skill"}
              onClick={() => void decide(category ? "adopt_skill" : "adopt")}
            >
              {busy === "adopt" || busy === "adopt_skill" ? (zh ? "正在应用…" : "Applying…")
                : category ? (zh ? "使用归档 Skill" : "Use archived Skill") : (zh ? "应用归档偏好" : "Apply archived preferences")}
            </button>
            <button
              type="button"
              className="btn-secondary min-h-11 w-full px-4 text-sm sm:w-auto"
              disabled={Boolean(busy)}
              aria-busy={busy === "keep"}
              onClick={() => void decide("keep")}
            >
              {busy === "keep" ? (zh ? "正在保存…" : "Saving…") : (zh ? "保留当前设置" : "Keep current settings")}
            </button>
          </div>
        ) : null}
      </div>
      {error ? <p role="alert" className="mx-auto mt-2 max-w-7xl text-sm text-[var(--danger)]">{error}</p> : null}
    </aside>
  );
}

export function usePreferences(): PreferencesContextValue {
  const value = useContext(PreferencesContext);
  if (!value) throw new Error("usePreferences must be used within PreferencesProvider");
  return value;
}

export function useTranslations() {
  return usePreferences().t;
}
