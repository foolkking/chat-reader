package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
)

type programJournal struct {
	Old, Next Release
	Plan      cutover
	Stage     string
	Rollback  bool
}

func (e *engine) endProgram(phase, reason string) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	// A new container/recovery check needs a fresh prepared receipt even if
	// the program was restored to the original human-readable version.
	e.st.Prepared = nil
	return e.phaseLocked(phase, reason)
}

func (e *engine) finishProgram(j programJournal) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.st.Previous = &j.Old
	e.st.Current = j.Next
	e.st.FastPrevious = &fastPair{StageID: j.Stage, Plan: j.Plan}
	e.st.Candidate = nil
	e.st.Prepared = nil
	return e.phaseLocked("succeeded", "")
}

// Preflight includes live HTTPS probes. A receipt valid at the click can
// expire before the first stop. Check and record the decision under one lock.
// Once a switch starts, recovery must still work after the receipt expires.
func (e *engine) beginProgramSwitch(id, fingerprint string, j programJournal) bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	s := &e.st
	if s.Job == nil || s.Job.ID != id || s.Job.Phase != "admission" {
		return false
	}
	ok := s.Fingerprint == fingerprint && reflect.DeepEqual(s.Current, j.Old) &&
		s.Job.Expected == identity(j.Old) && s.Job.Target == identity(j.Next)
	if j.Rollback {
		ok = ok && s.Job.Action == "rollback" && s.canRollBackProgram() &&
			s.FastPrevious.StageID == j.Stage && reflect.DeepEqual(s.FastPrevious.Plan, j.Plan) &&
			reflect.DeepEqual(*s.Previous, j.Next)
	} else {
		ok = ok && s.Job.Action == "apply" && s.ready() && s.Prepared.Configuration == nil &&
			s.Prepared.JobID == j.Stage && reflect.DeepEqual(s.Prepared.Plan, j.Plan) &&
			reflect.DeepEqual(programLayout(s.Current, s.Prepared.Candidate.Release, j.Plan.Roles), j.Next)
	}
	if !ok {
		s.Prepared = nil
		e.phaseLocked("refused", "source_changed")
		return false
	}
	if e.phaseLocked("program-switch", "") != nil {
		s.Prepared = nil
		e.phaseLocked("refused", "job_storage")
		return false
	}
	return true
}

func (e *engine) program(dir string, old, next Release, fp, stage string, p cutover, action string) {
	j := programJournal{old, next, p, stage, action == "rollback"}
	if atomic(filepath.Join(dir, "program.json"), j, 0600) != nil {
		e.phase("refused", "job_storage")
		return
	}
	call := func(op string) error {
		_, err := e.h.perform(op, old, next, fp, dir)
		return err
	}
	if err := call("program-preflight"); err != nil {
		e.endProgram("refused", refusalReason(err, "recovery_or_profile"))
		return
	}
	if !e.beginProgramSwitch(filepath.Base(dir), fp, j) {
		return
	}
	for _, phase := range []string{"program-switch", "program-health", "program-commit"} {
		recorded := phase == "program-switch" || e.phase(phase, "") == nil
		if recorded {
			err := call(phase)
			if err == nil {
				continue
			}
			// Only a capacity refusal before the host's first mutation can
			// bypass recovery. An ambiguous marker still requires verification.
			if phase == "program-switch" && errors.Is(err, errSpace) {
				_, markerErr := os.Lstat(filepath.Join(dir, "program-mutating"))
				if info, dirErr := os.Lstat(dir); dirErr == nil && info.IsDir() && os.IsNotExist(markerErr) {
					e.endProgram("refused", "insufficient_space")
					return
				}
			}
		}
		if recorded && phase == "program-commit" {
			// A lost reply is not permission to switch or commit again.
			// Only the host can confirm live roles, health and both pointers.
			info, err := os.Lstat(filepath.Join(dir, "program-pointers"))
			if err == nil && info.Mode().IsRegular() && call("program-committed") == nil {
				e.finishProgram(j)
				return
			}
		} else if call("program-restore") == nil {
			// Commit was never sent. The host verifies the old pointer, role
			// identities and mounts before restoring even a partial switch.
			e.endProgram("restored", "old_version_verified")
			return
		}
		e.phase("recovery_required", "preserve_and_recover")
		return
	}
	e.finishProgram(j)
}

func (e *engine) reconcileProgram(dir string) error {
	var j programJournal
	job := e.st.Job
	if readJSON(filepath.Join(dir, "program.json"), &j) == nil && j.Plan.Mode == "program" && idRE.MatchString(j.Stage) &&
		identity(j.Old) == job.Expected && identity(j.Next) == job.Target && identity(e.st.Current) == job.Expected {
		call := func(op string) bool {
			_, err := e.h.perform(op, j.Old, j.Next, e.st.Fingerprint, dir)
			return err == nil
		}
		if job.Phase == "program-commit" && call("program-committed") {
			return e.finishProgram(j)
		}
		if call("program-restore") {
			return e.endProgram("restored", "old_version_verified")
		}
	}
	return e.phase("recovery_required", "preserve_and_recover")
}
