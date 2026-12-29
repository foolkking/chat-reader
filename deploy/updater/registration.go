package main

// Offline adoption after an operator has already completed a manual deployment.
// Never called by the control socket. It cannot grant a program transition.
import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"time"
)

type registrationReview struct {
	Version     int    `json:"version"`
	State       string `json:"before_sha256"`
	After       string `json:"after_sha256"`
	Active      string `json:"active_version"`
	Rollback    string `json:"rollback_version"`
	Current     string `json:"active_manifest_sha256"`
	Previous    string `json:"rollback_manifest_sha256"`
	Candidate   string `json:"candidate_manifest_sha256"`
	Fingerprint string `json:"fingerprint"`
	Instance    string `json:"instance"`
	Expires     int64  `json:"expires"`
}

func (r registrationReview) approves(want registrationReview, now int64) bool {
	if r.Expires <= now || r.Expires > now+86400 {
		return false
	}
	r.Expires = 0
	return r == want
}

func registrationInput(c Config, role string) (Release, string, error) {
	path := filepath.Join(etc, "registration-"+role+".json")
	raw, err := privateRead(path, 128<<10)
	sig, se := privateRead(path+".sig", 512)
	var release Release
	if err != nil || se != nil || distinctJSON(raw) != nil || strict(raw, &release) != nil {
		return Release{}, "", errConfiguration
	}
	r, err := verified(c, release.Version, raw, sig)
	if err != nil || (c.Channel == "stable" && tagRE.FindStringSubmatch(r.Version)[4] != "") {
		return Release{}, "", errConfiguration
	}
	return r, hash(raw), nil
}

func registrationState(raw []byte, c Config) (state, error) {
	var s state
	var keys map[string]json.RawMessage
	if distinctJSON(raw) != nil || strict(raw, &s) != nil || json.Unmarshal(raw, &keys) != nil ||
		keys["Current"] == nil || keys["Candidate"] == nil || !bytes.Equal(keys["Prepared"], []byte("null")) ||
		!hashRE.MatchString(s.Fingerprint) || !tagRE.MatchString(s.Current.Version) ||
		s.Current.Repository != c.Repository || s.Current.RepoID != c.RepoID || s.Current.Layout != nil ||
		s.Prepared != nil || s.ConfigJobID != "" || s.GatewayPending != "" || blocked(s.Job) ||
		(s.Job != nil && s.Job.Phase == "prepared") {
		return state{}, errConfiguration
	}
	for k := range keys {
		if _, known := reflect.TypeOf(s).FieldByName(k); !known {
			return state{}, errConfiguration
		}
	}
	return s, nil
}

func adoptPair(s state, current, previous Release, fp string) ([]byte, error) {
	if !hashRE.MatchString(fp) || fp != s.Fingerprint || !newer(current.Version, s.Current.Version) ||
		!newer(current.Version, previous.Version) || !reversible(current, previous) ||
		!eligible(previous, current) || current.Revision == previous.Revision ||
		current.Layout != nil || previous.Layout != nil || current.Transition != nil || previous.Transition != nil ||
		(s.Candidate != nil && (s.Candidate.Asset <= 0 || !newer(current.Version, s.Candidate.Release.Version))) {
		return nil, errConfiguration
	}
	// Keep the gateway proof and anti-replay history. The old job, candidate and
	// fast plan belong to the archived state, never to the newly observed pair.
	next := state{Current: current, Previous: &previous, Fingerprint: fp,
		GatewayAccepted: s.GatewayAccepted, Used: s.Used}
	return json.Marshal(next)
}

