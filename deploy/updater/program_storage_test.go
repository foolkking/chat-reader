package main

import (
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

// Keep the previously durable file available for the restart check. A
// directory at its destination makes rename fail even when running as root.
func obstructReceipt(t *testing.T, path string) func() {
	t.Helper()
	prior := path + ".before"
	err := os.Rename(path, prior)
	if err != nil && !os.IsNotExist(err) {
		t.Fatal(err)
	}
	if x := os.Mkdir(path, 0700); x != nil {
		t.Fatal(x)
	}
	return func() {
		if x := os.Remove(path); x != nil {
			t.Fatal(x)
		}
		if err == nil {
			if x := os.Rename(prior, path); x != nil {
				t.Fatal(x)
			}
		}
	}
}

type receiptHost struct {
	programHost
	after func(string)
}

func (h *receiptHost) perform(op string, old, next Release, fp, dir string) (string, error) {
	reply, err := h.programHost.perform(op, old, next, fp, dir)
	h.after(op)
	return reply, err
}

func receiptFixture(t *testing.T) (*engine, *receiptHost, func()) {
	t.Helper()
	e, _, run := fixture(t)
	c := *e.st.Candidate
	c.Release.Transition = pair(e.st.Current, c.Release)
	h := &receiptHost{after: func(string) {}}
	e.st.Candidate, e.s, e.h = &c, fakeSource{c, false}, h
	return e, h, run
}

func TestFailedAdmissionDoesNotLeaveAnOwnerlessJob(t *testing.T) {
	for _, file := range []string{"state.json", "progress.json"} {
		t.Run(file, func(t *testing.T) {
			e, h, _ := receiptFixture(t)
			i := intent{ID: strings.Repeat("1", 32), Expected: identity(e.st.Current), Target: identity(e.st.Candidate.Release)}
			if _, err := e.ticket(i.ID); err != nil {
				t.Fatal(err)
			}
			launched := 0
			e.launch = func(func()) { launched++ }
			dir := e.root
			if file == "progress.json" {
				dir = e.public
			}
			restore := obstructReceipt(t, filepath.Join(dir, file))
			if e.start("prepare", i) == nil {
				t.Fatal("missing admission receipt accepted")
			}
			restore()
			if j := e.view().Job; j == nil || j.ID != i.ID || j.Phase != "refused" || j.Reason != "job_storage" {
				t.Fatal("admission did not close", j)
			}
			_ = e.start("prepare", i)
			if launched != 0 || len(h.calls) != 0 {
				t.Fatal("replayed an unacknowledged command")
			}
			accepted(t, e, "prepare", e.st.Candidate.Release, "2")
			if launched != 1 {
				t.Fatal("a new explicit attempt was stranded")
			}
		})
	}
}

func TestProgramReceiptFailureBeforeAndAfterCutover(t *testing.T) {
	for _, tc := range []struct {
		after, phase string
		ops          []string
	}{
		{"space", "refused", []string{"admit", "classify-program", "space"}},
		{"download", "refused", []string{"admit", "classify-program", "space"}},
		{"program-preflight", "refused", []string{"program-preflight"}},
		{"program-switch", "restored", []string{"program-preflight", "program-switch", "program-restore"}},
		{"program-health", "restored", []string{"program-preflight", "program-switch", "program-health", "program-restore"}},
		{"program-commit", "succeeded", []string{"program-preflight", "program-switch", "program-health", "program-commit"}},
	} {
		t.Run(tc.after, func(t *testing.T) {
			e, h, run := receiptFixture(t)
			original := e.st.Current
			i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
			if strings.HasPrefix(tc.after, "program-") {
				run()
				i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
			}
			h.calls = nil
			var restore func()
			h.after = func(op string) {
				if op == tc.after {
					restore = obstructReceipt(t, filepath.Join(e.public, "progress.json"))
				}
			}
			if tc.after == "download" {
				e.s = receiptSource{e.s, func() { h.after("download") }}
			}
			run()
			if restore == nil {
				t.Fatal("fault not reached")
			}
			restore()
			if j := e.view().Job; j.Phase != tc.phase || j.ID != i.ID || e.st.Prepared != nil ||
				!reflect.DeepEqual(h.calls, tc.ops) {
				t.Fatal("stranded command or repeated host action", j.Phase, h.calls)
			}
			if tc.phase != "succeeded" && !reflect.DeepEqual(e.st.Current, original) {
				t.Fatal("unconfirmed image recorded")
			}
			dir := filepath.Join(e.root, "jobs", i.ID)
			if _, err := os.Lstat(filepath.Join(dir, archiveName)); !os.IsNotExist(err) {
				t.Fatal("transfer left after receipt failure")
			}
			restartAndVerifyReceipt(t, e, h, i.ID, tc.phase)
		})
	}
}

type receiptSource struct {
	originSource
	after func()
}

func (s receiptSource) download(c candidate, path string) (os.FileInfo, error) {
	f, err := s.originSource.download(c, path)
	s.after()
	return f, err
}

func restartAndVerifyReceipt(t *testing.T, e *engine, h *receiptHost, id, phase string) {
	t.Helper()
	h.calls = nil
	restarted := &engine{root: e.root, public: e.public, h: h}
	if readJSON(filepath.Join(e.root, "state.json"), &restarted.st) != nil || restarted.reconcile() != nil {
		t.Fatal("could not recover durable state")
	}
	for _, file := range []string{filepath.Join(e.public, "progress.json"), filepath.Join(e.root, "jobs", id, "result.json")} {
		var j job
		if readJSON(file, &j) != nil || j.ID != id || j.Phase != phase || !reflect.DeepEqual(&j, restarted.st.Job) {
			t.Fatal("receipt mismatch", filepath.Base(file), j.Phase)
		}
	}
	if len(h.calls) != 0 {
		t.Fatal("replayed a terminal action", h.calls)
	}
}

func TestMissingResultDoesNotBlockFinalProgressOrRequireASecondSwitch(t *testing.T) {
	e, h, run := receiptFixture(t)
	i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	path := filepath.Join(e.root, "jobs", i.ID, "result.json")
	var restore func()
	h.after = func(op string) {
		if op == "stage" {
			restore = obstructReceipt(t, path)
		}
	}
	run()
	restore()
	var j job
	if readJSON(filepath.Join(e.public, "progress.json"), &j) != nil || j.Phase != "prepared" {
		t.Fatal("failed result suppressed the public receipt", j.Phase)
	}
	restartAndVerifyReceipt(t, e, h, i.ID, "prepared")
}

func TestPrivateStateFailureCannotPublishAReadyOrSuccessfulCommand(t *testing.T) {
	for _, trigger := range []string{"stage", "program-commit"} {
		t.Run(trigger, func(t *testing.T) {
			e, h, run := receiptFixture(t)
			i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
			want, recovered := "refused", "refused"
			if trigger == "program-commit" {
				run()
				i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
				want, recovered = "recovery_required", "succeeded"
			}
			var restore func()
			h.after = func(op string) {
				if op == trigger {
					restore = obstructReceipt(t, filepath.Join(e.root, "state.json"))
				}
			}
			run()
			restore()
			var projected job
			if e.view().Job.Phase != want || e.view().Prepared ||
				readJSON(filepath.Join(e.public, "progress.json"), &projected) != nil ||
				projected.ID != i.ID || projected.Phase != want {
				t.Fatal("undurable state published", e.view().Job, projected.Phase)
			}
			h.calls = nil
			restarted := &engine{root: e.root, public: e.public, h: h}
			if readJSON(filepath.Join(e.root, "state.json"), &restarted.st) != nil ||
				restarted.reconcile() != nil || restarted.st.Job.Phase != recovered {
				t.Fatal("last durable checkpoint did not recover")
			}
			if trigger == "program-commit" {
				if !reflect.DeepEqual(h.calls, []string{"program-committed"}) || identity(restarted.st.Current) != i.Target {
					t.Fatal("host commit was not verified exactly once", h.calls)
				}
			} else if len(h.calls) != 0 {
				t.Fatal("replayed interrupted preparation")
			}
			restartAndVerifyReceipt(t, restarted, h, i.ID, recovered)
		})
	}
}

func TestUnverifiableProgramRestorationBlocksNewWork(t *testing.T) {
	e, h, run := receiptFixture(t)
	i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	run()
	i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
	if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
		t.Fatal("apply")
	}
	var restore func()
	h.fail = "program-restore"
	h.calls = nil
	h.after = func(op string) {
		if op == "program-switch" {
			restore = obstructReceipt(t, filepath.Join(e.public, "progress.json"))
		}
	}
	run()
	restore()
	if !reflect.DeepEqual(h.calls, []string{"program-preflight", "program-switch", "program-restore"}) ||
		e.view().Job.Phase != "recovery_required" || e.view().Prepared {
		t.Fatal("unknown outcome must block another attempt", h.calls, e.view().Job)
	}
	if _, err := e.ticket(strings.Repeat("c", 32)); err == nil {
		t.Fatal("new command allowed while recovery is required")
	}
	restartAndVerifyReceipt(t, e, h, i.ID, "recovery_required")
}

