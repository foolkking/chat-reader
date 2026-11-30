"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { adminApi, type AdminUser } from "../lib/admin-client";
import { SupportLimitEditor } from "./support-limit-editor";
import { useInteractionDialog } from "./interaction-dialog-provider";
import { authenticationGeneration } from "../lib/offline-access";

type Grant = {
  id: string;
  name: string;
  expires_at: string;
  last_refreshed_at: string | null;
  status: "valid" | "expired" | "invalid";
};
export function AccountQuotaSettings({
  zh,
  onDirtyChange,
}: {
  zh: boolean;
  onDirtyChange: (d: boolean) => void;
}) {
  const [open, setOpen] = useState(false),
    [users, setUsers] = useState<AdminUser[]>([]),
    [who, setWho] = useState(""),
    [error, setError] = useState(false),
    [attempt, bump] = useState(0),
    [dirty, setDirty] = useState(false);
  const { confirm } = useInteractionDialog();
  const dirtyChanged = useCallback(
    (v: boolean) => {
      setDirty(v);
      onDirtyChange(v);
    },
    [onDirtyChange],
  );
  useEffect(() => {
    if (!open) return;
    let live = true;
    const gen = authenticationGeneration();
    setError(false);
    void adminApi.users().then(
      (rows) => {
        if (live && gen === authenticationGeneration()) setUsers(rows);
      },
      () => {
        if (live) setError(true);
      },
    );
    return () => {
      live = false;
    };
  }, [open, attempt]);
  return (
    <details
      className="border-t border-ui pt-2"
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary className="min-h-11 cursor-pointer content-center text-sm font-medium">
        {zh ? "按账户调整限制与插件授权" : "Account limits and browser grants"}
      </summary>
      {error ? (
        <button
          type="button"
          className="btn-secondary min-h-11 px-3"
          onClick={() => bump((n) => n + 1)}
        >
          {zh ? "重新读取账户" : "Reload accounts"}
        </button>
      ) : null}
      <label className="text-sm text-secondary">
        {zh ? "选择账户" : "Select account"}
        <select
          className="input-base ml-2 min-h-11 max-w-full px-2"
          value={who}
          onChange={async (e) => {
            const id = e.target.value;
            if (
              dirty &&
              !(await confirm({
                title: zh
                  ? "放弃未保存的账户限制？"
                  : "Discard unsaved account limits?",
                confirmLabel: zh ? "切换账户" : "Switch account",
              }))
            )
              return;
            dirtyChanged(false);
            setWho(id);
          }}
        >
          <option value="">{zh ? "请选择" : "Choose…"}</option>
          {users.map((u) => (
            <option key={u.id} value={u.id}>
              {u.display_name || u.email}
              {u.display_name ? ` · ${u.email}` : ""}
            </option>
          ))}
        </select>
      </label>
      {who ? (
        <div key={who}>
          {users.some((u) => u.id === who) ? (
            <SupportLimitEditor
              userId={who}
              onChanged={() => {}}
              onDirtyChange={dirtyChanged}
            />
          ) : null}
          <GrantList owner={who} zh={zh} />
        </div>
      ) : null}
    </details>
  );
}
function GrantList({ owner, zh }: { owner: string; zh: boolean }) {
  const { confirm } = useInteractionDialog(),
    url = `/api/admin/users/${encodeURIComponent(owner)}/extension-devices`;
  const [rows, update] = useState<Grant[] | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(false),
    [edit, setEdit] = useState(""),
    [days, setDays] = useState("30");
  const ctl = useRef<AbortController | null>(null),
    gen = useRef(authenticationGeneration());
  const load = useCallback(async () => {
    ctl.current?.abort();
    const ac = new AbortController();
    ctl.current = ac;
    setBusy(true);
    setError(false);
    try {
      const r = await fetch(url, { cache: "no-store", signal: ac.signal });
      if (!r.ok) throw Error();
      const v = await r.json();
      if (!ac.signal.aborted && gen.current === authenticationGeneration())
        update(v.items);
    } catch {
      if (!ac.signal.aborted) {
        update(null);
        setError(true);
      }
    } finally {
      if (!ac.signal.aborted) setBusy(false);
    }
  }, [url]);
  useEffect(() => {
    void load();
    return () => {
      ctl.current?.abort();
    };
  }, [load]);
  async function save(g: Grant, revoke: boolean) {
    if (
      !(await confirm({
        title: revoke
          ? zh
            ? "撤销此设备的授权？"
            : "Revoke this device?"
          : zh
            ? `将授权有效期改为从现在起 ${days} 天？`
            : `Set this grant to ${days} days from now?`,
        confirmLabel: revoke
          ? zh
            ? "撤销"
            : "Revoke"
          : zh
            ? "保存期限"
            : "Save expiry",
      }))
    )
      return;
    if (
      ctl.current?.signal.aborted ||
      gen.current !== authenticationGeneration()
    )
      return;
    setBusy(true);
    setError(false);
    try {
      const r = await fetch(`${url}/${g.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expected_expiry: g.expires_at,
          ...(revoke ? { revoke: true } : { days: Number(days) }),
        }),
        signal: ctl.current?.signal,
      });
      if (!r.ok) throw Error();
      setEdit("");
      await load();
    } catch {
      if (!ctl.current?.signal.aborted) {
        update(null);
        setError(true);
        setBusy(false);
      }
    }
  }
  return (
    <section className="mt-3 space-y-2 border-t border-ui py-2 text-sm">
      <div className="flex items-center justify-between">
        <h4>{zh ? "浏览器授权" : "Browser grants"}</h4>
        <button
          type="button"
          className="min-h-11 px-2 text-accent"
          disabled={busy}
          onClick={() => void load()}
        >
          {zh ? "刷新" : "Refresh"}
        </button>
      </div>
      {error ? (
        <p role="alert">
          {zh
            ? "授权状态未确认，请刷新。"
            : "Grant status unconfirmed. Refresh to check."}
        </p>
      ) : busy && !rows ? (
        <p role="status">{zh ? "读取中…" : "Loading…"}</p>
      ) : null}
      {rows?.length === 0 ? (
        <p>{zh ? "没有浏览器授权。" : "No browser grants."}</p>
      ) : null}
      {rows?.map((g) => (
        <div
          key={g.id}
          className="flex flex-wrap items-center justify-between gap-2 border-t border-ui py-2"
        >
          <div>
            <strong>{g.name}</strong> ·{" "}
            {g.status === "valid"
              ? zh
                ? "授权有效"
                : "Valid"
              : g.status === "expired"
                ? zh
                  ? "已过期"
                  : "Expired"
                : zh
                  ? "已失效"
                  : "Invalid"}
            <p className="text-xs text-secondary">
              {zh ? "到期：" : "Expires: "}
              {new Date(g.expires_at).toLocaleString()}
              <br />
              {zh ? "最近换发凭据：" : "Last token refresh: "}
              {g.last_refreshed_at
                ? new Date(g.last_refreshed_at).toLocaleString()
                : zh
                  ? "尚无记录"
                  : "Not recorded"}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {edit === g.id ? (
              <>
                <label>
                  {zh ? "从现在起（天）" : "Days from now"}
                  <input
                    type="number"
                    min={1}
                    max={3650}
                    className="input-base ml-1 w-20"
                    value={days}
                    onChange={(e) => setDays(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  disabled={
                    busy ||
                    !Number.isInteger(+days) ||
                    +days < 1 ||
                    +days > 3650
                  }
                  onClick={() => void save(g, false)}
                >
                  {zh ? "保存期限" : "Save expiry"}
                </button>
              </>
            ) : g.status === "valid" ? (
              <button
                type="button"
                disabled={busy}
                className="min-h-11 text-accent"
                onClick={() => {
                  setEdit(g.id);
                  setDays(
                    String(
                      Math.max(
                        1,
                        Math.ceil(
                          (Date.parse(g.expires_at) - Date.now()) / 86400000,
                        ),
                      ),
                    ),
                  );
                }}
              >
                {zh ? "调整到期时间" : "Change expiry"}
              </button>
            ) : null}
            <button
              type="button"
              disabled={busy}
              className="min-h-11 px-2 text-secondary"
              onClick={() => void save(g, true)}
            >
              {zh ? "撤销" : "Revoke"}
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}
