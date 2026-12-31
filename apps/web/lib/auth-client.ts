import {
  activateProtectedOfflineData,
  captureProtectedOfflineStorageContext,
  lockProtectedOfflineData,
  getActiveOfflineStorageContext,
  readPersistedOfflineUserId,
  type OfflineStorageContext,
  offlineDb,
} from "./offline-db";
import {
  disableOfflineShellAfterIdentityFailure,
  persistOfflineShellIdentity,
} from "./offline-shell";
import { authorizeOfflineAccess, authenticationGeneration, notifyAuthenticationFailure, captureOfflineAccess, assertOfflineAccess } from "./offline-access";
import { deviceTrusted, setDeviceTrusted } from "./offline-device-trust";
import { canUseServer, observeSessionResponse, pauseServerSession, serverSession, setServerSession } from "./server-session";
import { resetOfflineSearch } from "./offline-search";
import { freezeOfflineWrites } from "./offline-write-guard";
import { OfflinePendingChangedError, readOfflinePending } from "./offline-pending";
import { readSignoutCleanupStatus, rememberSignoutCleanup, retrySignoutCleanup, SignoutCleanupPendingError } from "./signout-cleanup";

export { AUTH_UNAUTHORIZED_EVENT } from "./offline-access";
export const ACCOUNT_CAPABILITIES_CHANGED_EVENT = "chat-reader:account-capabilities-changed";
const OFFLINE_LEASE_KEY = "chat-reader:authenticated-offline-until";
const OFFLINE_LEASE_USER_KEY = "chat-reader:authenticated-offline-user";
const OFFLINE_LOCKED_USERS_KEY = "chat-reader:offline-locked-users-v1";
export const AUTH_OFFLINE_IDENTITY_STORAGE_KEY = OFFLINE_LEASE_USER_KEY;
const SESSION_PRESENCE_COOKIE = "chat_reader_session_present";
export const AUTH_REQUEST_TIMEOUT_MS = 10_000;

export type AuthSessionState = {
  authenticated: boolean;
  principal_id: string | null;
  user_id: string | null;
  inactivity_expires_at: string | null;
  failure_reason?: string | null;
  auth_mode: "single_password" | "multi_account" | "pending_approval" | "pending_verification";
  email: string | null;
  display_name: string | null;
  role: "ADMIN" | "USER" | null;
  registration_mode: RegistrationMode;
  password_reset_available: boolean;
  email_verification_required?: boolean;
  approval_required?: boolean;
  verification_delivery?: "sent" | "failed" | null;
};

export type RegistrationMode = "CLOSED" | "INVITE_ONLY" | "OPEN";

export type AuthSetupState = {
  setup_required: boolean;
  registration_mode: RegistrationMode;
  login_admission?: boolean;
};

export class AuthRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "AuthRequestError";
  }
}

let sessionRead: Promise<AuthSessionState> | null = null;
let sessionSnapshot: AuthSessionState | null = null;
let sessionReadAt = 0;
let sessionVersion = 0;
export function forgetAuthSession(): void {
  sessionVersion += 1; sessionRead = null; sessionSnapshot = null; sessionReadAt = 0;
}
export async function readAuthSession(signal?: AbortSignal, maxAge = 0): Promise<AuthSessionState> {
  signal?.throwIfAborted();
  if (serverSession().status === "verified" && sessionSnapshot?.authenticated && Date.now() - sessionReadAt < maxAge
    && Date.parse(sessionSnapshot.inactivity_expires_at ?? "") > Date.now()) {
    const current = serverSession();
    return current.status === "verified" && current.userId === (sessionSnapshot.user_id ?? sessionSnapshot.principal_id)
      && current.expiresAt > Date.parse(sessionSnapshot.inactivity_expires_at ?? "")
      ? { ...sessionSnapshot, inactivity_expires_at: new Date(current.expiresAt).toISOString() } : sessionSnapshot;
  }
  if (!sessionRead) {
    const version = sessionVersion;
    const request = authRequest<AuthSessionState>("/api/auth/session").then((session) => {
      if (typeof session?.authenticated !== "boolean" || (session.authenticated && !session.user_id && !session.principal_id)) {
        throw new AuthRequestError("Invalid authentication response.", 502);
      }
      if (version === sessionVersion) { sessionSnapshot = session; sessionReadAt = Date.now(); }
      return session;
    });
    sessionRead = request;
    void request.finally(() => { if (sessionRead === request) sessionRead = null; }).catch(() => undefined);
  }
  const session = await sessionRead;
  signal?.throwIfAborted();
  return session;
}