func TestReceiptRepairNeverOverwritesAnotherJob(t *testing.T) {
	e, h, run := receiptFixture(t)
	i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	run()
	path := filepath.Join(e.root, "jobs", i.ID, "result.json")
	other := job{ID: strings.Repeat("b", 32), Phase: "succeeded"}
	if err := atomic(path, other, 0600); err != nil {
		t.Fatal(err)
	}
	h.calls = nil
	if err := e.reconcile(); err == nil {
		t.Fatal("unexpected receipt accepted")
	}
	var saved job
	if readJSON(path, &saved) != nil || !reflect.DeepEqual(other, saved) || len(h.calls) != 0 {
		t.Fatal("overwrote foreign receipt or re-executed a command")
	}
}

func TestTerminalReceiptRepairUsesTheWholeCommandIdentity(t *testing.T) {
	for _, kind := range []string{"stale", "incarnation", "action", "source", "target"} {
		t.Run(kind, func(t *testing.T) {
			e, h, run := receiptFixture(t)
			i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
			run()
			path := filepath.Join(e.root, "jobs", i.ID, "result.json")
			older := *e.st.Job
			older.Phase, older.Reason = "refused", "job_storage"
			switch kind {
			case "incarnation":
				older.StartedMS--
			case "action":
				older.Action = "rollback"
			case "source":
				older.Expected = "different"
			case "target":
				older.Target = "different"
			}
			if err := atomic(path, older, 0600); err != nil {
				t.Fatal(err)
			}
			h.calls = nil
			if kind == "stale" {
				restartAndVerifyReceipt(t, e, h, i.ID, "prepared")
				before, err := os.Stat(path)
				if err != nil {
					t.Fatal(err)
				}
				restartAndVerifyReceipt(t, e, h, i.ID, "prepared")
				if after, err := os.Stat(path); err != nil || !os.SameFile(before, after) {
					t.Fatal("replaced an already current result")
				}
				return
			}
			if err := os.Remove(filepath.Join(e.public, "progress.json")); err != nil {
				t.Fatal(err)
			}
			var saved, progress job
			if e.reconcile() == nil || readJSON(path, &saved) != nil || !reflect.DeepEqual(older, saved) ||
				readJSON(filepath.Join(e.public, "progress.json"), &progress) != nil ||
				!reflect.DeepEqual(&progress, e.st.Job) || len(h.calls) != 0 {
				t.Fatal("accepted a foreign result or blocked independent progress repair")
			}
		})
	}
}

