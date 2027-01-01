"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { usePreferences } from "../../components/preferences-provider";
import { AuthPageShell } from "../../features/auth/auth-page-shell";
import { PasswordField } from "../../features/auth/password-field";
import { AUTH_OFFLINE_IDENTITY_STORAGE_KEY, AuthRequestError, forgetAuthSession, loginWithPassword, readAuthSession, readAuthSetup, safeReturnPath, waitForLoginAdmission } from "../../lib/auth-client";
import { readSignoutCleanupStatus, subscribeSignoutCleanup } from "../../lib/signout-cleanup";
import { SignoutCleanupRecovery } from "../../components/signout-cleanup-recovery";
import styles from "./login.module.css";

export default function LoginPage() {
  return <Suspense fallback={<LoginLoading />}><LoginForm /></Suspense>;
}

type LoginCleanup = Awaited<ReturnType<typeof readSignoutCleanupStatus>>
  | { status: "checking" | "changed" }
  | { status: "completed"; confirmed: () => boolean };

function LoginForm() {
  const searchParams = useSearchParams();
  const { resolvedLocale } = usePreferences();
  const copy = resolvedLocale === "zh-CN" ? zhCopy : enCopy;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const admissionEnabled = useRef<boolean | null>(null);
  const admission = useRef<AbortController | null>(null);
  const [passwordResetAvailable, setPasswordResetAvailable] = useState(false);
  const [cleanup, setCleanup] = useState<LoginCleanup>({ status: "checking" });
  const [cleanupCheckTimedOut, setCleanupCheckTimedOut] = useState(false);
  const ready = cleanup.status === "clear" || cleanup.status === "completed";
  const resumedSignout = useRef(false);
  const requestVersion = useRef(0);
  const cancelledAttempt = useRef<number | null>(null);
  const statusTargetRef = useRef<HTMLElement | null>(null);
  const previousCleanupStatus = useRef<LoginCleanup["status"]>("checking");
  const focusNextStatus = useRef(false);
  const latestProbe = useRef<Promise<boolean> | null>(null);
  const destination = safeReturnPath(searchParams?.get("return_to") ?? "/");
  const registerHref = destination === "/" ? "/register" : `/register?return_to=${encodeURIComponent(destination)}`;
  const upgraded = searchParams?.get("upgraded") === "1";
  const passwordReset = searchParams?.get("reset") === "1";
  const reauthenticate = searchParams?.get("reauth") === "1";
  const resetHref = destination === "/" ? "/reset-password" : `/reset-password?return_to=${encodeURIComponent(destination)}`;

  const checkCleanup = useCallback((): Promise<boolean> => {
    const probe: Promise<boolean> = readSignoutCleanupStatus().then(next => {
      // A focus or storage event can supersede a check during login. Follow
      // the newer result so that a valid submit or its error is not lost.
      if (probe !== latestProbe.current) return latestProbe.current ?? false;
      if (next.status === "clear") {
        setCleanup(previous => {
          if (previous.status === "pending") return { status: "completed", confirmed: previous.confirmed };
          return previous.status === "completed" || previous.status === "clear" ? previous : next;
        });
        return true;
      }
      if (next.status === "pending") resumedSignout.current = true;
      setCleanup(next);
      requestVersion.current++;
      admission.current?.abort();
      forgetAuthSession();
      setEmail("");
      setPassword("");
      setError("");
      setPasswordResetAvailable(false);
      return false;
    });
    latestProbe.current = probe;
    return probe;
  }, []);

  const setStatusTarget = useCallback((element: HTMLElement | null) => {
    statusTargetRef.current = element;
  }, []);

  const retryCleanupCheck = useCallback(() => {
    focusNextStatus.current = true;
    setCleanupCheckTimedOut(false);
    setCleanup({ status: "checking" });
    void checkCleanup();
  }, [checkCleanup]);

  useEffect(() => {
    const unsubscribe = subscribeSignoutCleanup(() => { void checkCleanup(); });
    const leave = () => admission.current?.abort();
    const changed = (event: StorageEvent) => {
      if (event.key === null || event.key === AUTH_OFFLINE_IDENTITY_STORAGE_KEY) leave();
    };
    window.addEventListener("pagehide", leave);
    window.addEventListener("storage", changed);
    void checkCleanup();
    return () => {
      window.removeEventListener("pagehide", leave);
      window.removeEventListener("storage", changed);
      leave();
      unsubscribe();
      latestProbe.current = null;
      requestVersion.current++;
    };
  }, [checkCleanup]);

  useEffect(() => {
    if (cleanup.status !== "checking") return;
    const timer = window.setTimeout(() => setCleanupCheckTimedOut(true), 5_000);
    return () => window.clearTimeout(timer);
  }, [cleanup]);

  useEffect(() => {
    if (submitting || cancelledAttempt.current === null) return;
    const version = cancelledAttempt.current;
    cancelledAttempt.current = null;
    // Waiting remounts the password field. Only focus the enabled replacement
    // after commit, without relying on the next frame of a hidden page.
    if (ready && version === requestVersion.current) document.getElementById("login-password")?.focus();
  }, [ready, submitting]);

  useEffect(() => {
    const previous = previousCleanupStatus.current;
    previousCleanupStatus.current = cleanup.status;
    const blocking = cleanup.status === "unavailable" || cleanup.status === "changed" || cleanup.status === "pending";
    const shouldFocus = (cleanup.status === "checking" && (cleanupCheckTimedOut || focusNextStatus.current))
      || (blocking && cleanup.status !== previous);
    if (shouldFocus) statusTargetRef.current?.focus();
    if (cleanup.status !== "checking" || cleanupCheckTimedOut) focusNextStatus.current = false;
  }, [cleanup, cleanupCheckTimedOut]);

  useEffect(() => {
    if (!ready) return;
    let active = true;
    const version = requestVersion.current;
    admissionEnabled.current = null;
    const setupRequest = readAuthSetup().then(setup => {
      if (active) admissionEnabled.current = setup.login_admission === true;
      return setup;
    });
    void Promise.all([setupRequest, readAuthSession()]).then(async ([setup, session]) => {
      if (!active || version !== requestVersion.current) return;
      if (!(await checkCleanup()) || !active || version !== requestVersion.current) return;
      if (setup.setup_required) {
        window.location.replace("/account-upgrade");
        return;
      }
      // An old signout tab must not open a different tab's new session.
      if (session.authenticated && !reauthenticate && !resumedSignout.current) {
        window.location.replace(destination);
        return;
      }
      setPasswordResetAvailable(session.password_reset_available);
    }).catch(() => undefined);
    return () => { active = false; };
  }, [ready, destination, reauthenticate, checkCleanup]);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting || admission.current || !ready) return;
    const version = ++requestVersion.current;
    const controller = new AbortController();
    admission.current = controller;
    const canContinue = async () => {
      if (version !== requestVersion.current) return false;
      const clear = await checkCleanup();
      return clear && version === requestVersion.current;
    };
    setSubmitting(true);
    setError("");
    try {
      if (!(await canContinue())) return;
      // Autofill can submit before setup finishes. An unknown policy can
      // safely ask for a place. Unconstrained servers answer immediately.
      if (admissionEnabled.current !== false) {
        const showWait = () => setWaiting(true);
        const timer = window.setTimeout(showWait, 500);
        let assertCurrent;
        try {
          assertCurrent = await waitForLoginAdmission(controller.signal, showWait);
        } finally {
          window.clearTimeout(timer);
        }
        if (!(await canContinue())) return;
        assertCurrent();
      }
      controller.signal.throwIfAborted();
      admission.current = null;
      setWaiting(false);
      await loginWithPassword(email.trim(), password);
      if (await canContinue()) window.location.replace(destination);
    } catch (cause) {
      if (!(await canContinue())) return;
      if (controller.signal.aborted) {
        cancelledAttempt.current = version;
      } else {
        setError(admission.current === controller ? copy.waitFailed : loginErrorMessage(cause, copy));
      }
      setPassword("");
    } finally {
      if (admission.current === controller) admission.current = null;
      setWaiting(false);
      setSubmitting(false);
    }
  };

  return (
    <AuthPageShell
      title={copy.title}
      description={copy.description}
      footer={<div className="space-y-3"><p>{copy.noAccount} <Link href={registerHref} className="font-medium text-[var(--link)] underline decoration-[var(--link-decoration)] underline-offset-4 hover:text-[var(--link-hover)]">{copy.register}</Link></p><Link href="/verify-email" className="inline-flex min-h-11 items-center text-[var(--link)] underline underline-offset-4">{resolvedLocale === "zh-CN" ? "重新发送邮箱验证" : "Resend email verification"}</Link></div>}
    >
      {cleanup.status === "checking" ? cleanupCheckTimedOut ? <LoginCleanupCheckTimeout copy={copy} onRetry={retryCleanupCheck} focusTarget={setStatusTarget} /> : <LoginStartup copy={copy} focusTarget={setStatusTarget} /> : cleanup.status === "unavailable" || cleanup.status === "changed" ? (
        <div
          role="alert"
          aria-live="assertive"
          aria-atomic="true"
          aria-labelledby="login-cleanup-blocked-title"
          aria-describedby="login-cleanup-blocked-help"
          className="space-y-3"
        >
          <p id="login-cleanup-blocked-title" ref={setStatusTarget} tabIndex={-1} className="text-sm leading-6 text-secondary focus:outline focus:outline-2 focus:outline-offset-2 focus:outline-[var(--accent)]">{cleanup.status === "changed" ? copy.cleanupChanged : copy.storageUnavailable}</p>
          <button type="button" className="btn-primary min-h-11 px-4 text-sm" onClick={retryCleanupCheck} aria-describedby="login-cleanup-blocked-help">{copy.retryCheck}</button>
          <p id="login-cleanup-blocked-help" className="text-xs leading-5 text-secondary">{copy.cleanupBlockHelp}</p>
        </div>
      ) : cleanup.status === "pending" ? (
        <SignoutCleanupRecovery zh={resolvedLocale === "zh-CN"} onComplete={() => { void checkCleanup(); }} focusTarget={setStatusTarget} />
      ) : <form onSubmit={submit} className="space-y-4">
        {upgraded ? <p role="status" className="rounded-md bg-[var(--accent-soft)] px-3 py-2 text-sm leading-5 text-primary">{copy.upgradeComplete}</p> : null}
        {passwordReset ? <p role="status" className="rounded-md bg-[var(--accent-soft)] px-3 py-2 text-sm leading-5 text-primary">{copy.resetComplete}</p> : null}
        <div className="space-y-1.5 text-left">
          <label htmlFor="login-email" className="text-sm font-medium text-primary">{copy.email}</label>
          <input
            id="login-email"
            name="email"
            type="email"
            inputMode="email"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            autoFocus
            required
            maxLength={320}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            disabled={submitting}
            className="input-base min-h-11 w-full px-3"
          />
        </div>
        <PasswordField key={waiting ? "waiting" : "input"} id="login-password" name="password" label={copy.password} value={password} onChange={setPassword} autoComplete="current-password" disabled={submitting} showLabel={copy.showPassword} hideLabel={copy.hidePassword} />
        {passwordResetAvailable ? <div className="-mt-1 text-right"><Link href={resetHref} className="text-sm font-medium text-[var(--link)] underline decoration-[var(--link-decoration)] underline-offset-4 hover:text-[var(--link-hover)]">{copy.forgotPassword}</Link></div> : null}
        {error ? <p role="alert" aria-live="assertive" className="rounded-md bg-[var(--danger-soft)] px-3 py-2 text-sm leading-5 text-[var(--danger)]">{error}</p> : null}
        {waiting ? <div className="space-y-2">
          <p id="login-wait" role="status" className="text-sm leading-5 text-secondary">{copy.waiting}</p>
          <button type="button" aria-describedby="login-wait" className="btn-secondary min-h-11 w-full px-4 text-sm font-medium" onClick={() => admission.current?.abort()}>{copy.cancelWait}</button>
        </div> : <button type="submit" disabled={submitting || !email.trim() || !password} className="btn-primary min-h-11 w-full px-4 text-sm font-medium">
          {submitting ? copy.signingIn : copy.signIn}
        </button>}
        {cleanup.status === "completed" ? (
          <div className="text-sm leading-5 text-secondary">
            <p role="status">{copy.cleanupComplete}</p>
            <button type="button" className="min-h-11 text-[var(--link)] underline underline-offset-4" onClick={() => {
              if (cleanup.confirmed()) setCleanup({ status: "clear" });
              else {
                requestVersion.current++;
                setEmail("");
                setPassword("");
                setCleanup({ status: "changed" });
              }
            }}>{copy.reviewCleanup}</button>
          </div>
        ) : null}
      </form>}
    </AuthPageShell>
  );
}

