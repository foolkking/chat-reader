"use client";

import { useEffect, useRef, useState } from "react";
import { readSignoutCleanupStatus, retrySignoutCleanup, subscribeSignoutCleanup } from "../lib/signout-cleanup";

export function SignoutCleanupRecovery({
  zh,
  onComplete,
  focusTarget,
}: {
  zh: boolean;
  onComplete: () => void;
  focusTarget?: (element: HTMLElement | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [activity, setActivity] = useState<"pending" | "waiting" | "denied" | "unavailable" | "failed">("pending");
  const feedback = useRef<HTMLParagraphElement>(null);
  const completed = useRef(false);

  // Recheck on mount, after a retry, and when a late result arrives. Only the
  // explicit button starts cleanup. The private boundary also uses this view.
  useEffect(() => {
    if (busy) return;
    let version = 0;
    const check = async () => {
      const current = ++version;
      const result = await readSignoutCleanupStatus().catch(() => ({ status: "unavailable" } as const));
      if (current !== version || completed.current) return;
      if (result.status === "clear") {
        completed.current = true;
        onComplete();
      } else {
        setActivity(result.status === "unavailable" ? "unavailable" : result.activity);
      }
    };
    const unsubscribe = subscribeSignoutCleanup(check);
    void check();
    return () => { version++; unsubscribe(); };
  }, [busy, onComplete]);

  useEffect(() => { feedback.current?.focus(); }, [activity]);
  const retry = async () => {
    if (busy || completed.current) return;
    setBusy(true);
    setActivity("pending");
    try { await retrySignoutCleanup(); }
    catch { setActivity("failed"); }
    finally { setBusy(false); }
  };
  const messages = {
    pending: zh ? "请关闭其他资料库标签页后重试。" : "Close other library tabs and retry.",
    waiting: zh ? "浏览器仍在等待清理完成。请关闭其他资料库标签页，保持此页打开，也可以重试。" : "Cleanup is still incomplete. The browser is still working. Close other library tabs and leave this page open, or retry.",
    denied: zh ? "浏览器拒绝了存储访问。请允许本站使用浏览器存储后重试。" : "The browser denied storage access. Allow storage for this site and retry.",
    unavailable: zh ? "无法检查本机存储。请检查本站的存储权限后重试。" : "Local storage could not be checked. Check storage permissions for this site and retry.",
    failed: zh ? "本机清理失败。请关闭其他资料库标签页后重试。若浏览器限制了存储，请检查本站权限。" : "Local cleanup failed. Close other library tabs and retry. If your browser restricts storage, check permissions for this site.",
  };
  const waiting = activity === "waiting";
  const feedbackId = waiting ? "signout-cleanup-waiting" : "signout-cleanup-failure";
  return <section
    className="space-y-3 border-l-2 border-[var(--danger)] pl-3 text-left"
    role="region"
    aria-label={zh ? "退出后的本机清理" : "Signout cleanup"}
    aria-describedby="signout-cleanup-description"
    aria-busy={busy}
  >
    <p id="signout-cleanup-title" ref={focusTarget} tabIndex={-1} className="text-sm font-semibold focus:outline focus:outline-2 focus:outline-offset-2 focus:outline-[var(--accent)]" role="alert">{zh ? "已退出登录，本机清理尚未完成" : "Signed out. Local cleanup is pending."}</p>
    <p id="signout-cleanup-description" className="text-sm leading-6 text-secondary">
      {zh ? "本机资料已锁定，清理完成后可继续登录。" : "Local data is locked until cleanup finishes. You can then sign in again."}
      {!busy && activity === "pending" ? ` ${messages.pending}` : null}
    </p>
    {!busy && activity !== "pending" && <p id={feedbackId} ref={feedback} tabIndex={-1} role={waiting ? "status" : "alert"}
      className={`text-sm leading-6 focus:outline focus:outline-2 focus:outline-offset-2 ${waiting ? "text-secondary" : "text-[var(--danger)]"}`}>
      {messages[activity]}
    </p>}
    <button type="button" className="btn-primary min-h-11 px-4 text-sm" disabled={busy} aria-busy={busy} aria-describedby={`signout-cleanup-description${activity !== "pending" && !busy ? ` ${feedbackId}` : ""}`} onClick={() => void retry()}>{busy ? (zh ? "正在清理…" : "Clearing…") : (zh ? "重试本机清理" : "Retry local cleanup")}</button>
  </section>;
}
