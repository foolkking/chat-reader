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

// A missing marker is meaningful only in the original, accessible job directory.
func programMarker(dir string) (marked, known bool) {
	if info, err := os.Lstat(dir); err != nil || !info.IsDir() {
		return false, false
	}
	path := filepath.Join(dir, "program-mutating")
	info, err := os.Lstat(path)
	if err != nil {
		return false, os.IsNotExist(err)
	}
	if !info.Mode().IsRegular() || info.Size() != 1 {
		return false, false
	}
	b, err := os.ReadFile(path)
	valid := err == nil && string(b) == "1"
	return valid, valid
}

func (e *engine) restoreProgram(dir, fp, phase string, j programJournal) error {
	// The adapter lock serializes this verification with a surviving switch.
	// A marker can precede the first stop, so it alone cannot prove a restore.
	outcome, err := e.h.perform("program-restore", j.Old, j.Next, fp, dir)
	if err == nil {
		marked, known := programMarker(dir)
		if known && phase == "program-switch" && outcome == "unchanged" {
			return e.endProgram("refused", "interrupted_before_maintenance")
		}
		// Older adapters returned an empty success after verifying the old
		// program. Only retain that recovery path with a valid mutation marker.
		if marked && (outcome == "restored" || outcome == "") {
			return e.endProgram("restored", "old_version_verified")
		}
	}
	return e.phase("recovery_required", "preserve_and_recover")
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
				if marked, known := programMarker(dir); known && !marked {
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
		} else {
			e.restoreProgram(dir, fp, phase, j)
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
		if job.Phase == "program-commit" {
			if _, err := e.h.perform("program-committed", j.Old, j.Next, e.st.Fingerprint, dir); err == nil {
				return e.finishProgram(j)
			}
		}
		return e.restoreProgram(dir, e.st.Fingerprint, job.Phase, j)
	}
	return e.phase("recovery_required", "preserve_and_recover")
}