export async function readAuthSetup(): Promise<AuthSetupState> {
  return authRequest<AuthSetupState>("/api/auth/setup/status");
}

function delayLoginPoll(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted();
    const cancel = () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, ms);
    signal.addEventListener("abort", cancel, { once: true });
  });
}

// This advisory queue carries no account, password or session. Only the
// existing, single password POST can create a session or count an attempt.
export async function waitForLoginAdmission(signal: AbortSignal, onWait: () => void): Promise<() => void> {
  const until = Date.now() + 6 * 60_000;
  const version = sessionVersion;
  let place: string | undefined;
  const check = () => {
    signal.throwIfAborted();
    if (Date.now() >= until || version !== sessionVersion) throw new AuthRequestError("Login wait ended.", 503);
  };
  try {
    while (true) {
      check();
      const response = await fetch("/api/auth/login/admission", {
        method: "POST", cache: "no-store", credentials: "omit", redirect: "error",
        headers: place ? { "X-Login-Place": place } : {},
        signal: AbortSignal.any([signal, AbortSignal.timeout(Math.max(1, Math.min(AUTH_REQUEST_TIMEOUT_MS, until - Date.now())))]),
      });
      if (!response.ok) throw new AuthRequestError("Login wait unavailable.", response.status);
      const state = await response.json();
      // The final local cleanup check also yields to other tabs. Revalidate
      // the same generation after it, immediately before sending credentials.
      if (state?.ready === true) {
        place = undefined;
        check();
        return check;
      }
      if (state?.ready !== false || typeof state.place !== "string" || !/^[\w-]{32}$/.test(state.place)
        || (place && state.place !== place) || !Number.isInteger(state.wait_ms)
        || state.wait_ms < 400 || state.wait_ms > 20_000) {
        throw new AuthRequestError("Invalid login wait response.", 502);
      }
      const first = !place;
      place = state.place;
      check();
      if (first) onWait();
      await delayLoginPoll(Math.min(state.wait_ms, until - Date.now()), signal);
    }
  } finally {
    if (place) {
      // Allow pagehide to release the place even after the poll was aborted.
      // A lost cancellation expires server-side and must never hold up the UI.
      void fetch("/api/auth/login/admission", {
        method: "DELETE", cache: "no-store", credentials: "omit", redirect: "error",
        headers: { "X-Login-Place": place }, keepalive: true, signal: AbortSignal.timeout(3000),
      }).catch(() => undefined);
    }
  }
}

export async function loginWithPassword(email: string, password: string): Promise<AuthSessionState> {
  // The private boundary initializes local storage after navigation. A local
  // cache failure must not turn an accepted password into a failed login.
  forgetAuthSession();
  const version = sessionVersion;
  const session = await authMutation<AuthSessionState>("/api/auth/login", { email, password });
  if (session.authenticated && version === sessionVersion) {
    const cleanup = await readSignoutCleanupStatus();
    // The scan yields to the browser. A logout or a newer login may have
    // invalidated this response even after the password request completed.
    if (version !== sessionVersion || cleanup.status !== "clear") return session;
    const userId = resolveSessionUserId(session);
    writeLockedOfflineUsers(lockedOfflineUsers().filter(id => id !== userId));
    // Explicit credentials can select B while A remains locally locked.
    // Do not clear A's lock or open either database until the boundary verifies.
    rememberOfflineLease(session.inactivity_expires_at, userId);
  }
  return session;
}

