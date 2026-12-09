package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
)

func archivedFixture() state {
	old := testRelease("v2.7.0", "a")
	previous := testRelease("v2.6.9", "b")
	return state{Current: old, Previous: &previous, Fingerprint: strings.Repeat("f", 64),
		Candidate: &candidate{testRelease("v2.7.0", "a"), 7}, Used: []string{strings.Repeat("2", 32)},
		Job: &job{ID: strings.Repeat("1", 32), Action: "apply", Phase: "succeeded"}, LastFullMS: 230}
}

func TestArchiveCurrentCandidateOnlyChangesValue(t *testing.T) {
	s := archivedFixture()
	before, _ := json.MarshalIndent(s, "", "   ")
	before = append(before, '\r', '\n')
	after, err := archiveProjection(before)
	if err != nil {
		t.Fatal(err)
	}
	s.Candidate = nil
	want, _ := json.MarshalIndent(s, "", "   ")
	if !bytes.Equal(after, append(want, '\r', '\n')) {
		t.Fatal("changed bytes outside the cache")
	}
	for name, f := range map[string]func(*state){
		"empty cache":                    func(s *state) { s.Candidate = nil },
		"no asset":                       func(s *state) { s.Candidate.Asset = 0 },
		"new release":                    func(s *state) { s.Candidate.Release.Version = "v2.7.1" },
		"same tag different archive":     func(s *state) { s.Candidate.Release.ArchiveSHA = strings.Repeat("8", 64) },
		"same archive different sidecar": func(s *state) { s.Candidate.Release.Transition = &transition{} },
		"same revision different build":  func(s *state) { s.Candidate.Release.Run++ },
		"prepared object":                func(s *state) { s.Prepared = &staged{} },
		"prepared phase":                 func(s *state) { s.Job.Phase = "prepared" },
		"running":                        func(s *state) { s.Job.Phase = "backup" },
		"recovery":                       func(s *state) { s.Job.Phase = "recovery_required" },
		"registration pending":           func(s *state) { s.GatewayPending = s.Fingerprint },
		"previous registration":          func(s *state) { s.GatewayAccepted = s.Fingerprint },
		"mixed role journal": func(s *state) {
			s.Current.Layout = map[string]installedRole{}
			s.Candidate.Release.Layout = s.Current.Layout
			s.Current.Layout["web"] = installedRole{}
		},
	} {
		t.Run(name, func(t *testing.T) {
			s := archivedFixture()
			f(&s)
			raw, _ := json.Marshal(s)
			if _, err := archiveProjection(raw); err == nil {
				t.Fatal("admitted ineligible journal")
			}
		})
	}
	bad := [][]byte{
		bytes.Replace(before, []byte(`"Candidate":`), []byte(`"candidate":`), 1),
		bytes.Replace(before, []byte(`"Candidate":`), []byte(`"Candidate":null,"Candidate":`), 1),
		bytes.Replace(before, []byte(`"Release": {`), []byte(`"Release": {"transition":null,`), 1),
		bytes.Replace(before, []byte(`"Asset":`), []byte(`"sibling":0,"Asset":`), 1),
	}
	for i, b := range bad {
		if bytes.Equal(b, before) {
			t.Fatalf("invalid fixture %d", i)
		}
		if _, err := archiveProjection(b); err == nil {
			t.Fatalf("accepted ambiguous or non-identical JSON %d", i)
		}
	}
}

func TestArchiveDoesNotChangeCheckRegistrationOrHTTP(t *testing.T) {
	e, _, _ := fixture(t)
	e.st = archivedFixture()
	found := *e.st.Candidate
	e.st.Candidate = nil
	e.s = fakeSource{found, false}
	if e.check() != nil || !reflect.DeepEqual(e.st.Candidate, &found) || e.view().Target != "" {
		t.Fatal("could not reproduce no-update discovery cache")
	}
	raw, _ := json.Marshal(e.st)
	hex := func(ch string) string { return strings.Repeat(ch, 64) }
	p := gatewayProof{hex("a"), hex("b"), e.st.Fingerprint, hex("c"), "https://other.example", hex("d")}
	if _, _, err := gatewayStates(gatewayRecord{raw, p}, hex("0")); err == nil {
		t.Fatal("ordinary registration accepted a cached candidate")
	}
	if !configCommand("archive-current-candidate") {
		t.Fatal("offline command unavailable")
	}
	w := httptest.NewRecorder()
	e.commands(w, httptest.NewRequest(http.MethodPost, "/archive-current-candidate", strings.NewReader("{}")))
	if w.Code != http.StatusNotFound || !reflect.DeepEqual(e.st.Candidate, &found) {
		t.Fatal("web authority changed")
	}
}

func TestArchiveApprovalIsScopedAndExpires(t *testing.T) {
	const now = int64(120000)
	signed := strings.Repeat("a", 64)
	a := archiveApproval{1, strings.Repeat("b", 64), signed, now + 3600}
	if !a.valid(signed, now) {
		t.Fatal("valid approval refused")
	}
	for _, mut := range []func(*archiveApproval){
		func(a *archiveApproval) { a.Current = a.State }, func(a *archiveApproval) { a.State = "" },
		func(a *archiveApproval) { a.Version++ }, func(a *archiveApproval) { a.Expires = now },
		func(a *archiveApproval) { a.Expires = now + 86401 },
	} {
		b := a
		mut(&b)
		if b.valid(signed, now) {
			t.Fatal("invalid approval accepted")
		}
	}
}
