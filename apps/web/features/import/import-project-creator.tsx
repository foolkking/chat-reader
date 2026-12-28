"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ApiRequestError, createProject } from "../../lib/api";
import { authenticationGeneration } from "../../lib/offline-access";
import type { ProjectRead } from "../../lib/types";
import { projectMutationError } from "../projects/project-error-copy";

type ProjectOption = Pick<ProjectRead, "id" | "name" | "is_default" | "is_archived">;

export function ImportProjectCreator({ zh, disabled, name, projects, onName, onUse, onCreating, refresh }: {
  zh: boolean;
  disabled: boolean;
  name: string | null;
  projects: ProjectOption[];
  onName: (name: string | null) => void;
  onCreating: (value: boolean) => void;
  onUse: (project: ProjectOption, created?: ProjectRead) => void;
  refresh: () => Promise<ProjectOption[] | null>;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const flight = useRef(0);
  const [running, setRunning] = useState<"creating" | "checking" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const open = name !== null;
  const cleaned = name?.trim() ?? "";
  const tooLong = Array.from(cleaned).length > 120;
  const match = projects.find(project => project.name === cleaned && !project.is_default && !project.is_archived);
  const locked = disabled || !!running;
  const restore = useRef(false);
  useEffect(() => {
    if (open) input.current?.focus();
    else if (restore.current && !disabled) { toggle.current?.focus(); restore.current = false; }
  }, [open, disabled]);
  useEffect(() => () => { flight.current++; onCreating(false); }, [onCreating]);

  function close() {
    setProblem(null);
    setUnconfirmed(false);
    restore.current = true;
    onName(null);
  }
  const active = useRef(false);
  async function submit(checkOnly = false) {
    if (locked || active.current || !cleaned || tooLong) return;
    if (match && !checkOnly) { close(); onUse(match); return; }
    const generation = authenticationGeneration();
    const token = ++flight.current;
    const current = () => flight.current === token && generation === authenticationGeneration();
    active.current = true;
    onCreating(true);
    setRunning(checkOnly ? "checking" : "creating");
    setProblem(null);
    try {
      if (!checkOnly) {
        if (navigator.onLine === false) {
          setProblem(zh ? "当前离线，项目名称已保留。联网后可再试。" : "Offline. Your project name is kept. Try again when connected.");
          return;
        }
        try {
          const created = await createProject({ name: cleaned });
          if (!current()) return;
          if (!created?.id || created.name !== cleaned || created.is_default !== false || created.is_archived !== false) {
            throw new Error("Unconfirmed project");
          }
          close();
          onUse(created, created);
          return;
        } catch (error) {
          if (!current()) return;
          if (error instanceof ApiRequestError && error.status >= 400 && error.status < 500
            && ![400, 408, 409, 429].includes(error.status)) {
            setProblem(projectMutationError(error, zh, "create"));
            return;
          }
          // A name collision can involve an archived/default project. A lost
          // response can involve a project another tab created. Never guess.
          setUnconfirmed(!(error instanceof ApiRequestError && [400, 409].includes(error.status)));
          setRunning("checking");
        }
      }
      const rows = await refresh().catch(() => null);
      if (!current()) return;
      if (!rows) {
        setProblem(zh ? "暂时无法核对项目，请重新读取列表。" : "Could not check projects. Reload the list.");
      } else if (!rows.some(row => row.name === cleaned && !row.is_default && !row.is_archived)) {
        setProblem(zh ? "未找到可用的同名项目。请检查名称或已归档项目。" : "No active project with this name. Check the name or archived projects.");
      }
    } finally {
      if (current()) { active.current = false; setRunning(null); onCreating(false); }
    }
  }

  return !open ? <button ref={toggle} type="button" disabled={disabled} aria-expanded={false}
    className="min-h-11 px-2 text-sm font-medium text-accent disabled:opacity-50" onClick={() => onName("")}>
    {zh ? "新建项目" : "New project"}
  </button> : <div className="mt-2 w-full space-y-2 text-sm" role="group" aria-labelledby={id}>
    <label id={id} htmlFor={`${id}-name`} className="block font-medium text-primary">{zh ? "新项目名称" : "New project name"}</label>
    <input id={`${id}-name`} ref={input} className="min-h-11 w-full rounded-md border border-ui bg-surface px-3 text-primary focus-visible:ring-2 focus-visible:ring-[var(--focus)]"
      value={name} disabled={locked} autoComplete="off" aria-invalid={tooLong}
      onChange={event => { onName(event.currentTarget.value); setProblem(null); setUnconfirmed(false); }}
      onKeyDown={event => {
        if (event.nativeEvent.isComposing || event.keyCode === 229) return;
        if (event.key === "Enter" || event.key === "Escape") {
          event.preventDefault(); event.stopPropagation();
          if (event.key === "Escape") close();
          else if (!unconfirmed && !match) void submit();
        }
      }} />
    {tooLong ? <p role="alert" className="text-[var(--danger)]">{zh ? "名称最多 120 个字符。" : "Use up to 120 characters."}</p>
      : match ? <p role="status">{zh ? "已有同名项目，可以直接选用。" : "A project with this name already exists."}</p>
      : problem ? <p role="alert" className="text-[var(--danger)]">{problem}</p> : null}
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" disabled={locked || !cleaned || tooLong} className="btn-secondary min-h-11 px-3" onClick={() => void submit()}>
        {running === "creating" ? (zh ? "正在创建…" : "Creating…") : running ? (zh ? "正在核对…" : "Checking…")
          : match ? (zh ? "选用已有项目" : "Use existing project")
          : unconfirmed ? (zh ? "重试创建" : "Retry creation") : (zh ? "创建并选用" : "Create and select")}
      </button>
      {problem && !match && <button type="button" disabled={locked} className="min-h-11 px-2 text-accent" onClick={() => void submit(true)}>
        {zh ? "重新核对项目" : "Check projects again"}</button>}
      <button type="button" disabled={!!running} className="min-h-11 px-2" onClick={close}>{zh ? "取消" : "Cancel"}</button>
    </div>
  </div>;
}