func TestAdmissionNeverClaimsAnExistingJobDirectory(t *testing.T) {
	e, h, _ := receiptFixture(t)
	i := intent{ID: strings.Repeat("a", 32), Expected: identity(e.st.Current), Target: identity(e.st.Candidate.Release)}
	dir := filepath.Join(e.root, "jobs", i.ID)
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if _, err := e.ticket(i.ID); err != nil {
		t.Fatal(err)
	}
	launched := 0
	e.launch = func(func()) { launched++ }
	if e.start("prepare", i) == nil || launched != 0 || len(h.calls) != 0 || e.st.Job != nil {
		t.Fatal("accepted a previously used job directory")
	}
	if entries, err := os.ReadDir(dir); err != nil || len(entries) != 0 {
		t.Fatal("wrote an error receipt into an unowned directory")
	}
}

type preflightFailure struct {
	deployHost
	step string
	err  error
}

func (p preflightFailure) perform(op string, old, next Release, fp, dir string) (string, error) {
	if op == p.step {
		return "", p.err
	}
	return p.deployHost.perform(op, old, next, fp, dir)
}

func TestProgramPreflightPropagatesOnlyConfirmedRefusalReasons(t *testing.T) {
	for _, tc := range []struct {
		step string
		err  error
		want string
	}{
		{"classify-program", errPublicProbe, "public_probe_failed"},
		{"classify-program", errors.New("profile changed"), "program_profile_or_state"},
		{"space", errSpace, "insufficient_space"},
		{"space", errors.New("cannot inspect mount"), "configuration_or_runtime"},
		{"program-preflight", errSpace, "insufficient_space"},
		{"program-preflight", errPublicProbe, "public_probe_failed"},
		{"program-preflight", errors.New("profile changed"), "recovery_or_profile"},
	} {
		t.Run(tc.step+"/"+tc.want, func(t *testing.T) {
			e, h, run := receiptFixture(t)
			e.h = preflightFailure{h, tc.step, tc.err}
			original := e.st.Current
			i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
			run()
			if tc.step == "program-preflight" {
				h.calls = nil
				i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
				run()
			}
			if j := e.view().Job; j.Phase != "refused" || j.Reason != tc.want || !reflect.DeepEqual(e.st.Current, original) ||
				contains(h.calls, "stage") || contains(h.calls, "program-switch") || contains(h.calls, "program-restore") {
				t.Fatal("wrong diagnosis or host action", j.Phase, j.Reason, h.calls)
			}
			restartAndVerifyReceipt(t, e, h, i.ID, "refused")
		})
	}
}