function LoginLoading() {
  const { resolvedLocale } = usePreferences();
  const copy = resolvedLocale === "zh-CN" ? zhCopy : enCopy;
  return <AuthPageShell title={copy.title} description={copy.description}><LoginStartup copy={copy} /></AuthPageShell>;
}

function LoginStartup({ copy, focusTarget }: { copy: LoginCopy; focusTarget?: (element: HTMLElement | null) => void }) {
  return <div role="status" aria-live="polite" aria-busy="true" aria-atomic="true" aria-labelledby="login-cleanup-loading-title" className="flex min-h-[13.5rem] flex-col items-start justify-center gap-1">
    <p id="login-cleanup-loading-title" ref={element => focusTarget?.(element)} tabIndex={-1} className="text-sm leading-6 text-secondary focus:outline focus:outline-2 focus:outline-offset-2 focus:outline-[var(--accent)]">{copy.loading}</p>
    {/* Native same-document URL preserves return_to and reauth without hydration. */}
    <a href="" className={`${styles.reload} inline-flex min-h-11 items-center text-sm font-medium text-[var(--link)] underline underline-offset-4`} aria-describedby="login-cleanup-loading-help">{copy.reload}</a>
    <span id="login-cleanup-loading-help" className="sr-only">{copy.reloadHelp}</span>
  </div>;
}

