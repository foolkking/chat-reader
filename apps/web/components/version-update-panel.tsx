"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, CircleAlert, CircleCheck, CloudOff, Download, LoaderCircle, RefreshCw } from "lucide-react";
import { usePreferences } from "./preferences-provider";
import { readAppInfo, type AppInfo } from "../lib/auth-client";
import { buildRevision } from "../lib/help-diagnostics";
import { canRunUpdate, useVersionUpdate, type Action, type Job, type Plan } from "./use-version-update";

type Copy = (zh: string, en: string) => string;
const secondary = "btn-secondary min-h-11 px-3 text-sm disabled:opacity-60";
const primary = "btn-primary inline-flex min-h-11 items-center justify-center gap-2 px-3 text-sm disabled:opacity-60";
const failures: Record<string, [string, string]> = {
  public_probe_failed: ["站点验证失败。请检查主域名和别名的 HTTPS、访问规则及构建版本。", "Site verification failed. Check HTTPS, access rules and builds on the primary domain and alias."],
  insufficient_space: ["服务器磁盘空间不足。请检查更新临时空间和保留的应用镜像；系统不会自动删除备份或镜像。", "The server needs more disk space. Check update staging space and retained application images; backups and images are never deleted automatically."],
  configuration_or_runtime: ["请核对站点入口、配置、挂载和运行版本是否与登记信息一致。", "Check the site, configuration, mounts and running builds against the enrolled setup."],
  capacity_or_images: ["空间或镜像校验未通过。请检查服务器可用空间和镜像完整性。", "Check available disk space and image integrity on the server."],
  configuration_changed: ["配置已变更，请核对后重新准备。", "Configuration changed. Review it and prepare again."],
  download_verification: ["下载或文件校验失败。请检查发布源和网络后重试。", "The download or verification failed. Check the release source and connection before retrying."],
  source_changed: ["发布内容有变，请重新检查更新。", "The release changed. Check for updates again."],
  job_storage: ["无法写入任务目录，请检查服务器存储和权限。", "Could not write the job directory. Check storage and permissions."],
  recovery_or_profile: ["无法验证只读程序配置或当前运行版本。请核对宿主配置与服务状态后重试。", "The read-only program profile or current runtime could not be verified. Check the host configuration and service state."],
  unsafe_rollback: ["无法确认应用版本回滚安全。请核对当前与上一应用版本。", "The application-version rollback could not be verified. Check the current and previous application releases."],
  program_transition_required: ["此版本组合没有经过签名验证的应用级切换证明；网页更新不会改数据库、做完整维护或自动降级数据。", "This release pair has no signed application-only transition proof. Web updates will not alter the database, run full maintenance, or roll data back."],
  program_rollback_unavailable: ["没有可验证的应用版本回滚准备；数据不会回滚。请检查更新状态并保留当前版本。", "No verified application rollback is available. Data will not be rolled back. Check update status and keep the current version."],
  interrupted_before_maintenance: ["维护前中断，请重新检查更新。", "Interrupted before maintenance. Check for updates again."],
  FRESH_LOGIN_REQUIRED: ["服务器仍运行旧版更新 API，本次操作未启动。请先部署修复版本，无需重新登录。", "The old update API refused this operation before it started. Deploy the fix. You do not need to sign in again."],
  UPDATER_UNAVAILABLE: ["宿主机更新器未接入或暂不可用，请检查服务连接。", "The host updater is unavailable. Check the service connection."],
  UPDATE_CHECK_FAILED: ["无法核验发布源，请检查网络和签名配置后重试。", "Could not verify the release source. Check connectivity and signing configuration."],
  UPDATE_STATE_CHANGED: ["更新状态已变化，请核对当前版本后重试。", "Update state changed. Review the current version before retrying."],
  JOB_CHANGED: ["未找到本次操作的回执。请重新获取状态并核对当前版本，再决定是否重试。", "No matching operation was found. Refresh status and check the installed version before retrying."],
  ACCESS_DENIED: ["当前会话无权管理更新，请恢复管理员访问权限。", "Administrator access is required. Restore access and retry."],
};
const phases: Record<string, [string, string]> = {
  admission: ["正在检查更新条件", "Checking prerequisites"], downloading: ["正在下载并校验镜像", "Downloading and verifying images"],
  staging: ["正在核验并预装镜像", "Verifying and loading images"], fencing: ["正在暂停写入", "Pausing writes"],
  draining: ["正在等待后台任务完成", "Waiting for background jobs"], backup: ["正在备份数据库和文件", "Backing up the database and files"],
  migration: ["正在检查并迁移数据库", "Checking and migrating the database"], switching: ["正在切换应用版本", "Switching application versions"],
  health: ["正在验证站点和后台任务", "Checking the site and worker"], commit: ["正在确认版本", "Confirming the installed version"],
  "program-switch": ["正在切换程序", "Switching programs"], "program-health": ["正在检查站点和后台任务", "Checking the site and worker"],
  "program-commit": ["正在确认程序版本", "Confirming program versions"], unconfirmed: ["正在确认操作是否已启动", "Confirming whether the operation started"],
};