func TestProgramSwitchSpaceRefusalRequiresAnUnstartedSwitch(t *testing.T) {
	for _, action := range []string{"apply", "rollback"} {
		for _, tc := range []struct {
			stage, marker, phase, reason string
		}{
			{"program-switch", "absent", "refused", "insufficient_space"},
			{"program-switch", "started", "restored", "old_version_verified"},
			{"program-switch", "uncertain", "recovery_required", "preserve_and_recover"},
			{"program-health", "absent", "restored", "old_version_verified"},
		} {
			t.Run(action+"/"+tc.stage+"/"+tc.marker, func(t *testing.T) {
				e, h, run := receiptFixture(t)
				old := e.st.Current
				i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
				run()
				i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
				if action == "rollback" {
					run()
					i = accepted(t, e, "rollback", old, "c")
				}
				h.calls = nil
				e.h = preflightFailure{h, tc.stage, errSpace}
				marker := filepath.Join(e.root, "jobs", i.ID, "program-mutating")
				if tc.marker == "started" {
					if err := os.WriteFile(marker, []byte("1"), 0600); err != nil {
						t.Fatal(err)
					}
				} else if tc.marker == "uncertain" {
					if err := os.Mkdir(marker, 0700); err != nil {
						t.Fatal(err)
					}
					h.fail = "program-restore"
				}
				run()
				// preflightFailure intercepts the failing call before it reaches h.
				want := []string{"program-preflight"}
				if tc.stage == "program-health" {
					want = append(want, "program-switch")
				}
				if tc.phase != "refused" {
					want = append(want, "program-restore")
				}
				if j := e.view().Job; j.Phase != tc.phase || j.Reason != tc.reason || identity(e.st.Current) != i.Expected ||
					!reflect.DeepEqual(h.calls, want) || e.view().Prepared {
					t.Fatal("incorrect cutover outcome", j.Phase, j.Reason, h.calls)
				}
				restartAndVerifyReceipt(t, e, h, i.ID, tc.phase)
			})
		}
	}
}