export async function registerAccount(input: {
  email: string;
  password: string;
  confirmPassword: string;
  invitationToken?: string;
}): Promise<AuthSessionState> {
  const session = await authMutation<AuthSessionState>("/api/auth/register", {
    email: input.email,
    password: input.password,
    confirm_password: input.confirmPassword,
    invitation_token: input.invitationToken || undefined,
  });
  if (session.authenticated) rememberOfflineLease(session.inactivity_expires_at, resolveSessionUserId(session));
  return session;
}

export async function upgradeLegacyAccount(input: {
  currentPassword: string;
  email: string;
  displayName?: string;
}): Promise<void> {
  await authMutation<void>("/api/auth/setup/upgrade", {
    current_password: input.currentPassword,
    email: input.email,
    display_name: input.displayName || undefined,
  });
  await clearBrowserAuthenticationState();
}

export async function requestPasswordReset(email: string): Promise<void> {
  await authMutation<void>("/api/auth/password-reset/request", { email });
}

export async function requestEmailVerification(email: string, password: string): Promise<void> {
  return authMutation<void>("/api/auth/email-verification/request", { email, password });
}

export async function confirmEmailVerification(token: string): Promise<{ verified: boolean; approval_required: boolean }> {
  return authMutation("/api/auth/email-verification/confirm", { token });
}

export type PendingEmailChange = { target_email: string; expires_at: string };
export type EmailChangeState = { pending: PendingEmailChange | null; email_delivery_available: boolean };

export function readEmailChange(): Promise<EmailChangeState> {
  return authRequest("/api/auth/email-change");
}

export function requestEmailChange(newEmail: string, currentPassword: string): Promise<PendingEmailChange> {
  return authMutation("/api/auth/email-change/request", { new_email: newEmail, current_password: currentPassword });
}

export function cancelEmailChange(): Promise<void> {
  return authMutation("/api/auth/email-change/cancel", undefined);
}

export function previewEmailChange(token: string): Promise<PendingEmailChange> {
  return authMutation("/api/auth/email-change/preview", { token });
}

export function confirmEmailChange(token: string): Promise<AuthSessionState> {
  return authMutation("/api/auth/email-change/confirm", { token });
}

export function emailChangeError(cause: unknown, zh: boolean): string {
  if (cause instanceof AuthRequestError) {
    if (cause.status === 429) return zh ? "请求过于频繁，请稍后再试。" : "Too many requests. Please try again later.";
    if (cause.status === 401) return zh ? "请先登录申请修改邮箱的原账户，再重试。" : "Sign in to the account that requested this change, then retry.";
    if (cause.status === 403) return zh ? "当前账户无法修改邮箱。管理员邮箱由部署配置管理。" : "This account cannot change its email. Administrator email is managed by deployment configuration.";
    if (cause.status === 409) return zh ? "此邮箱不可用，请使用其他邮箱重新申请。" : "This email is unavailable. Request a different address.";
    if (cause.status === 503) return zh ? "邮件服务暂不可用。旧邮箱仍有效，请稍后重新发送。" : "Email delivery is unavailable. Your old address still works; retry sending later.";
    if (cause.message === "Current password is incorrect.") return zh ? "当前密码不正确，请重新输入。" : "Your current password is incorrect. Try again.";
    if (cause.message === "Enter a valid email address.") return zh ? "请输入有效的邮箱地址。" : "Enter a valid email address.";
    if (cause.message === "Enter a different email address.") return zh ? "新邮箱必须与当前邮箱不同。" : "Enter an address different from your current email.";
    if (cause.status === 422) return zh ? "链接无效、已使用、已过期或不属于当前账户。请使用正确账户及最新链接。" : "The link is invalid, used, expired, or belongs to another account. Use the correct account and latest link.";
  }
  return zh ? "无法完成操作，请检查网络后重试。输入已保留。" : "Unable to complete this action. Check your connection and retry. Your input is retained.";
}

