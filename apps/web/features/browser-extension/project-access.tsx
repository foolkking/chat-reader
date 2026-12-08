"use client";
import { useEffect, useRef, useState } from "react";
import { readAuthSession } from "../../lib/auth-client";
import { usePreferences } from "../../components/preferences-provider";

const uuid = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i;
export function ProjectAccessScreen({ device, owner, state }: { device: string; owner: string; state: string }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const [status, setStatus] = useState<"loading" | "ready" | "saving" | "account" | "error">("loading");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const busy = useRef(false);
  const valid = [device, owner, state].every(value => uuid.test(value));
  useEffect(() => {
    const controller = new AbortController();
    async function read() {
      if (!valid) { setStatus("error"); return; }
      const account = await readAuthSession(controller.signal);
      if (!account.authenticated || account.user_id !== owner) { if (!controller.signal.aborted) setStatus("account"); return; }
      const response = await fetch("/api/extension-devices", { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw Error();
      const items = (await response.json()).items as { id: string; name?: string }[];
      const row = items.find(item => item.id === device);
      if (!row) throw Error();
      if (!controller.signal.aborted) { setEmail(account.email || ""); setName(row.name || "Chat Reader"); setStatus("ready"); }
    }
    void read().catch(() => { if (!controller.signal.aborted) setStatus("error"); });
    return () => controller.abort();
  }, [device, owner, valid]);
  async function approve() {
    if (!valid || status !== "ready" || busy.current) return;
    busy.current = true; setStatus("saving");
    try {
      const response = await fetch(`/api/extension-devices/${device}/project-access`, {
        method: "PUT", cache: "no-store", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expected_user_id: owner, allowed: true }),
      });
      if (response.status === 401 || response.status === 403) { setStatus("account"); return; }
      if (!response.ok) throw Error();
      const result = await response.json();
      if (!/^[a-p]{32}$/.test(result.client) || result.device !== device || result.allowed !== true) throw Error();
      const callback = new URL(`https://${result.client}.chromiumapp.org/reader-project-access`);
      callback.hash = new URLSearchParams({ state, device }).toString();
      window.location.replace(callback.href);
    } catch { setStatus("error"); }
    finally { busy.current = false; }
  }
  return <main className="mx-auto max-w-md space-y-4 px-4 py-8 text-primary">
    <h1 className="text-lg font-semibold">{zh ? "允许插件管理项目" : "Allow project management"}</h1>
    {email && <p className="break-words text-sm text-secondary">{email}</p>}
    {name && <p className="text-sm">{name}</p>}
    <p className="border-y border-ui py-3 text-sm">{zh
      ? "仅允许这台设备在你的 Reader 账号内新建、重命名、归档和恢复项目。不能永久删除项目或对话，也不授予管理员权限。"
      : "Only this device may create, rename, archive and restore projects in your Reader account. It cannot permanently delete projects or conversations, or administer Reader."}</p>
    <p className="text-xs text-secondary">{zh ? "授权持续至设备到期或被撤销。可在插件项目管理或 Reader 账号安全中单独关闭。授权不会开始导入。" : "Permission lasts until device expiry or revocation. Turn it off in the extension or Reader Account security. Approval does not start an import."}</p>
    <p role="status" className="text-sm">{status === "loading" ? (zh ? "正在核对设备…" : "Checking device…")
      : status === "account" ? (zh ? "账号或设备已改变。请使用插件连接的 Reader 账号重新授权。" : "Account or device changed. Use the Reader account connected to the extension.")
      : status === "error" ? (zh ? "尚未确认授权，请关闭窗口并在插件中重新核对。" : "Permission unconfirmed. Close this window and check again in the extension.") : ""}</p>
    <div className="flex flex-wrap gap-2">
      <button className="btn-primary min-h-11 px-4" disabled={status !== "ready"} onClick={() => void approve()}>{zh ? "授权并返回插件" : "Allow and return to extension"}</button>
      <button className="btn-secondary min-h-11 px-4" disabled={status === "saving"} onClick={() => window.close()}>{zh ? "取消" : "Cancel"}</button>
    </div>
  </main>;
}