func TestProgramCommitReplyLossChecksTheRecordedOperationOnly(t *testing.T) {
	for _, action := range []string{"apply", "rollback"} {
		for _, outcome := range []string{"verified", "unknown", "missing", "directory"} {
			t.Run(action+"/"+outcome, func(t *testing.T) {
				e, h, run := receiptFixture(t)
				old := e.st.Current
				i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
				run()
				i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
				if action == "rollback" {
					run()
					i = accepted(t, e, "rollback", old, "c")
				}
				h.calls = nil
				h.fail = "program-commit"
				h.after = func(op string) {
					if op != "program-commit" || outcome == "missing" {
						return
					}
					path := filepath.Join(e.root, "jobs", i.ID, "program-pointers")
					if outcome == "directory" {
						if err := os.Mkdir(path, 0700); err != nil {
							t.Fatal(err)
						}
						return
					}
					if err := atomic(path, map[string]string{"job": i.ID}, 0600); err != nil {
						t.Fatal(err)
					}
					if outcome == "unknown" {
						h.fail = "program-committed"
					}
				}
				run()
				want := []string{"program-preflight", "program-switch", "program-health", "program-commit"}
				phase, current := "recovery_required", i.Expected
				if outcome == "verified" || outcome == "unknown" {
					want = append(want, "program-committed")
				}
				if outcome == "verified" {
					phase, current = "succeeded", i.Target
				}
				if e.start(action, i) != nil || e.view().Job.Phase != phase ||
					identity(e.st.Current) != current || !reflect.DeepEqual(want, h.calls) {
					t.Fatal("commit reply loss", e.view().Job.Phase, h.calls)
				}
				if (e.view().RollbackPlan != nil) != (outcome == "verified") {
					t.Fatal("unverified recovery advertised")
				}
				restartAndVerifyReceipt(t, e, h, i.ID, phase)
			})
		}
	}
}

type restoreReplyHost struct {
	*receiptHost
	reply       string
	switchError func() error
}

func (h restoreReplyHost) perform(op string, old, next Release, fp, dir string) (string, error) {
	if op == "program-switch" && h.switchError != nil {
		return "", h.switchError()
	}
	reply, err := h.receiptHost.perform(op, old, next, fp, dir)
	if op == "program-restore" {
		return h.reply, err
	}
	return reply, err
}

func TestUnrecordedSpaceRefusalCannotBeInferredAfterRestart(t *testing.T) {
	e, h, run := receiptFixture(t)
	i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	run()
	i.ID, i.Preparation = strings.Repeat("b", 32), e.view().Preparation
	if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
		t.Fatal("apply")
	}
	path := filepath.Join(e.root, "state.json")
	var unblock func()
	e.h = restoreReplyHost{receiptHost: h, switchError: func() error {
		unblock = obstructReceipt(t, path)
		return errSpace
	}}
	run()
	if job := e.view().Job; unblock == nil || job.Phase != "refused" || job.Reason != "insufficient_space" {
		t.Fatal("expected a live refusal before the first stop", job)
	}
	unblock()
	h.calls = nil
	restarted := &engine{root: e.root, public: e.public, h: restoreReplyHost{receiptHost: h, reply: "unchanged"}}
	if readJSON(path, &restarted.st) != nil || restarted.st.Job.Phase != "program-switch" || restarted.reconcile() != nil {
		t.Fatal("lost switch checkpoint")
	}
	if job := restarted.view().Job; job.Phase != "refused" || job.Reason != "interrupted_before_maintenance" ||
		restarted.st.Prepared != nil || !reflect.DeepEqual(h.calls, []string{"program-restore"}) {
		t.Fatal("inferred an unrecorded failure or a rollback", job, h.calls)
	}
	restartAndVerifyReceipt(t, restarted, h, i.ID, "refused")
}