export type AccountCapabilities = Partial<Record<import("./quota-fields").QuotaInstanceName, number>> & {
  role: "ADMIN" | "USER";
  allow_share_links: boolean;
  allow_public_share: boolean;
  allow_share_password: boolean;
  allow_user_skills: boolean;
  allow_skill_import: boolean;
  allow_user_import: boolean;
  maximum_export_batch_count?: number; maximum_export_selected_count?: number;
  storage_quota_enabled?: boolean;
  maximum_import_files?: number; maximum_import_size_mb: number;
  maximum_merge_message_count: number;
  maximum_import_total_mb?: number;
  limit_hard_bounds?: { import_size_mb: number; merge_message_count: number };
  support_mail_available?: boolean;
  email_delivery_available: boolean;
};

let capabilitiesRead: { generation: number; request: Promise<AccountCapabilities> } | null = null;
export async function readAccountCapabilities(signal?: AbortSignal): Promise<AccountCapabilities> {
  signal?.throwIfAborted();
  const generation = authenticationGeneration();
  if (!capabilitiesRead || capabilitiesRead.generation !== generation) {
    const request = authRequest<AccountCapabilities>("/api/auth/capabilities");
    capabilitiesRead = { generation, request };
    void request.finally(() => {
      if (capabilitiesRead?.request === request) capabilitiesRead = null;
    }).catch(() => undefined);
  }
  const result = await capabilitiesRead.request;
  signal?.throwIfAborted();
  if (generation !== authenticationGeneration()) throw new DOMException("Account changed", "AbortError");
  return result;
}

export type AppInfo = { api_version: string; revision: string | null };
export function readAppInfo(signal?: AbortSignal): Promise<AppInfo> {
  return authRequest<AppInfo>("/api/app-info", { signal });
}

export async function resetPassword(input: {
  token: string;
  newPassword: string;
  confirmPassword: string;
}): Promise<void> {
  await authMutation<void>("/api/auth/password-reset", {
    token: input.token,
    new_password: input.newPassword,
    confirm_password: input.confirmPassword,
  });
  await clearBrowserAuthenticationState();
}

export async function logoutCurrentDevice(expectedFingerprint?: string, discardUnreadableStorage = false): Promise<void> {
  return withPreparedSignout(expectedFingerprint, async () => {
    try { await authMutation<void>("/api/auth/logout", undefined); }
    catch (error) { if (!(error instanceof AuthRequestError && error.status === 401)) throw error; }
  }, discardUnreadableStorage);
}

async function withPreparedSignout(expectedFingerprint: string | undefined, mutation: () => Promise<void>, discardUnreadableStorage = false): Promise<void> {
  const userId = getActiveOfflineStorageContext().userId;
  const databaseName = getActiveOfflineStorageContext().databaseName;
  if (!userId) throw new AuthRequestError("Authentication required.", 401);
  const work = async () => {
    if (getActiveOfflineStorageContext().userId !== userId) throw new OfflinePendingChangedError();
    const release = freezeOfflineWrites(userId);
    try {
      const snapshot = await readOfflinePending().catch((error: unknown) => { if (!discardUnreadableStorage) throw error; return null; });
      if (snapshot && (snapshot.userId !== userId || (expectedFingerprint ? snapshot.fingerprint !== expectedFingerprint : snapshot.count > 0))) throw new OfflinePendingChangedError();
      await mutation();
      const currentUser = getActiveOfflineStorageContext().userId ?? readPersistedOfflineUserId();
      if (currentUser && currentUser !== userId) throw new OfflinePendingChangedError();
      await clearBrowserAuthenticationState();
    } finally { release(); }
  };
  return navigator.locks ? navigator.locks.request(`chat-reader:sync:${databaseName}`, work) : work();
}

