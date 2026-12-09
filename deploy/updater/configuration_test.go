package main

import (
	"encoding/json"
	"errors"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func configFixture(t *testing.T) (*engine, *fakeHost, func(), *aliasPlan) {
	t.Helper()
	e, h, run := fixture(t)
	hex := func(ch string) string { return strings.Repeat(ch, 64) }
	p := &aliasPlan{aliasApproval: aliasApproval{Version: 1, Alias: "https://alias.example.test", CurrentManifest: hex("7"), TargetManifest: hex("8"),
		PrepareID: strings.Repeat("a", 32), ApplyID: strings.Repeat("b", 32), Expires: time.Now().Add(time.Hour).Unix()},
		From: identity(e.st.Current), Target: identity(e.st.Candidate.Release), BeforeFP: hex("f"), Source: hex("9"),
		Layout: &aliasLayout{hex("3"), hex("4"), hex("5"), hex("6")}}
	e.st.Fingerprint = p.BeforeFP
	e.s = boundSource{e.s, p.TargetManifest}
	e.configuration = p
	e.h = &configTestHost{h, hex("e")}
	return e, h, run, p
}

type boundSource struct {
	originSource
	manifest string
}

func (s boundSource) checkManifest(h string) (candidate, error) {
	if s.manifest != h {
		return candidate{}, errConfiguration
	}
	return s.check()
}

type configTestHost struct {
	*fakeHost
	reply string
}

func (h *configTestHost) perform(op string, old, next Release, fp, dir string) (string, error) {
	_, err := h.fakeHost.perform(op, old, next, fp, dir)
	if err != nil {
		return "", err
	}
	if op == "alias-commit" {
		return h.reply, nil
	}
	if op == "configuration-committed" && fp != h.reply {
		return "", errors.New("old fingerprint at reopen")
	}
	return "", nil
}
func prepareConfig(t *testing.T, e *engine, run func(), p *aliasPlan) intent {
	t.Helper()
	i := accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	run()
	if !e.st.ready() || e.st.Prepared.Plan.Mode != "full" || !reflect.DeepEqual(e.st.Prepared.Configuration, p) {
		t.Fatal("not bound and prepared")
	}
	i.Preparation = i.ID
	i.ID = p.ApplyID
	if _, err := e.ticket(i.ID); err != nil {
		t.Fatal(err)
	}
	return i
}

func TestConfigurationGates(t *testing.T) {
	for _, op := range []string{"", "restart-preflight", "alias-preflight", "fencing", "draining", "backup", "alias-configure", "alias-switching", "alias-health", "alias-commit", "configuration-committed"} {
		t.Run("after_"+op, func(t *testing.T) {
			e, h, run, p := configFixture(t)
			i := prepareConfig(t, e, run, p)
			h.fail = op
			h.called = nil
			if err := e.start("apply", i); err != nil {
				t.Fatal(err)
			}
			run()
			if contains(h.called, "restore-old") || contains(h.called, "migration") || contains(h.called, "program-switch") {
				t.Fatal(h.called)
			}
			success := op == ""
			committed := success || op == "configuration-committed"
			if committed != (identity(e.st.Current) == p.Target) || committed != (e.st.Fingerprint != p.BeforeFP) {
				t.Fatal("non-atomic state")
			}
			var onDisk state
			if readJSON(filepath.Join(e.root, "state.json"), &onDisk) != nil || !reflect.DeepEqual(e.st, onDisk) {
				t.Fatal("journal")
			}
			if success {
				want := []string{"restart-preflight", "alias-preflight", "fencing", "draining", "backup", "alias-configure", "alias-switching", "alias-health", "alias-commit", "configuration-committed"}
				if !reflect.DeepEqual(h.called, want) || e.st.Job.Phase != "succeeded" || e.view().Previous != "" ||
					e.st.ConfigPrevious != p.From || e.st.Prepared != nil {
					t.Fatal(h.called, e.st.Job.Phase)
				}
				e.configuration = nil
				rollback := intent{Expected: p.Target, Target: p.From, ID: strings.Repeat("c", 32)}
				if _, err := e.ticket(rollback.ID); err != nil {
					t.Fatal(err)
				}
				if e.start("rollback", rollback) == nil {
					t.Fatal("crossed configuration rollback")
				}
			} else if op == "alias-preflight" || op == "restart-preflight" {
				if e.st.Job.Phase != "refused" || contains(h.called, "fencing") {
					t.Fatal(e.st.Job, h.called)
				}
			} else if e.st.Job.Phase != "recovery_required" {
				t.Fatal(e.st.Job)
			}
		})
	}
}
func TestConfigurationCannotUseWebIntentOrAnotherPlan(t *testing.T) {
	e, _, run, p := configFixture(t)
	i := prepareConfig(t, e, run, p)
	e.configuration = nil
	if e.start("apply", i) == nil || e.check() == nil {
		t.Fatal("ordinary caller consumed or changed plan")
	}
	for _, path := range []string{"/accept-configuration", "/prepare-configuration", "/apply-configuration", "/recover-configuration"} {
		w := httptest.NewRecorder()
		e.commands(w, httptest.NewRequest("POST", path, strings.NewReader("{}")))
		if w.Code != 404 {
			t.Fatal(path, w.Code)
		}
	}
	for _, change := range []func(*aliasPlan){func(x *aliasPlan) { x.Alias = "https://other.example.test" }, func(x *aliasPlan) { x.Source = strings.Repeat("1", 64) },
		func(x *aliasPlan) { x.Target = x.From }, func(x *aliasPlan) { x.Expires = time.Now().Unix() }, func(x *aliasPlan) { x.CurrentManifest = x.TargetManifest },
		func(x *aliasPlan) { x.ApplyID = x.PrepareID }, func(x *aliasPlan) { x.BeforeFP = x.Source }, func(x *aliasPlan) { x.Layout = nil }} {
		other := *p
		change(&other)
		e.configuration = &other
		if e.start("apply", i) == nil {
			t.Fatal("substituted plan")
		}
	}
	e.configuration = p
	for _, bad := range []intent{{Expected: i.Expected, Target: i.Target, ID: i.ID}, {Expected: i.Expected, Target: i.Target, ID: p.PrepareID, Preparation: p.PrepareID}} {
		if e.start("apply", bad) == nil {
			t.Fatal("wrong IDs")
		}
	}
}
func TestConfigurationCrashBeforeStateNeverUnfences(t *testing.T) {
	for _, phase := range []string{"fencing", "draining", "backup", "migration", "switching", "health", "commit"} {
		t.Run(phase, func(t *testing.T) {
			e, h, run, p := configFixture(t)
			i := prepareConfig(t, e, run, p)
			if e.start("apply", i) != nil {
				t.Fatal("admission")
			}
			// Simulate process loss without running any future operation.
			e.st.Job.Phase = phase
			h.called = nil
			e.configuration = nil
			h.restore = true
			if err := e.reconcile(); err != nil || e.st.Job.Phase != "recovery_required" || len(h.called) != 0 ||
				e.st.Fingerprint != p.BeforeFP {
				t.Fatal(h.called, e.st.Job)
			}
		})
	}
}
func TestGatewayJournalOnlyChangesOwnedFields(t *testing.T) {
	e, _, _, _ := configFixture(t)
	e.st.Candidate = nil
	e.st.Used = []string{"already-used"}
	previous := testRelease("v0.9.0", "c")
	e.st.Previous = &previous
	e.st.LastFullMS = 128
	e.st.Job = &job{Action: "rollback", Phase: "succeeded", ID: strings.Repeat("7", 32)}
	before, _ := json.MarshalIndent(e.st, "", "  ")
	key := strings.Repeat("0", 64)
	proof := gatewayProof{strings.Repeat("1", 64), strings.Repeat("2", 64), e.st.Fingerprint, strings.Repeat("3", 64), "https://alias.example.test", strings.Repeat("4", 64)}
	mid, end, err := gatewayStates(gatewayRecord{before, proof}, key)
	if err != nil {
		t.Fatal(err)
	}
	for i, b := range [][]byte{mid, end} {
		var st state
		if strict(b, &st) != nil {
			t.Fatal()
		}
		if i == 0 && (st.GatewayPending != key || st.Fingerprint != proof.BeforeFP) {
			t.Fatal()
		}
		if i == 1 && (st.GatewayAccepted != key || st.Fingerprint != proof.AfterFP || st.GatewayPending != "") {
			t.Fatal()
		}
		st.Fingerprint = proof.BeforeFP
		st.GatewayPending = ""
		st.GatewayAccepted = ""
		if !reflect.DeepEqual(st, e.st) {
			t.Fatal("lost history")
		}
	}
	for _, mut := range []func(*state){func(s *state) { s.Job = &job{Phase: "backup"} }, func(s *state) { s.Job = &job{Phase: "recovery_required"} },
		func(s *state) { s.Candidate = &candidate{} }, func(s *state) { s.Prepared = &staged{} }, func(s *state) { s.Fingerprint = key }} {
		s := e.st
		mut(&s)
		b, _ := json.Marshal(s)
		if _, _, err := gatewayStates(gatewayRecord{b, proof}, key); err == nil {
			t.Fatal("unsafe baseline")
		}
	}
}
func TestDistinctConfigurationJSON(t *testing.T) {
	for _, b := range []string{`{"a":1,"a":2}`, `[{"b":{"a":"x","a":"x"}}]`, `{"a":1} true`, `{"a":[`} {
		if distinctJSON([]byte(b)) == nil {
			t.Fatal("accepted malformed input")
		}
	}
	if distinctJSON([]byte(`{"a":[{"b":1},{"b":2}]}`)) != nil {
		t.Fatal("rejected valid input")
	}
}
func TestChangedCandidateOrBadReturnedFingerprint(t *testing.T) {
	e, h, run, p := configFixture(t)
	s := e.s.(boundSource)
	s.manifest = p.CurrentManifest
	e.s = s
	accepted(t, e, "prepare", e.st.Candidate.Release, "a")
	run()
	if e.st.Job.Phase != "refused" || contains(h.called, "stage") {
		t.Fatal("staged changed bytes")
	}
	e, h, run, p = configFixture(t)
	i := prepareConfig(t, e, run, p)
	e.h.(*configTestHost).reply = p.BeforeFP
	if e.start("apply", i) != nil {
		t.Fatal()
	}
	run()
	if e.st.Job.Phase != "recovery_required" || e.st.Fingerprint != p.BeforeFP || contains(h.called, "configuration-committed") {
		t.Fatal("accepted unverifiable FP")
	}
	if _, err := os.Stat(filepath.Join(e.root, "jobs", i.ID, "result.json")); err != nil {
		t.Fatal("lost failed result")
	}
}