func TestProgramInterruptedSwitchRequiresVerifiedOutcome(t *testing.T) {
	for _, action := range []string{"apply", "rollback"} {
		for _, tc := range []struct {
			name, phase, marker, reply, want, reason string
		}{
			{"before-stop", "program-switch", "", "unchanged", "refused", "interrupted_before_maintenance"},
			{"marker-before-stop", "program-switch", "1", "unchanged", "refused", "interrupted_before_maintenance"},
			{"partial", "program-switch", "1", "restored", "restored", "old_version_verified"},
			{"legacy-restore", "program-switch", "1", "", "restored", "old_version_verified"},
			{"missing-proof", "program-switch", "", "", "recovery_required", "preserve_and_recover"},
			{"missing-marker", "program-switch", "", "restored", "recovery_required", "preserve_and_recover"},
			{"invalid-marker", "program-switch", "0", "unchanged", "recovery_required", "preserve_and_recover"},
			{"unknown-reply", "program-switch", "1", "unknown", "recovery_required", "preserve_and_recover"},
			{"health-contradiction", "program-health", "", "unchanged", "recovery_required", "preserve_and_recover"},
			{"lost-commit", "program-commit", "1", "restored", "restored", "old_version_verified"},
		} {
			t.Run(action+"/"+tc.name, func(t *testing.T) {
				e, h, run := receiptFixture(t)
				original := e.st.Current
				i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
				run()
				stage, plan := e.st.Prepared.JobID, e.st.Prepared.Plan
				i.ID, i.Preparation = strings.Repeat("b", 32), stage
				if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
					t.Fatal("apply")
				}
				next := programLayout(original, e.st.Candidate.Release, plan.Roles)
				if action == "rollback" {
					run()
					i = accepted(t, e, "rollback", original, "c")
					next = original
				}
				dir := filepath.Join(e.root, "jobs", i.ID)
				j := programJournal{e.st.Current, next, plan, stage, action == "rollback"}
				if atomic(filepath.Join(dir, "program.json"), j, 0600) != nil || !e.beginProgramSwitch(i.ID, e.st.Fingerprint, j) {
					t.Fatal("missing switch checkpoint")
				}
				if tc.marker != "" {
					if err := os.WriteFile(filepath.Join(dir, "program-mutating"), []byte(tc.marker), 0600); err != nil {
						t.Fatal(err)
					}
				}
				if e.st.Prepared != nil {
					e.st.Prepared.Expires = 1 // Recovery cannot require a fresh preparation.
				}
				if err := e.phase(tc.phase, ""); err != nil {
					t.Fatal(err)
				}
				h.calls = nil
				wantCalls := []string{"program-restore"}
				if tc.phase == "program-commit" {
					h.fail = "program-committed"
					wantCalls = []string{"program-committed", "program-restore"}
				}
				restarted := &engine{root: e.root, public: e.public, h: restoreReplyHost{receiptHost: h, reply: tc.reply}}
				if readJSON(filepath.Join(e.root, "state.json"), &restarted.st) != nil || restarted.reconcile() != nil {
					t.Fatal("restart")
				}
				job := restarted.view().Job
				if job.Phase != tc.want || job.Reason != tc.reason || restarted.view().Prepared ||
					identity(restarted.st.Current) != i.Expected || !reflect.DeepEqual(h.calls, wantCalls) {
					t.Fatal("incorrect recovery", job.Phase, job.Reason, h.calls)
				}
				if _, err := restarted.ticket(strings.Repeat("d", 32)); (err != nil) != (tc.want == "recovery_required") {
					t.Fatal("unexpected retry eligibility")
				}
				restartAndVerifyReceipt(t, restarted, h, i.ID, tc.want)
			})
		}
	}
}