export async function changeOwnerPassword(input: {
  currentPassword: string;
  newPassword: string;
  confirmPassword: string;
}, expectedFingerprint?: string): Promise<void> {
  await withPreparedSignout(expectedFingerprint, () => authMutation<void>("/api/auth/password", {
    current_password: input.currentPassword,
    new_password: input.newPassword,
    confirm_password: input.confirmPassword,
  }));
}

export function rememberOfflineLease(expiresAt: string | null, userId?: string | null): void {
  try {
    if (!expiresAt || !Number.isFinite(Date.parse(expiresAt))) {
      window.localStorage.removeItem(OFFLINE_LEASE_KEY);
      window.localStorage.removeItem(OFFLINE_LEASE_USER_KEY);
      return;
    }
    window.localStorage.setItem(OFFLINE_LEASE_KEY, expiresAt);
    const normalizedUserId = normalizeSessionUserId(userId) ?? readOfflineLeaseUserId() ?? readPersistedOfflineUserId();
    if (normalizedUserId) window.localStorage.setItem(OFFLINE_LEASE_USER_KEY, normalizedUserId);
  } catch {
    // Browsers can disallow local storage while still accepting HttpOnly
    // sessions. Such a browser can work online but cannot establish a lease.
    removeOfflineLease();
  }
}

export function hasCurrentOfflineLease(now = Date.now()): boolean {
  const userId = readOfflineLeaseUserId();
  if (userId && deviceTrusted(userId) && !lockedOfflineUsers().includes(userId)) return true;
  const value = readLocalStorage(OFFLINE_LEASE_KEY);
  return hasSessionPresenceMarker()
    && value !== null
    && Number.isFinite(Date.parse(value))
    && Date.parse(value) > now
    && readOfflineLeaseUserId() !== null
    && !lockedOfflineUsers().includes(readOfflineLeaseUserId()!);
}

export function readOfflineLeaseUserId(): string | null {
  const stored = normalizeSessionUserId(readLocalStorage(OFFLINE_LEASE_USER_KEY));
  if (stored) return stored;
  // Upgrade compatibility for a trusted-device lease created by the previous
  // single-owner release. Online verification promotes this logical identity
  // to the migrated User UUID before any other account can use the browser.
  const legacyExpiry = readLocalStorage(OFFLINE_LEASE_KEY);
  return legacyExpiry && Number.isFinite(Date.parse(legacyExpiry)) ? "local:default" : null;
}

export function offlineLeaseExpiresAt(): number {
  if (deviceTrusted(readOfflineLeaseUserId())) return Infinity;
  return Date.parse(readLocalStorage(OFFLINE_LEASE_KEY) ?? "");
}

export async function activateOfflineLeaseContext(signal?: AbortSignal): Promise<OfflineStorageContext> {
  const userId = readOfflineLeaseUserId();
  if (!userId || !hasCurrentOfflineLease()) throw new Error("Offline identity lease is unavailable.");
  const context = await activateProtectedOfflineData(userId, { signal });
  signal?.throwIfAborted();
  if (!hasCurrentOfflineLease() || readOfflineLeaseUserId() !== userId) {
    lockBrowserAuthenticationState();
    throw new Error("Offline identity lease expired.");
  }
  authorizeOfflineAccess(userId, offlineLeaseExpiresAt(), () => hasCurrentOfflineLease() && readOfflineLeaseUserId() === userId);
  return context;
}

export function getCurrentOfflineRuntimeUserId(): string | null {
  return getActiveOfflineStorageContext().userId;
}

export function hasLockedOfflineAccount(): boolean {
  const userId = readOfflineLeaseUserId() ?? readPersistedOfflineUserId() ?? getCurrentOfflineRuntimeUserId();
  return Boolean(userId && lockedOfflineUsers().includes(userId));
}