function LoginCleanupCheckTimeout({ copy, onRetry, focusTarget }: { copy: LoginCopy; onRetry: () => void; focusTarget: (element: HTMLElement | null) => void }) {
  return <div
    role="alert"
    aria-live="assertive"
    aria-atomic="true"
    aria-labelledby="login-cleanup-timeout-title"
    aria-describedby="login-cleanup-timeout-help"
    className="space-y-3 text-left"
  >
    <p id="login-cleanup-timeout-title" tabIndex={-1} className="text-sm leading-6 text-secondary focus:outline focus:outline-2 focus:outline-offset-2 focus:outline-[var(--accent)]">{copy.cleanupCheckTimeout}</p>
    <div className="space-y-1.5">
      <button ref={element => focusTarget(element)} type="button" className="btn-primary min-h-11 px-4 text-sm" onClick={onRetry} aria-describedby="login-cleanup-timeout-help">{copy.retryCheck}</button>
      <a href="" className={`${styles.reload} inline-flex min-h-11 items-center text-sm font-medium text-[var(--link)] underline underline-offset-4`} aria-describedby="login-cleanup-reload-help">{copy.reload}</a>
    </div>
    <p id="login-cleanup-timeout-help" className="text-xs leading-5 text-secondary">{copy.cleanupCheckHelp}</p>
    <span id="login-cleanup-reload-help" className="sr-only">{copy.reloadHelp}</span>
  </div>;
}