function Progress({ job, copy, offline, program, reconnect }: { job: Job; copy: Copy; offline: boolean; program: boolean; reconnect: () => void }) {
  const preparing = job.action === "prepare";
  const steps = preparing ? [
    [copy("检查", "Check"), "admission"], [copy("下载", "Download"), "downloading"], [copy("验证", "Verify"), "staging"],
  ] : program || job.phase.startsWith("program-") ? [
    [copy("检查", "Check"), "admission"], [copy("切换", "Switch"), "program-switch"], [copy("复核", "Verify"), "program-health", "program-commit"],
  ] : [
    [copy("准备", "Prepare"), "admission", "fencing", "draining"], [copy("备份", "Backup"), "backup"],
    [copy("切换", "Switch"), "migration", "switching"], [copy("复核", "Verify"), "health", "commit"],
  ];
  const index = steps.findIndex(([, ...values]) => values.includes(job.phase));
  const title = phases[job.phase] ? copy(...phases[job.phase]) : copy("正在更新", "Updating");
  return <div className="rounded-lg bg-subtle p-3">
    <div className="flex items-center gap-2 text-sm font-medium" role="status" aria-atomic="true">
      {offline ? <CloudOff aria-hidden="true" className="size-4 shrink-0" /> : <LoaderCircle aria-hidden="true" className="size-4 shrink-0 text-[var(--link)] motion-safe:animate-spin" />}
      <span key={job.phase} className="version-phase">{offline ? copy("正在重新连接", "Reconnecting") : title}</span>
    </div>
    {index >= 0 && <ol className="my-3 flex gap-1.5" aria-label={copy("更新阶段", "Update stages")}>
      {steps.map(([name], i) => <li key={name} aria-current={i === index ? "step" : undefined}
        className={`min-w-0 flex-1 text-xs ${i === index ? "font-semibold text-primary" : "text-secondary"}`}>
        <span className={`mb-1.5 block h-1 rounded-full ${i < index ? "bg-[var(--link)]" : i === index ? "bg-accent" : "bg-[var(--border)]"} ${i === index && !offline ? "version-stage-active" : ""}`} />
        <span className="flex items-center gap-1">{i < index && <Check aria-label={copy("已完成", "Done")} className="size-3 shrink-0 text-[var(--link)]" />}{name}</span>
      </li>)}
    </ol>}
    <p className="mt-1 text-xs leading-5 text-secondary">{offline
      ? copy(`上次状态为「${title}」。将自动重试，请勿重复提交。`, `Last status: ${title}. Retrying automatically. Do not resubmit.`)
      : preparing ? copy("当前服务在线，验证完成后由你确认重启。", "Service stays online. You confirm the restart after verification.")
      : copy("请保留此页面，进度会自动更新。", "Keep this page open for live progress.")}</p>
    {offline && <button type="button" className={`${secondary} mt-2`} onClick={reconnect}>{copy("重新获取状态", "Refresh status")}</button>}
  </div>;
}

function Confirmation({ plan, copy }: { plan: Plan; copy: Copy }) {
  return <>
    <p className="text-sm"><strong>{copy("仅换程序", "Program-only update")}</strong> · {plan.roles?.map(r => r === "api" ? "API" : "Web").join(" + ")}</p>
    <p>{copy("不备份或修改数据，不运行迁移；数据库和文件保持最新。后台任务继续运行，失败时只恢复应用程序。进行中的请求可能延长切换时间。", "No data backup, data changes or migrations. The database and files stay current. The worker stays online; failures restore application code only. In-flight requests may extend the switch.")}</p>
  </>;
}

