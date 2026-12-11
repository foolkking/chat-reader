package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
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

func TestArchiveApprovedCandidateOnlyChangesNewerCompatibleCandidate(t *testing.T) {
	s := archivedFixture()
	target := testRelease("v2.7.1", "b")
	s.Candidate = &candidate{target, 81}
	before, _ := json.MarshalIndent(s, "", "   ")
	before = append(before, '\r', '\n')
	after, err := archiveMigrationProjection(before)
	if err != nil {
		t.Fatal(err)
	}
	s.Candidate = nil
	want, _ := json.MarshalIndent(s, "", "   ")
	if !bytes.Equal(after, append(want, '\r', '\n')) {
		t.Fatal("migration archive changed bytes outside Candidate")
	}

	for name, mutate := range map[string]func(*state){
		"same release": func(s *state) { s.Candidate.Release = s.Current },
		"same version different build": func(s *state) {
			s.Candidate.Release = s.Current
			s.Candidate.Release.ArchiveSHA = strings.Repeat("8", 64)
		},
		"older release":       func(s *state) { s.Candidate.Release.Version = "v2.6.9" },
		"missing asset":       func(s *state) { s.Candidate.Asset = 0 },
		"incompatible schema": func(s *state) { s.Candidate.Release.Schema = "20261118_0063" },
		"incompatible ABI":    func(s *state) { s.Candidate.Release.ABI = "other" },
		"prepared":            func(s *state) { s.Prepared = &staged{} },
		"active job":          func(s *state) { s.Job.Phase = "backup" },
		"recovery job":        func(s *state) { s.Job.Phase = "recovery_required" },
		"gateway pending":     func(s *state) { s.GatewayPending = s.Fingerprint },
		"gateway accepted":    func(s *state) { s.GatewayAccepted = s.Fingerprint },
		"mixed current layout": func(s *state) {
			s.Current.Layout = map[string]installedRole{"web": {}}
		},
		"candidate host layout": func(s *state) {
			s.Candidate.Release.Layout = map[string]installedRole{"web": {}}
		},
	} {
		t.Run(name, func(t *testing.T) {
			invalid := archivedFixture()
			invalid.Candidate = &candidate{testRelease("v2.7.1", "b"), 81}
			mutate(&invalid)
			raw, _ := json.Marshal(invalid)
			if _, err := archiveMigrationProjection(raw); err == nil {
				t.Fatal("accepted ineligible migration archive")
			}
		})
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
	if _, _, err := gatewayStates(gatewayRecord{Before: raw, Proof: p}, hex("0")); err == nil {
		t.Fatal("ordinary registration accepted a cached candidate")
	}
	if !configCommand("archive-current-candidate") || !configCommand("archive-approved-candidate") {
		t.Fatal("offline command unavailable")
	}
	w := httptest.NewRecorder()
	e.commands(w, httptest.NewRequest(http.MethodPost, "/archive-current-candidate", strings.NewReader("{}")))
	if w.Code != http.StatusNotFound || !reflect.DeepEqual(e.st.Candidate, &found) {
		t.Fatal("web authority changed")
	}
	w = httptest.NewRecorder()
	e.commands(w, httptest.NewRequest(http.MethodPost, "/archive-approved-candidate", strings.NewReader("{}")))
	if w.Code != http.StatusNotFound || !reflect.DeepEqual(e.st.Candidate, &found) {
		t.Fatal("candidate migration became a web operation")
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

func TestCandidateMigrationApprovalIsBoundToStateManifestsTransitionAndAsset(t *testing.T) {
	const now = int64(120000)
	stateHash, currentHash := strings.Repeat("a", 64), strings.Repeat("c", 64)
	candidateHash, transitionHash := strings.Repeat("d", 64), strings.Repeat("e", 64)
	a := candidateMigrationApproval{Version: 1, State: stateHash, Current: currentHash,
		Candidate: candidateHash, Transition: transitionHash, Asset: 81, Expires: now + 3600}
	if !a.valid(stateHash, currentHash, candidateHash, transitionHash, 81, now) {
		t.Fatal("valid migration approval refused")
	}
	for name, mutate := range map[string]func(*candidateMigrationApproval){
		"version":            func(a *candidateMigrationApproval) { a.Version++ },
		"state":              func(a *candidateMigrationApproval) { a.State = candidateHash },
		"current manifest":   func(a *candidateMigrationApproval) { a.Current = stateHash },
		"candidate manifest": func(a *candidateMigrationApproval) { a.Candidate = stateHash },
		"transition":         func(a *candidateMigrationApproval) { a.Transition = stateHash },
		"asset":              func(a *candidateMigrationApproval) { a.Asset++ },
		"expired":            func(a *candidateMigrationApproval) { a.Expires = now },
		"overlong":           func(a *candidateMigrationApproval) { a.Expires = now + 86401 },
	} {
		t.Run(name, func(t *testing.T) {
			bad := a
			mutate(&bad)
			if bad.valid(stateHash, currentHash, candidateHash, transitionHash, 81, now) {
				t.Fatal("accepted mismatched migration approval")
			}
		})
	}
}

func TestParseCandidateMigrationApprovalRequiresExactUniqueFields(t *testing.T) {
	a := candidateMigrationApproval{Version: 1, State: strings.Repeat("a", 64),
		Current: strings.Repeat("b", 64), Candidate: strings.Repeat("c", 64),
		Transition: hash(nil), Asset: 81, Expires: 120000}
	raw, _ := json.Marshal(a)
	if _, err := parseCandidateMigrationApproval(raw); err != nil {
		t.Fatal("valid approval rejected", err)
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil {
		t.Fatal(err)
	}
	delete(fields, "candidate_asset_id")
	missing, _ := json.Marshal(fields)

	for name, input := range map[string][]byte{
		"duplicate key":   bytes.Replace(raw, []byte(`"version":1`), []byte(`"version":1,"version":1`), 1),
		"unknown field":   append(append([]byte(nil), raw[:len(raw)-1]...), []byte(`,"extra":true}`)...),
		"missing field":   missing,
		"case alias":      bytes.Replace(raw, []byte(`"state_sha256"`), []byte(`"State_sha256"`), 1),
		"trailing object": append(append([]byte(nil), raw...), []byte(` {}`)...),
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := parseCandidateMigrationApproval(input); err == nil {
				t.Fatal("accepted non-canonical approval")
			}
		})
	}
}

func TestCandidateMigrationEvidenceResumesOnlyExactCrashBoundaries(t *testing.T) {
	before, after := []byte(`{"Candidate":{"Release":{"Version":"old"},"Asset":81}}`), []byte(`{"Candidate":null}`)
	intent := []byte(`{"before":"old","after":"new"}`)
	done := []byte(hash(intent))
	for name, tc := range map[string]struct {
		beforeExists, intentExists, doneExists bool
		storedIntent, storedDone, live         []byte
		want                                   bool
	}{
		"first invocation":                 {false, false, false, nil, nil, before, true},
		"crash after before snapshot":      {true, false, false, nil, nil, before, true},
		"crash after intent before state":  {true, true, false, intent, nil, before, true},
		"crash after state before receipt": {true, true, false, intent, nil, after, true},
		"complete exact replay":            {true, true, true, intent, done, after, true},
		"receipt without snapshot":         {false, true, true, intent, done, after, false},
		"done without intent":              {true, false, true, nil, done, after, false},
		"intent altered":                   {true, true, false, []byte("other"), nil, before, false},
		"done altered":                     {true, true, true, intent, []byte("other"), after, false},
		"done but state changed":           {true, true, true, intent, done, before, false},
		"intent missing after state write": {true, false, false, nil, nil, after, false},
		"third state":                      {true, true, false, intent, nil, []byte(`{"Candidate":"changed"}`), false},
	} {
		t.Run(name, func(t *testing.T) {
			got := candidateMigrationEvidenceMatches(tc.beforeExists, tc.intentExists, tc.doneExists,
				tc.storedIntent, tc.storedDone, intent, tc.live, before, after)
			if got != tc.want {
				t.Fatalf("evidence check got %t want %t", got, tc.want)
			}
		})
	}
}

func TestVerifyCandidateMigrationManifestAndOptionalSignedTransition(t *testing.T) {
	pub, priv, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	c := Config{Repository: "fixture/archive", RepoID: 12, PublicKey: base64.StdEncoding.EncodeToString(pub), Channel: "stable"}
	old := testRelease("v2.7.0", "a")
	target := testRelease("v2.7.1", "b")
	raw, _ := json.Marshal(target)
	sig := []byte(base64.StdEncoding.EncodeToString(ed25519.Sign(priv, raw)))
	asset := candidate{Release: target, Asset: 81}
	manifestHash, transitionHash, err := verifyCandidateMigrationManifest(c, asset, raw, sig, nil, nil)
	if err != nil || manifestHash != hash(raw) || transitionHash != hash(nil) {
		t.Fatal("valid signed target refused", err)
	}

	tr := pair(old, target)
	tr.TargetManifest = hash(raw)
	sidecar, _ := json.Marshal(tr)
	sidecarSig := []byte(base64.StdEncoding.EncodeToString(ed25519.Sign(priv, sidecar)))
	duplicateManifest := bytes.Replace(raw, []byte(`"format":1`), []byte(`"format":1,"format":1`), 1)
	duplicateSignature := []byte(base64.StdEncoding.EncodeToString(ed25519.Sign(priv, duplicateManifest)))
	wrongCandidate := asset
	wrongCandidate.Release.ArchiveSHA = strings.Repeat("8", 64)
	withTransition := asset
	withTransition.Release.Transition = tr
	manifestHash, transitionHash, err = verifyCandidateMigrationManifest(c, withTransition, raw, sig, sidecar, sidecarSig)
	if err != nil || manifestHash != hash(raw) || transitionHash != hash(sidecar) {
		t.Fatal("valid signed transition refused", err)
	}

	for name, test := range map[string]struct {
		want       candidate
		raw        []byte
		sig        []byte
		sidecar    []byte
		sidecarSig []byte
	}{
		"bad release signature":              {asset, raw, []byte("bad"), nil, nil},
		"duplicate signed field":             {asset, duplicateManifest, duplicateSignature, nil, nil},
		"state differs from signed manifest": {wrongCandidate, raw, sig, nil, nil},
		"missing state sidecar":              {withTransition, raw, sig, nil, nil},
		"unsigned sidecar":                   {withTransition, raw, sig, sidecar, nil},
		"altered sidecar":                    {withTransition, raw, sig, append(append([]byte(nil), sidecar...), ' '), sidecarSig},
		"unexpected sidecar":                 {asset, raw, sig, sidecar, sidecarSig},
		"zero asset":                         {candidate{Release: target}, raw, sig, nil, nil},
	} {
		t.Run(name, func(t *testing.T) {
			if _, _, err := verifyCandidateMigrationManifest(c, test.want, test.raw, test.sig, test.sidecar, test.sidecarSig); err == nil {
				t.Fatal("accepted invalid signed target material")
			}
		})
	}
}