function loginErrorMessage(cause: unknown, copy: LoginCopy): string {
  if (cause instanceof AuthRequestError) {
    if (cause.status === 401 || cause.status === 422) return copy.invalidCredentials;
    if (cause.status === 409) {
      window.location.replace("/account-upgrade");
      return copy.unavailable;
    }
    if (cause.status === 429) return copy.tooManyAttempts;
    if (cause.status === 503) {
      return cause.message === "Password verification temporarily unavailable." ? copy.passwordBusy : copy.serviceBusy;
    }
  }
  return copy.unavailable;
}

const enCopy = {
  title: "Sign in",
  description: "Open your private conversation library.",
  loading: "Checking local cleanup and browser storage before sign-in…",
  reload: "Reload sign-in page",
  cleanupCheckTimeout: "The local cleanup check is taking longer than expected. Sign-in remains paused until local data safety is confirmed.",
  cleanupCheckHelp: "Close other tabs for this library, allow browser storage for this site, then check again. Server data is not changed by this check.",
  cleanupBlockHelp: "Sign-in stays paused until local data safety is confirmed. Server data is not changed by this check.",
  reloadHelp: "Use this only if retrying the check does not recover the page.",
  storageUnavailable: "Unable to check local cleanup. Allow browser storage for this site and try again.",
  retryCheck: "Retry check",
  cleanupComplete: "Local cleanup complete. Retrying only verifies the previous result.",
  cleanupChanged: "The previous cleanup could not be confirmed. Check the current status again.",
  reviewCleanup: "Retry local cleanup",
  email: "Email",
  password: "Password",
  showPassword: "Show password",
  hidePassword: "Hide password",
  signIn: "Sign in",
  signingIn: "Signing in...",
  waiting: "Sign-in is busy. Your password will be sent once when it’s your turn. You can cancel while you wait.",
  cancelWait: "Cancel wait",
  waitFailed: "The wait ended before your password was sent. Enter it again to sign in.",
  noAccount: "New to this library?",
  register: "Create an account",
  invalidCredentials: "Email or password is incorrect.",
  tooManyAttempts: "Too many attempts. Try again shortly.",
  passwordBusy: "The server couldn’t check your password. This attempt won’t count against you. Try again shortly. If this continues, contact the administrator.",
  serviceBusy: "Sign-in is temporarily unavailable. Try again shortly.",
  unavailable: "Unable to sign in. Check your connection and try again.",
  upgradeComplete: "Account upgrade complete. Sign in with your email and current password.",
  resetComplete: "Password updated. Sign in with your new password.",
  forgotPassword: "Forgot password?",
} as const;