function hasSessionPresenceMarker(): boolean {
  return document.cookie.split(";").some((item) => item.trim() === `${SESSION_PRESENCE_COOKIE}=1`);
}

let clearingAuthentication: Promise<void> | null = null;

export function lockBrowserAuthenticationState(notify = true): void {
  forgetAuthSession();
  pauseServerSession("sign-in-required");
  const storedUserId = readOfflineLeaseUserId();
  const userId = getActiveOfflineStorageContext().userId ?? storedUserId ?? readPersistedOfflineUserId();
  if (userId) {
    writeLockedOfflineUsers([...new Set([...lockedOfflineUsers(), userId])]);
    try { setDeviceTrusted(userId, false); } catch { /* The persisted lock still prevents access. */ }
  }
  // Another tab may already have verified B while this tab still holds A.
  // Lock A's runtime without erasing B's newly established shared lease.
  if (!storedUserId || storedUserId === userId) {
    removeOfflineLease();
    document.cookie = `${SESSION_PRESENCE_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax`;
  }
  lockProtectedOfflineData(notify);
  resetOfflineSearch();
}

export function suspendBrowserOfflineContext(): void {
  lockProtectedOfflineData(false);
  resetOfflineSearch();
}

export function clearBrowserAuthenticationState(): Promise<void> {
  if (clearingAuthentication) return clearingAuthentication;
  const offlineUserId = getActiveOfflineStorageContext().userId ?? readOfflineLeaseUserId() ?? readPersistedOfflineUserId();
  // Capture before locking: storage may be unavailable and the verified runtime
  // context can be the only remaining account binding.
  const captured = captureProtectedOfflineStorageContext(offlineUserId);
  // The initiating UI owns navigation after explicit signout. Broadcasting the
  // local expiry event here navigates before cleanup and dirty-form settlement.
  // Shared lease removal still locks other tabs immediately.
  lockBrowserAuthenticationState(false);
  // Revocation and navigation cannot depend on a functioning cache subsystem.
  // Each cleanup still runs if another storage API is unavailable.
  clearingAuthentication = (async () => {
    const context = await captured;
    if (!context.userId) return;
    rememberSignoutCleanup(context);
    // Failed or blocked deletes retain a durable recovery marker. The login
    // surface displays it and the same account cannot reopen data underneath
    // a deletion that may still finish later.
    await retrySignoutCleanup(context.userId);
  })();
  clearingAuthentication = clearingAuthentication.finally(() => { clearingAuthentication = null; });
  return clearingAuthentication;
}