export function VersionUpdatePanel({ onTrackingChange }: { onTrackingChange: (tracking: boolean) => void }) {
  const zh = usePreferences().resolvedLocale === "zh-CN";
  const copy: Copy = (cn, en) => zh ? cn : en;
  const { state, error, busy, checked, active, disconnected, completedHere, run } = useVersionUpdate();
  const [action, setAction] = useState<Exclude<Action, "prepare"> | null>(null);
  const [app, setApp] = useState<AppInfo | null>(null);
  const focus = useRef<HTMLDivElement>(null);
  const controls = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    void readAppInfo(controller.signal).then(info => { if (!controller.signal.aborted) setApp(info); }).catch(() => undefined);
    return () => controller.abort();
  }, []);
  const job = state?.job, recovery = job?.phase === "recovery_required";
  const refused = job?.phase === "refused" && (!checked || job.target === (job.action === "rollback" ? state?.previous_id : state?.target_id));
  const issue = error || (refused ? job?.reason || "refused" : "");
  const web = buildRevision(process.env.NEXT_PUBLIC_BUILD_REVISION)?.slice(0, 12);
  const api = buildRevision(app?.revision)?.slice(0, 12);
  const inFlight = !!active || busy === "prepare" || busy === "apply" || busy === "rollback";
  const ready = !!state && canRunUpdate(state, "apply");
  const prepare = !!state && canRunUpdate(state, "prepare");
  const rollback = !!state && canRunUpdate(state, "rollback");
  const plan = action && state && canRunUpdate(state, action)
    ? action === "rollback" ? state.rollback_plan : state.plan : undefined;
  useEffect(() => { onTrackingChange(inFlight); }, [inFlight, onTrackingChange]);
  const confirm = (kind: "apply" | "rollback") => {
    setAction(kind);
    requestAnimationFrame(() => focus.current?.focus());
  };
  const start = (kind: Action) => {
    setAction(null); void run(kind);
    requestAnimationFrame(() => focus.current?.focus());
  };
  return <section aria-label={copy("版本更新", "Version updates")} className="grid min-w-0 gap-3 pb-4 text-sm [overflow-wrap:anywhere]">
    {state && <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
      <span className="text-secondary">{copy("当前", "Installed")}</span><strong>{state.current === "legacy" ? state.revision.slice(0, 12) : state.current}</strong>
      {state.target && <><ArrowRight aria-hidden="true" className="size-3.5 self-center text-secondary" /><span className="sr-only">{copy("可用版本", "Available")}</span><strong className="text-[var(--link)]">{state.target}</strong>
        {!!state.archive_bytes && <span className="text-xs tabular-nums text-secondary">{(state.archive_bytes / 1048576).toFixed(1)} MiB</span>}</>}
    </div>}
    <div ref={focus} tabIndex={-1} className="grid min-w-0 gap-2 focus-visible:rounded-md focus-visible:outline-offset-2">
      {!state && !error && <p role="status">{copy("正在读取版本…", "Reading version…")}</p>}
      {active ? <Progress job={active} copy={copy} offline={disconnected} program={(active.action === "rollback" ? state?.rollback_plan : state?.plan)?.mode === "program"} reconnect={() => void run("read")} />
        : inFlight ? <p role="status">{copy("正在提交，请稍候…", "Submitting…")}</p> : null}
      {!inFlight && !action && <>
        {recovery && <p role="alert" className="text-[var(--danger)]">{copy("需人工恢复。请保留现场和备份，在隔离实例验证恢复。切勿降库或删除数据卷。", "Manual recovery required. Preserve backups and verify recovery in isolation. Do not downgrade or delete volumes.")}</p>}
        {issue && !recovery && <div role="alert" className="flex gap-2 rounded-lg bg-[var(--danger-soft)] p-3 text-[var(--danger)]">
          <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" /><div>{refused && !error && <p className="mb-1 font-medium">{copy("检查未通过，版本未切换", "Check failed. Version unchanged.")}</p>}
          <p className="text-xs leading-5">{failures[issue] ? copy(...failures[issue]) : copy("无法确认更新状态，请重新获取。", "Could not confirm the update state. Refresh status.")}</p></div></div>}
        {job?.phase === "restored" && <p role="alert">{copy("切换未完成，已恢复原程序并核验数据库。", "Switch failed. The original program was restored and the database verified.")}</p>}
        {state?.blocked && <p role="alert">{state.blocked === "program_transition_required" ? copy(...failures.program_transition_required) : copy("此版本与当前数据库或扩展不兼容，不能升级。", "This release is incompatible with the current database or extensions.")}</p>}
        {state?.target_id && !issue && !recovery && !state.blocked && !ready && !prepare && <div role="alert" className="grid gap-1 rounded-lg bg-subtle p-3">
          <strong>{copy("网页更新不可用", "Web update unavailable")}</strong>
          <p className="text-xs leading-5 text-secondary">{state.plan?.mode === "full"
            ? copy("此版本需要单独维护。请联系服务器管理员，当前服务仍在运行。", "This version requires separate maintenance. Contact the server administrator. The current service stays online.")
            : copy("无法确认要替换的程序。请重新检查更新，若仍不可用，请核对宿主更新器。", "The application switch could not be verified. Check for updates again. If this persists, check the host updater.")}</p>
        </div>}
        {state && ready && !issue && <div><p role="status" className="font-medium text-[var(--link)]">{copy("验证通过，等待确认重启", "Verified. Ready to restart.")}</p><p className="mt-1 text-xs text-secondary">{copy("传输", "Transfer")} {((state.download_ms ?? 0) / 1000).toFixed(1)} s · {copy("含验证总计", "Total with verification")} {((state.ready_ms ?? 0) / 1000).toFixed(1)} s</p></div>}
        {completedHere && !checked && !issue && <div className="version-phase flex items-center gap-2 font-medium text-[var(--link)]"><CircleCheck className="size-4" aria-hidden="true" /><p role="status">{job?.action === "rollback" ? copy("回滚完成", "Rollback complete") : copy("更新完成", "Update complete")}</p></div>}
        {checked && !state?.target && !issue && <p role="status">{copy("已是最新版本", "Up to date")}</p>}
      </>}
      {action && plan ? <div className="grid gap-2 rounded-lg bg-subtle p-3 text-xs leading-5">
        <p className="text-sm font-medium">{action === "apply" ? copy("重启并切换到", "Restart into") : copy("确认回滚到", "Roll back to")} <strong>{action === "apply" ? state?.target : state?.previous}</strong>{copy("？", "?")}</p>
        <Confirmation copy={copy} plan={plan} />
        <div className="mt-1 flex flex-wrap gap-2"><button type="button" disabled={!!busy} className={primary} onClick={() => start(action)}>{action === "apply" ? copy("确认重启", "Confirm restart") : copy("确认回滚", "Confirm rollback")}</button>
          <button type="button" className={secondary} onClick={() => { setAction(null); requestAnimationFrame(() => controls.current?.querySelector<HTMLButtonElement>(`[data-action="${action}"]`)?.focus()); }}>{copy("取消", "Cancel")}</button></div>
      </div> : !inFlight && !recovery && <div ref={controls} className="flex flex-wrap gap-2">
        {completedHere && <button type="button" className={primary} onClick={() => window.location.reload()}><RefreshCw aria-hidden="true" className="size-4" />{copy("刷新页面", "Reload page")}</button>}
        {(ready || prepare) && !error && <button type="button" data-action="apply" disabled={!!busy} className={primary} onClick={() => ready ? confirm("apply") : start("prepare")}>
          {!ready && <Download aria-hidden="true" className="size-4" />}{ready ? copy("重启并升级…", "Restart to upgrade…") : copy("下载并验证", "Download and verify")}</button>}
        {(state || error) && <button type="button" className={secondary} disabled={!!busy} onClick={() => void run(error && error !== "UPDATE_CHECK_FAILED" ? "read" : "check")}>
          {busy ? copy("正在检查…", "Checking…") : error && error !== "UPDATE_CHECK_FAILED" ? copy("重新获取状态", "Refresh status") : copy("检查更新", "Check for updates")}</button>}
        {state && rollback && !error && <button type="button" data-action="rollback" className="btn-ghost min-h-11 px-2 text-sm text-secondary" disabled={!!busy} onClick={() => confirm("rollback")}>{copy("回滚到", "Roll back to")} {state.previous}…</button>}
      </div>}
    </div>
    <div className="flex min-w-0 flex-wrap items-start gap-x-5 text-xs text-secondary">
      {state?.notes && <details className="min-w-0 open:w-full"><summary className="min-h-11 cursor-pointer content-center">{copy("变更日志", "Release notes")}</summary><p className="max-h-52 overflow-auto whitespace-pre-wrap pb-2 leading-5">{state.notes}</p></details>}
      <details className="min-w-0 open:w-full"><summary className="min-h-11 cursor-pointer content-center">{copy("版本详情", "Build details")}</summary>
        {state && <p className="mb-1">{state.source} · {state.channel === "stable" ? copy("稳定版", "Stable") : copy("含预览版", "Includes previews")}</p>}
        <p>{copy("网页构建", "Web build")} {web ?? "—"} · API {app?.api_version ?? "—"}{api ? ` · ${api}` : ""}</p></details>
    </div>
  </section>;
}
