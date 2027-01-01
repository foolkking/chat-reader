"use client";

import { useEffect, useRef, useState } from "react";
import { withRequestDeadline } from "../lib/request-deadline";

export type Action = "prepare" | "apply" | "rollback";
export type Job = { id: string; phase: string; action: Action; reason?: string; target?: string; timings_ms?: Record<string, number> };
export type Plan = { mode: "program" | "full"; roles?: ("api" | "web")[]; reason?: string };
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

// The host verifies signatures and the installed pair. Older hosts can still
// advertise a full maintenance plan, which this panel must never submit.
export function canRunUpdate(state: State, action: Action): boolean {
  const rollback = action === "rollback";
  const target = rollback ? state.previous_id : state.target_id;
  if (!target || !/^[a-f0-9]{64}$/.test(target) || !/^[a-f0-9]{64}$/.test(state.revision)
    || target === state.revision || !(rollback ? state.previous : state.target)
    || state.job?.phase === "recovery_required" || (!rollback && state.blocked)) return false;
  if (action === "prepare") return !state.prepared && !state.plan;
  if (action === "apply" && (!state.prepared || !/^[a-f0-9]{32}$/.test(state.preparation ?? ""))) return false;
  const plan = rollback ? state.rollback_plan : state.plan;
  return plan?.mode === "program" && Array.isArray(plan.roles) && plan.roles.length > 0
    && plan.roles.every(role => role === "web" || role === "api")
    && new Set(plan.roles).size === plan.roles.length;
}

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

// A tab may reload while the host is switching. Retain only the public
// correlation hash, never a ticket, job ID, version, or replayable command.
const receiptKey = "chat-reader:pending-program-update";
function savedReceipt() {
  try {
    const hash = sessionStorage.getItem(receiptKey);
    return hash && /^[a-f0-9]{64}$/.test(hash) ? hash : null;
  } catch { return null; }
}

function forgetReceipt(hash: string | null) {
  try {
    if (hash && savedReceipt() === hash) sessionStorage.removeItem(receiptKey);
  } catch { /* Storage may be disabled after the command was accepted. */ }
}

async function readInitialState(signal: AbortSignal) {
  const hash = savedReceipt();
  const value = await request<State>(base, signal).catch(error => {
    if (!signal.aborted && message(error) === "ACCESS_DENIED") forgetReceipt(hash);
    throw error;
  });
  if (!hash || signal.aborted) return { value };
  const matches = value.job && await jobHash(value.job.id) === hash;
  if (signal.aborted) return { value };
  if (!matches) {
    forgetReceipt(hash);
    // Never obscure a host recovery instruction with a missing receipt.
    if (value.job?.phase !== "recovery_required") throw new Error("JOB_CHANGED");
  }
  return { value, tracked: matches ? value.job?.id : undefined, hash };
}

export function useVersionUpdate() {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"check" | "read" | Action | null>(null);
  const [checked, setChecked] = useState(false);
  const [disconnected, setDisconnected] = useState(false);
  const [retry, setRetry] = useState(0);
  // Keep the expected ID across a lost receipt and a manual refresh. The host
  // can still be reporting a successful job from before this request.
  const [trackedId, setTrackedId] = useState<string>();
  const receipt = useRef<string | null>(null);
  const completedHere = !!trackedId && state?.job?.id === trackedId && state.job.phase === "succeeded";
  const command = useRef<AbortController | null>(null);
  const active = state?.job && !finished.has(state.job.phase) ? state.job : null;
  const id = active?.id, operation = active?.action;

  useEffect(() => {
    const controller = new AbortController();
    readInitialState(controller.signal).then(({ value, tracked, hash }) => {
      if (controller.signal.aborted) return;
      receipt.current = hash ?? null;
      setTrackedId(tracked);
      setState(value);
    }).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => { controller.abort(); command.current?.abort(); };
  }, []);

  useEffect(() => {
    if ((state?.job && state.job.id === trackedId && finished.has(state.job.phase))
      || ["JOB_CHANGED", "ACCESS_DENIED", "UPDATE_STATE_CHANGED", "FRESH_LOGIN_REQUIRED"].includes(error)) {
      forgetReceipt(receipt.current);
      receipt.current = null;
    }
  }, [state, trackedId, error]);

  useEffect(() => {
    if (!id || busy) return;
    const controller = new AbortController();
    const { signal } = controller;
    const expectedHash = jobHash(id);
    let timer: number, failures = 0, mismatches = 0;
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
          mismatches = 0;
          const { phase, reason, timings_ms } = snapshot;
          setState(prev => prev?.job && prev.job.id === id ? { ...prev, job: { ...prev.job, phase, reason, timings_ms } } : prev);
          setDisconnected(false);
          if (phase === "recovery_required") return;
        } else {
          // A terminal projection alone cannot authorize a switch or identify the
          // installed release. Reconcile against the root-only state as it returns.
          const current = await request<State>(base, signal);
          if (signal.aborted) return;
          if (!current.job || current.job.id !== id) {
            // A dropped acknowledgement may precede the host's journal write.
            // Give it a second read, then let the administrator reconcile by
            // hand. Never poll a different job forever or replay the POST.
            if (++mismatches < 2) throw new Error("JOB_CHANGED");
            setTrackedId(id); setState(null); setDisconnected(false); setError("JOB_CHANGED");
            return;
          }
          mismatches = 0;
          setState(current);
          setDisconnected(false);
          if (finished.has(current.job.phase)) {
            setTrackedId(id);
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
        const initial = kind === "read" && !state ? await readInitialState(signal) : null;
        const value = initial?.value ?? (kind === "read"
          ? await request<State>(base, signal)
          : await request<State>(base + "/check", signal, {}));
        if (!signal.aborted) {
          if (initial?.tracked) {
            receipt.current = initial.hash ?? null;
            setTrackedId(initial.tracked);
          }
          if (active && value.job?.id !== active.id) {
            setTrackedId(active.id); setState(null); setDisconnected(false); setError("JOB_CHANGED");
            return;
          }
          setState(value); setChecked(kind === "check"); setDisconnected(false);
          if (active) setTrackedId(active.id);
        }
        return;
      }
      const target = kind === "rollback" ? state?.previous_id : state?.target_id;
      if (!state || !target || !canRunUpdate(state, kind)) return;
      const nextId = crypto.randomUUID().replaceAll("-", "");
      // Receipt must arrive before the host may fence the application. Never retry a POST.
      const ticket = await request<{ ready: boolean }>(base + "/ticket", signal, { id: nextId });
      if (!ticket.ready || signal.aborted) throw new Error("TICKET_UNAVAILABLE");
      const hash = await jobHash(nextId);
      if (signal.aborted) return;
      receipt.current = hash;
      try { sessionStorage.setItem(receiptKey, hash); } catch { /* In-memory tracking still works. */ }
      submitted = { id: nextId, action: kind, phase: "unconfirmed", target };
      setTrackedId(nextId);
      const result = await request<State>(base + "/" + kind, signal, {
        id: nextId, expected: state.revision, target,
        ...(kind === "apply" && state.preparation ? { preparation: state.preparation } : {}),
      });
      if (result.job?.id !== nextId) throw new Error("UNCONFIRMED");
      if (!signal.aborted) setState(result);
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
