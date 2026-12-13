"use client";

import { useEffect, useRef, useState } from "react";
import { withRequestDeadline } from "../lib/request-deadline";

export type Action = "prepare" | "apply" | "rollback";
export type Job = { id: string; phase: string; action: Action; reason?: string; target?: string; timings_ms?: Record<string, number> };
export type Plan = { mode: "program" | "full"; roles?: ("api" | "web")[]; reason?: string; recovery_at?: string };
type State = {
  source: string; channel: string; current: string; revision: string; target?: string; target_id?: string;
  previous?: string; previous_id?: string; notes?: string; blocked?: string; job?: Job; archive_bytes?: number;
  prepared?: boolean; download_ms?: number; ready_ms?: number; preparation?: string; plan?: Plan; rollback_plan?: Plan; last_full_ms?: number;
};
type Projection = Pick<Job, "phase" | "reason" | "timings_ms"> & { job_hash?: string };
const finished = new Set(["prepared", "succeeded", "restored", "refused", "recovery_required"]);
const base = "/api/admin/updates";
const statusPath = "/__updates/status";
const message = (e: unknown) => e instanceof Error ? e.message : "UNCONFIRMED";

function request<T>(path: string, signal: AbortSignal, data?: unknown): Promise<T> {
  return withRequestDeadline(async next => {
    const res = await fetch(path, {
      cache: "no-store", credentials: "same-origin", redirect: "error", signal: next,
      ...(data === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) }),
    });
    if (path !== statusPath && [401, 403].includes(res.status)) throw new Error("ACCESS_DENIED");
    if (!res.ok) throw new Error(String((await res.json().catch(() => ({}))).detail ?? res.status));
    return res.json();
  }, signal, path.endsWith("/check") ? 45_000 : 8_000);
}

async function jobHash(id: string) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(id));
  return Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, "0")).join("");
}

export function useVersionUpdate() {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"check" | "read" | Action | null>(null);
  const [checked, setChecked] = useState(false);
  const [disconnected, setDisconnected] = useState(false);
  const [retry, setRetry] = useState(0);
  const [completedHere, setCompletedHere] = useState(false);
  const command = useRef<AbortController | null>(null);
  const active = state?.job && !finished.has(state.job.phase) ? state.job : null;
  const id = active?.id, operation = active?.action;

  useEffect(() => {
    const controller = new AbortController();
    request<State>(base, controller.signal).then(value => {
      if (!controller.signal.aborted) setState(value);
    }).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => { controller.abort(); command.current?.abort(); };
  }, []);

  useEffect(() => {
    if (!id || busy) return;
    const controller = new AbortController();
    const { signal } = controller;
    const expectedHash = jobHash(id);
    let timer: number, failures = 0;
    // Poll serially. A replacement cookie in another tab must never complete this job.
    // The application can be offline for the full backup, migration and switch.
    async function poll() {
      try {
        let snapshot: Projection | null = null;
        if (operation !== "prepare") {
          snapshot = await request<Projection>(statusPath, signal).catch(() => null);
          if (!snapshot?.phase || snapshot.job_hash !== await expectedHash) snapshot = null;
        }
        if (signal.aborted) return;
        if (snapshot && (!finished.has(snapshot.phase) || snapshot.phase === "recovery_required")) {
          const { phase, reason, timings_ms } = snapshot;
          setState(prev => prev?.job && prev.job.id === id ? { ...prev, job: { ...prev.job, phase, reason, timings_ms } } : prev);
          setDisconnected(false);
          if (phase === "recovery_required") return;
        } else {
          // A terminal projection alone cannot authorize a switch or identify the
          // installed release. Reconcile against the root-only state as it returns.
          const current = await request<State>(base, signal);
          if (signal.aborted) return;
          if (!current.job || current.job.id !== id) throw new Error("JOB_CHANGED");
          setState(current);
          setDisconnected(false);
          if (finished.has(current.job.phase)) {
            setCompletedHere(current.job.phase === "succeeded");
            return;
          }
        }
        failures = 0;
      } catch (e) {
        if (signal.aborted) return;
        if (message(e) === "ACCESS_DENIED") { setState(null); setError("ACCESS_DENIED"); return; }
        failures++;
        setDisconnected(true);
      }
      timer = window.setTimeout(poll, failures ? Math.min(10_000, 1000 * 2 ** Math.min(failures, 4)) : 900);
    }
    const reconnect = () => setRetry(n => n + 1);
    window.addEventListener("online", reconnect);
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); window.removeEventListener("online", reconnect); };
  }, [id, operation, retry, busy]);

  async function run(kind: NonNullable<typeof busy>) {
    if (command.current || (active && kind !== "read")) return;
    const controller = new AbortController();
    command.current = controller;
    const signal = controller.signal;
    setBusy(kind); setError(""); setChecked(false);
    let submitted: Job | undefined;
    try {
      if (kind === "read" || kind === "check") {
        const value = kind === "read" ? await request<State>(base, signal) : await request<State>(base + "/check", signal, {});
        if (!signal.aborted) {
          setState(value); setChecked(kind === "check"); setDisconnected(false);
          if (active && value.job?.id === active.id && value.job.phase === "succeeded") setCompletedHere(true);
        }
        return;
      }
      const target = kind === "rollback" ? state?.previous_id : state?.target_id;
      if (!state || !target) return;
      const nextId = crypto.randomUUID().replaceAll("-", "");
      // Receipt must arrive before the host may fence the application. Never retry a POST.
      const ticket = await request<{ ready: boolean }>(base + "/ticket", signal, { id: nextId });
      if (!ticket.ready || signal.aborted) throw new Error("TICKET_UNAVAILABLE");
      submitted = { id: nextId, action: kind, phase: "unconfirmed", target };
      setCompletedHere(false);
      const result = await request<State>(base + "/" + kind, signal, {
        id: nextId, expected: state.revision, target,
        ...(kind === "apply" && state.preparation ? { preparation: state.preparation } : {}),
      });
      if (result.job?.id !== nextId) throw new Error("UNCONFIRMED");
      if (!signal.aborted) { setState(result); setCompletedHere(result.job.phase === "succeeded"); }
    } catch (e) {
      if (signal.aborted) return;
      const code = message(e);
      if (code === "ACCESS_DENIED") { setState(null); setError(code); }
      else if (kind === "read" && active) setRetry(n => n + 1);
      else if (submitted && state && !["UPDATE_STATE_CHANGED", "FRESH_LOGIN_REQUIRED"].includes(code)) {
        setState({ ...state, job: submitted }); setDisconnected(true);
      } else {
        setError(code);
        if (code === "UPDATE_STATE_CHANGED" || code === "FRESH_LOGIN_REQUIRED") {
          const latest = await request<State>(base, signal).catch(() => null);
          if (!signal.aborted) setState(latest);
        }
      }
    } finally {
      command.current = null;
      if (!signal.aborted) setBusy(null);
    }
  }
  return { state, error, busy, checked, active, disconnected, completedHere, run };
}