export async function bindAuthenticatedOfflineContext(session: AuthSessionState, signal?: AbortSignal): Promise<OfflineStorageContext> {
  if (!session.authenticated || !session.user_id && !session.principal_id) throw new AuthRequestError("Authentication required.", 401);
  const userId = resolveSessionUserId(session);
  const cleanup = await readSignoutCleanupStatus(userId);
  signal?.throwIfAborted();
  if (cleanup.status === "unavailable") throw new SignoutCleanupPendingError();
  if (cleanup.status === "pending") {
    if (!await retrySignoutCleanup(userId)) throw new SignoutCleanupPendingError();
    signal?.throwIfAborted();
  }
  try {
    const priorUser = readPersistedOfflineUserId();
    if (priorUser && !localStorage.getItem("chat-reader:legacy-preferences-owner-v1")) localStorage.setItem("chat-reader:legacy-preferences-owner-v1", priorUser);
  } catch { /* Unbound legacy preferences are not automatically uploaded. */ }
  const previousRuntimeUser = getCurrentOfflineRuntimeUserId();
  const context = await activateProtectedOfflineData(userId, {
    openDatabase: false,
    claimLegacy: session.principal_id === "owner",
    signal,
  });
  signal?.throwIfAborted();
  try {
    if (previousRuntimeUser !== userId) await persistOfflineShellIdentity(context, signal);
  } catch {
    signal?.throwIfAborted();
    // Authentication must not be reported as failed after the server has
    // already created a valid session. If Cache Storage cannot persist the
    // identity pointer, remove the scoped worker so it cannot serve a previous
    // account's offline shell; online use may continue and registration can be
    // retried later.
    await disableOfflineShellAfterIdentityFailure();
  }
  signal?.throwIfAborted();
  writeLockedOfflineUsers(lockedOfflineUsers().filter((id) => id !== userId));
  rememberOfflineLease(session.inactivity_expires_at, userId);
  const expiresAt = Date.parse(session.inactivity_expires_at ?? "");
  authorizeOfflineAccess(userId, deviceTrusted(userId) ? Infinity : expiresAt, () => {
    if (deviceTrusted(userId)) return hasCurrentOfflineLease() && readOfflineLeaseUserId() === userId;
    if (!Number.isFinite(expiresAt) || expiresAt <= Date.now()) return false;
    const storedUser = readOfflineLeaseUserId();
    // Online authentication can work when localStorage is unavailable. Offline
    // reads always require the persisted, account-bound server lease.
    return navigator.onLine ? (!storedUser || storedUser === userId) : hasCurrentOfflineLease() && storedUser === userId;
  });
  signal?.throwIfAborted();
  setServerSession({ status: "verified", userId, expiresAt, checkedAt: Date.now() });
  // A suspended sibling tab may hold the outbox. The verified online page can
  // already open, even while resuming existing offline work is waiting for IDB.
  void resumeAuthenticatedOfflineWork(userId, signal);
  return context;
}

async function resumeAuthenticatedOfflineWork(userId: string, signal?: AbortSignal): Promise<void> {
  try {
    const db = offlineDb, access = captureOfflineAccess();
    const check = () => {
      signal?.throwIfAborted();
      assertOfflineAccess(access);
      if (!canUseServer(userId)) throw new DOMException("Session changed", "AbortError");
    };
    const resumed = await db.transaction("rw", db.outbox, async () => {
      check();
      const count = await db.outbox.filter(row => row.last_error === "AUTH").modify({ last_error: null, attempts: 0, retry_after: 0 });
      check();
      return count;
    });
    check();
    if (resumed) window.dispatchEvent(new Event("chat-reader:outbox"));
    await db.transaction("rw", db.settings, async () => {
      check();
      const row = await db.settings.get("account-preferences:v1");
      check();
      const value = row?.value as { error?: string; attempts: number; retryAfter?: number } | undefined;
      if (row && value?.error === "AUTH") {
        delete value.error; delete value.retryAfter; value.attempts = 0;
        // Preserve any in-flight operation identifier for idempotent recovery.
        await db.settings.put({ ...row, value });
      }
    });
  } catch { /* Storage availability must not turn a valid login into failure. */ }
}

export function refreshAuthenticatedOfflineLease(): void {
  const current = serverSession(), userId = getCurrentOfflineRuntimeUserId();
  if (!userId || current.status !== "verified" || current.userId !== userId || current.expiresAt <= Date.now()) return;
  rememberOfflineLease(new Date(current.expiresAt).toISOString(), userId);
  authorizeOfflineAccess(userId, deviceTrusted(userId) ? Infinity : current.expiresAt, () =>
    deviceTrusted(userId) ? hasCurrentOfflineLease() && readOfflineLeaseUserId() === userId
      : (serverSession().userId === userId && serverSession().expiresAt > Date.now()
        && (navigator.onLine || hasCurrentOfflineLease()) && !lockedOfflineUsers().includes(userId)));
}

export function trustCurrentDevice(): void {
  const userId = getCurrentOfflineRuntimeUserId();
  if (!userId || serverSession().userId !== userId || serverSession().status !== "verified"
    || serverSession().expiresAt <= Date.now() || hasLockedOfflineAccount()) {
    throw new AuthRequestError("Verify this account online before trusting this browser.", 401);
  }
  setDeviceTrusted(userId, true);
  authorizeOfflineAccess(userId, Infinity, () => hasCurrentOfflineLease() && readOfflineLeaseUserId() === userId);
}