func (e *engine) reviewRegistration(before []byte, h host) (registrationReview, []byte, error) {
	var r registrationReview
	s, err := registrationState(before, e.c)
	if err != nil {
		return r, nil, err
	}
	if s.GatewayAccepted != "" {
		record, err := e.gatewayRecord(s.GatewayAccepted)
		if err != nil {
			return r, nil, err
		}
		h.gateway = &record.Proof
	}
	current, a, x := registrationInput(e.c, "active")
	previous, b, y := registrationInput(e.c, "rollback")
	if x != nil || y != nil {
		return r, nil, errConfiguration
	}
	r = registrationReview{Version: 1, State: hash(before), Active: current.Version, Rollback: previous.Version,
		Current: a, Previous: b, Candidate: hash(nil)}
	if s.Candidate != nil {
		cached, digest, err := registrationInput(e.c, "candidate")
		if err != nil || !reflect.DeepEqual(cached, s.Candidate.Release) {
			return r, nil, errConfiguration
		}
		r.Candidate = digest
	}
	receipt, err := h.perform("registration", current, previous, "", "")
	var seen struct{ Fingerprint, Instance string }
	if err != nil || distinctJSON([]byte(receipt)) != nil || strict([]byte(receipt), &seen) != nil ||
		!hashRE.MatchString(seen.Instance) {
		return r, nil, errConfiguration
	}
	r.Fingerprint, r.Instance = seen.Fingerprint, seen.Instance
	after, err := adoptPair(s, current, previous, r.Fingerprint)
	r.After = hash(after)
	return r, after, err
}

func registrationApproval() (registrationReview, error) {
	var a registrationReview
	raw, err := privateRead(filepath.Join(etc, "registration-approval.json"), 8192)
	if err != nil || distinctJSON(raw) != nil || strict(raw, &a) != nil || !hashRE.MatchString(a.State) {
		return a, errConfiguration
	}
	// Reject case aliases and missing keys in a privileged approval.
	var fields map[string]json.RawMessage
	shape := reflect.TypeOf(a)
	if json.Unmarshal(raw, &fields) != nil || len(fields) != shape.NumField() {
		return a, errConfiguration
	}
	for i := 0; i < shape.NumField(); i++ {
		if fields[shape.Field(i).Tag.Get("json")] == nil {
			return a, errConfiguration
		}
	}
	return a, nil
}

func (e *engine) registrationCommand(audit bool) error {
	if os.Geteuid() != 0 {
		return errConfiguration
	}
	lock, err := lockAdapter() // main already holds coordinator.lock
	if err != nil {
		return err
	}
	defer lock.Close()
	h := host{lock: lock}
	path := filepath.Join(e.root, "state.json")
	live, err := privateRead(path, 8<<20)
	if err != nil {
		return err
	}
	if audit {
		r, _, err := e.reviewRegistration(live, h)
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(r) // expires=0 requires an explicit operator decision
	}
	a, err := registrationApproval()
	if err != nil {
		return err
	}
	prefix := filepath.Join(e.root, "registration-"+a.State)
	before, be := privateRead(prefix+".before.json", 8<<20)
	if os.IsNotExist(be) {
		before = live
	} else if be != nil {
		return be
	}
	if hash(before) != a.State {
		return errConfiguration
	}
	r, after, err := e.reviewRegistration(before, h)
	if err != nil || !a.approves(r, time.Now().Unix()) {
		return errConfiguration
	}
	intent, err := json.Marshal(r)
	old, ie := privateRead(prefix+".intent.json", 8192)
	done, de := privateRead(prefix+".done", 64)
	if err != nil || (ie != nil && !os.IsNotExist(ie)) || (de != nil && !os.IsNotExist(de)) ||
		!candidateMigrationEvidenceMatches(be == nil, ie == nil, de == nil, old, done, intent, live, before, after) {
		return errConfiguration
	}
	if de == nil {
		return nil
	}
	if err = sealCandidateEvidence(prefix+".before.json", before); err != nil {
		return err
	}
	if err = sealCandidateEvidence(prefix+".intent.json", intent); err != nil {
		return err
	}
	check, _, err := e.reviewRegistration(before, h)
	now, x := registrationApproval()
	if err != nil || x != nil || now != a || check != r || !a.approves(check, time.Now().Unix()) {
		return errConfiguration
	}
	if bytes.Equal(live, before) {
		if err = e.gatewayStateCAS(path, before, after); err != nil {
			return err
		}
	}
	got, err := privateRead(path, 8<<20)
	if err != nil || !bytes.Equal(got, after) {
		return errConfiguration
	}
	return sealCandidateEvidence(prefix+".done", []byte(hash(intent)))
}