type LoginCopy = { [Key in keyof typeof enCopy]: string };

const zhCopy: LoginCopy = {
  title: "登录",
  description: "进入你的私人对话资料库。",
  loading: "正在检查本机清理和浏览器存储，确认后才显示登录表单…",
  reload: "重新加载登录页",
  cleanupCheckTimeout: "本机清理检查超过预期。确认本机资料安全前，登录会保持暂停。",
  cleanupCheckHelp: "请先关闭其他资料库标签页并允许本站使用浏览器存储，再重新检查。本检查不会修改服务器资料。",
  cleanupBlockHelp: "确认本机资料安全前，登录会保持暂停。本检查不会修改服务器资料。",
  reloadHelp: "只有重新检查无法恢复页面时才使用此链接。",
  storageUnavailable: "无法检查本机清理状态。请允许本站使用浏览器存储后重试。",
  retryCheck: "重新检查",
  cleanupComplete: "本机清理已完成。复核只检查上次结果，不会删除新资料。",
  cleanupChanged: "无法确认上次清理结果，请重新检查本机状态。",
  reviewCleanup: "复核上次清理",
  email: "邮箱",
  password: "密码",
  showPassword: "显示密码",
  hidePassword: "隐藏密码",
  signIn: "登录",
  signingIn: "正在登录...",
  waiting: "当前登录人数较多，轮到你时会自动提交一次密码。等待期间可以取消。",
  cancelWait: "取消等待",
  waitFailed: "等待已结束，密码尚未发送。请重新输入密码后登录。",
  noAccount: "还没有账户？",
  register: "创建账户",
  invalidCredentials: "邮箱或密码不正确。",
  tooManyAttempts: "尝试次数过多，请稍后再试。",
  passwordBusy: "服务器暂时无法校验密码，本次不计入错误次数。请稍后重试，若仍无法登录，请联系管理员。",
  serviceBusy: "登录服务暂时不可用，请稍后重试。",
  unavailable: "暂时无法登录，请检查网络后重试。",
  upgradeComplete: "账户升级完成。请使用邮箱和当前密码登录。",
  resetComplete: "密码已更新，请使用新密码登录。",
  forgotPassword: "忘记密码？",
};