export function safeReturnPath(pathname: string): string {
  if (!pathname.startsWith("/") || pathname.startsWith("//") || pathname.includes("\\") || hasUnsafeControlCharacter(pathname)) return "/";
  let decoded = pathname;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return "/";
  }
  if (decoded.startsWith("//") || decoded.includes("\\") || hasUnsafeControlCharacter(decoded)) return "/";
  // Normalize dot segments before checking capability/auth routes, including
  // paths such as /recent/../share/token. Never put API capabilities in a URL.
  const normalized = new URL(decoded, "https://chat-reader.invalid");
  if (/^\/(?:share|shared|api)(?:\/|$)/i.test(normalized.pathname)) return "/";
  if (/^\/(?:login|register|account-upgrade|password-reset|reset-password)(?:\/|$)/i.test(normalized.pathname)) return "/";
  return pathname;
}

export function loginLocation(pathname: string): string {
  const returnTo = safeReturnPath(pathname);
  return returnTo === "/" ? "/login" : `/login?return_to=${encodeURIComponent(returnTo)}`;
}

async function authMutation<T>(path: string, body: unknown): Promise<T> {
  return authRequest<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function authRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const generation = authenticationGeneration(), requestUser = serverSession().userId;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), AUTH_REQUEST_TIMEOUT_MS);
  const signal = init.signal ? AbortSignal.any([controller.signal, init.signal]) : controller.signal;
  try {
    const response = await fetch(path, {
      ...init,
      signal,
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json", ...init.headers },
    });
    if (generation === authenticationGeneration()) observeSessionResponse(response, requestUser);
    if (!response.ok) {
      if (response.status === 401 && !["/api/auth/login", "/api/auth/register"].includes(path)) {
        notifyAuthenticationFailure(generation, response.headers.get("X-Chat-Reader-Auth-Reason"));
      }
      let detail = "Authentication request failed.";
      try {
        const payload = await response.json() as { detail?: unknown };
        if (typeof payload.detail === "string") detail = payload.detail;
      } catch {
        // Keep the generic message for non-JSON failures.
      }
      throw new AuthRequestError(detail, response.status);
    }
    if (response.status === 204) return undefined as T;
    return await response.json() as T;
  } finally {
    window.clearTimeout(timer);
  }
}

function readLocalStorage(key: string): string | null {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

function removeOfflineLease(): void {
  for (const key of [OFFLINE_LEASE_KEY, OFFLINE_LEASE_USER_KEY]) {
    try { window.localStorage.removeItem(key); } catch { /* Storage is unavailable. */ }
  }
}

function resolveSessionUserId(session: AuthSessionState): string {
  if (session.auth_mode === "multi_account" && !session.user_id?.match(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i)) {
    throw new AuthRequestError("The server did not verify an account UUID.", 502);
  }
  return normalizeSessionUserId(session.user_id)
    ?? normalizeSessionUserId(session.principal_id)
    ?? "local:default";
}

function lockedOfflineUsers(): string[] {
  try {
    const value: unknown = JSON.parse(readLocalStorage(OFFLINE_LOCKED_USERS_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch { return []; }
}

function writeLockedOfflineUsers(users: string[]): void {
  try { window.localStorage.setItem(OFFLINE_LOCKED_USERS_KEY, JSON.stringify(users)); } catch { /* No persisted lease can be used without storage. */ }
}

function normalizeSessionUserId(value: string | null | undefined): string | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim();
  return normalized && normalized.length <= 256 ? normalized : null;
}

function hasUnsafeControlCharacter(value: string): boolean {
  for (const character of value) {
    const code = character.charCodeAt(0);
    if (code <= 31 || code === 127) return true;
  }
  return false;
}
