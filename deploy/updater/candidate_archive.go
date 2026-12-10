package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"time"
)

// Legacy offline housekeeping approval for a Candidate identical to Current.
// A genuinely newer Candidate has a separate, more tightly bound approval.
type archiveApproval struct {
	Version int    `json:"version"`
	State   string `json:"state_sha256"`
	Current string `json:"current_manifest_sha256"`
	Expires int64  `json:"expires"`
}

// A separate, stricter operation for an actual signed newer candidate. This
// never changes archive-current-candidate's same-release-only contract.
type candidateMigrationApproval struct {
	Version    int    `json:"version"`
	State      string `json:"state_sha256"`
	Current    string `json:"current_manifest_sha256"`
	Candidate  string `json:"candidate_manifest_sha256"`
	Transition string `json:"candidate_transition_sha256"`
	Asset      int64  `json:"candidate_asset_id"`
	Expires    int64  `json:"expires"`
}

func (a candidateMigrationApproval) valid(state, current, candidate, transition string, asset int64, now int64) bool {
	return a.Version == 1 && hashRE.MatchString(state) && hashRE.MatchString(current) &&
		hashRE.MatchString(candidate) && hashRE.MatchString(transition) &&
		a.State == state && a.Current == current &&
		a.Candidate == candidate && a.Transition == transition && asset > 0 && a.Asset == asset &&
		a.Expires > now && a.Expires <= now+86400
}

type candidateMigrationReceipt struct {
	Version    int    `json:"version"`
	Before     string `json:"before_state_sha256"`
	After      string `json:"after_state_sha256"`
	Current    string `json:"current_manifest_sha256"`
	Candidate  string `json:"candidate_manifest_sha256"`
	Transition string `json:"candidate_transition_sha256"`
	Asset      int64  `json:"candidate_asset_id"`
}

const (
	candidateMigrationApprovalPath = etc + "/candidate-migration-approval.json"
	candidateMigrationTargetPath   = etc + "/candidate-migration-target.json"
	candidateMigrationTargetSig    = candidateMigrationTargetPath + ".sig"
	candidateMigrationSidecarPath  = etc + "/candidate-migration-transition-v1.json"
	candidateMigrationSidecarSig   = candidateMigrationSidecarPath + ".sig"
)

func (a archiveApproval) valid(signed string, now int64) bool {
	return a.Version == 1 && hashRE.MatchString(a.State) && hashRE.MatchString(signed) &&
		a.Current == signed && a.Expires > now && a.Expires <= now+86400
}

func candidateProjection(before []byte, allowNewer bool) ([]byte, error) {
	var s state
	if distinctJSON(before) != nil || strict(before, &s) != nil || s.Prepared != nil ||
		blocked(s.Job) || (s.Job != nil && s.Job.Phase == "prepared") ||
		s.GatewayPending != "" || s.GatewayAccepted != "" || s.ConfigJobID != "" ||
		!hashRE.MatchString(s.Fingerprint) || !tagRE.MatchString(s.Current.Version) ||
		s.Current.Layout != nil || s.Candidate == nil || s.Candidate.Asset <= 0 ||
		s.Candidate.Release.Layout != nil {
		return nil, errConfiguration
	}
	if allowNewer {
		if reflect.DeepEqual(s.Candidate.Release, s.Current) ||
			!newer(s.Candidate.Release.Version, s.Current.Version) ||
			!eligible(s.Current, s.Candidate.Release) || !reversible(s.Current, s.Candidate.Release) {
			return nil, errConfiguration
		}
	} else if !reflect.DeepEqual(s.Candidate.Release, s.Current) {
		return nil, errConfiguration
	}
	// Preserve every byte outside the Candidate value. Go's case-insensitive
	// struct decoder alone would accept e.g. "candidate" alongside "Candidate".
	d := json.NewDecoder(bytes.NewReader(before))
	if t, err := d.Token(); err != nil || t != json.Delim('{') {
		return nil, errConfiguration
	}
	lo, hi := 0, 0
	var incumbent, cached json.RawMessage
	var hasPrepared bool
	for d.More() {
		t, err := d.Token()
		k, ok := t.(string)
		if !ok || err != nil {
			return nil, errConfiguration
		}
		if _, known := reflect.TypeOf(s).FieldByName(k); !known {
			return nil, errConfiguration
		}
		var raw json.RawMessage
		if d.Decode(&raw) != nil {
			return nil, errConfiguration
		}
		switch k {
		case "Current":
			incumbent = raw
		case "Prepared":
			hasPrepared = bytes.Equal(raw, []byte("null"))
		case "Candidate":
			var fields map[string]json.RawMessage
			if json.Unmarshal(raw, &fields) != nil || len(fields) != 2 || fields["Asset"] == nil {
				return nil, errConfiguration
			}
			cached = fields["Release"]
			hi = int(d.InputOffset())
			lo = hi - len(raw)
		}
	}
	// Compare the full JSON values too: absent and explicitly empty fields,
	// large integers and the optional transition sidecar must not be conflated.
	value := func(b []byte) (any, error) {
		p := json.NewDecoder(bytes.NewReader(b))
		p.UseNumber()
		var v any
		err := p.Decode(&v)
		return v, err
	}
	cur, x := value(incumbent)
	target, y := value(cached)
	sameRelease := reflect.DeepEqual(cur, target)
	if lo <= 0 || !hasPrepared || x != nil || y != nil || (allowNewer && sameRelease) || (!allowNewer && !sameRelease) {
		return nil, errConfiguration
	}
	after := append([]byte(nil), before[:lo]...)
	after = append(after, "null"...)
	return append(after, before[hi:]...), nil
}

func archiveProjection(before []byte) ([]byte, error) {
	return candidateProjection(before, false)
}

func archiveMigrationProjection(before []byte) ([]byte, error) {
	return candidateProjection(before, true)
}

func verifyCandidateMigrationManifest(c Config, expected candidate, raw, sig, sidecar, sidecarSig []byte) (string, string, error) {
	if expected.Asset <= 0 || expected.Release.Layout != nil || distinctJSON(raw) != nil {
		return "", "", errConfiguration
	}
	match := tagRE.FindStringSubmatch(expected.Release.Version)
	if match == nil || (c.Channel == "stable" && match[4] != "") {
		return "", "", errConfiguration
	}
	r, err := verified(c, expected.Release.Version, raw, sig)
	if err != nil {
		return "", "", errConfiguration
	}
	want := expected.Release
	want.Transition = nil
	if !reflect.DeepEqual(r, want) {
		return "", "", errConfiguration
	}
	transitionDigest := hash(nil)
	if len(sidecar) == 0 && len(sidecarSig) == 0 {
		if expected.Release.Transition != nil {
			return "", "", errConfiguration
		}
	} else {
		if len(sidecar) == 0 || len(sidecarSig) == 0 || distinctJSON(sidecar) != nil {
			return "", "", errConfiguration
		}
		tr, err := verifyTransition(c, r, raw, sidecar, sidecarSig)
		if err != nil {
			return "", "", errConfiguration
		}
		r.Transition = tr
		transitionDigest = hash(sidecar)
	}
	if !reflect.DeepEqual(r, expected.Release) {
		return "", "", errConfiguration
	}
	return hash(raw), transitionDigest, nil
}

func optionalPrivatePair(first, second string, limit int64) ([]byte, []byte, error) {
	a, errA := privateRead(first, limit)
	b, errB := privateRead(second, 512)
	missingA, missingB := os.IsNotExist(errA), os.IsNotExist(errB)
	if missingA && missingB {
		return nil, nil, nil
	}
	if errA != nil || errB != nil {
		return nil, nil, errConfiguration
	}
	return a, b, nil
}

func candidateMigrationEvidenceMatches(beforeExists, intentExists, doneExists bool,
	storedIntent, storedDone, expectedIntent, live, before, after []byte) bool {
	if (!beforeExists && (intentExists || doneExists)) || (!intentExists && doneExists) ||
		(intentExists && !bytes.Equal(storedIntent, expectedIntent)) ||
		(doneExists && (!bytes.Equal(storedDone, []byte(hash(expectedIntent))) || !bytes.Equal(live, after))) {
		return false
	}
	if !doneExists && !bytes.Equal(live, before) && !bytes.Equal(live, after) {
		return false
	}
	if !intentExists && !bytes.Equal(live, before) {
		return false
	}
	return true
}

func parseCandidateMigrationApproval(b []byte) (candidateMigrationApproval, error) {
	var a candidateMigrationApproval
	var fields map[string]json.RawMessage
	if distinctJSON(b) != nil || strict(b, &a) != nil || json.Unmarshal(b, &fields) != nil ||
		len(fields) != 7 || fields["version"] == nil || fields["state_sha256"] == nil ||
		fields["current_manifest_sha256"] == nil ||
		fields["candidate_manifest_sha256"] == nil || fields["candidate_transition_sha256"] == nil ||
		fields["candidate_asset_id"] == nil || fields["expires"] == nil {
		return a, errConfiguration
	}
	return a, nil
}

func readCandidateMigrationApproval() (candidateMigrationApproval, error) {
	b, err := privateRead(candidateMigrationApprovalPath, 4096)
	if err != nil {
		return candidateMigrationApproval{}, errConfiguration
	}
	return parseCandidateMigrationApproval(b)
}

func readCandidateMigrationManifest(c Config, expected candidate) (string, string, error) {
	raw, err := privateRead(candidateMigrationTargetPath, 128<<10)
	if err != nil {
		return "", "", errConfiguration
	}
	sig, err := privateRead(candidateMigrationTargetSig, 512)
	if err != nil {
		return "", "", errConfiguration
	}
	sidecar, sidecarSig, err := optionalPrivatePair(candidateMigrationSidecarPath, candidateMigrationSidecarSig, 16384)
	if err != nil {
		return "", "", err
	}
	return verifyCandidateMigrationManifest(c, expected, raw, sig, sidecar, sidecarSig)
}

// Root-private evidence is never replaced. A partial write fails closed on
// the next read. Sync existing, matching evidence too when resuming a crash.
func sealCandidateEvidence(path string, data []byte) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err == nil {
		_, err = f.Write(data)
		if err == nil {
			err = f.Sync()
		}
		x := f.Close()
		if err != nil {
			return err
		}
		if x != nil {
			return x
		}
	} else if !os.IsExist(err) {
		return err
	}
	got, err := privateRead(path, int64(len(data)))
	if err != nil || !bytes.Equal(got, data) {
		return errConfiguration
	}
	for _, name := range []string{path, filepath.Dir(path)} {
		h, err := os.Open(name)
		if err != nil {
			return err
		}
		err = h.Sync()
		x := h.Close()
		if err != nil {
			return err
		}
		if x != nil {
			return x
		}
	}
	return nil
}

// Called with both locks, after verification of the incumbent signed manifest.
func (e *engine) archiveCurrentCandidate(signed string) error {
	b, err := privateRead(etc+"/candidate-archive-approval.json", 4096)
	var a archiveApproval
	var fields map[string]json.RawMessage
	if err != nil || distinctJSON(b) != nil || strict(b, &a) != nil || json.Unmarshal(b, &fields) != nil ||
		len(fields) != 4 || fields["version"] == nil || fields["state_sha256"] == nil ||
		fields["current_manifest_sha256"] == nil || fields["expires"] == nil || !a.valid(signed, time.Now().Unix()) {
		return errConfiguration
	}
	if _, err := os.Lstat(filepath.Join(e.public, "maintenance")); !os.IsNotExist(err) {
		return errConfiguration
	}
	path := filepath.Join(e.root, "state.json")
	live, err := privateRead(path, 8<<20)
	var seen state
	if err != nil || distinctJSON(live) != nil || strict(live, &seen) != nil || !reflect.DeepEqual(seen, e.st) {
		return errConfiguration
	}
	base := filepath.Join(e.root, "candidate-"+a.State)
	old, err := privateRead(base+".before.json", 8<<20)
	missing := os.IsNotExist(err)
	if missing {
		old = live
	} else if err != nil {
		return err
	}
	if hash(old) != a.State {
		return errConfiguration
	}
	after, err := archiveProjection(old)
	if err != nil || (!bytes.Equal(live, old) && !bytes.Equal(live, after)) {
		return errConfiguration
	}
	done := []byte(hash(after))
	receipt, err := privateRead(base+".done", 64)
	if err == nil {
		if missing || !bytes.Equal(receipt, done) || !bytes.Equal(live, after) {
			return errConfiguration // never consume a newly populated cache on replay
		}
	} else if !os.IsNotExist(err) {
		return err
	} else {
		if err = sealCandidateEvidence(base+".before.json", old); err != nil {
			return err
		}
		actual, err := privateRead(path, 8<<20)
		if err != nil || !bytes.Equal(actual, live) || !a.valid(signed, time.Now().Unix()) {
			return errConfiguration
		}
		if bytes.Equal(live, old) {
			if err = atomicBytes(path, after, 0600); err != nil {
				return err
			}
		}
		actual, err = privateRead(path, 8<<20)
		if err != nil || !bytes.Equal(actual, after) {
			return errConfiguration
		}
		if err = sealCandidateEvidence(base+".done", done); err != nil {
			return err
		}
	}
	fmt.Printf("candidate archived: before=%s after=%s\n", a.State, done)
	return nil
}

// archiveApprovedCandidate is an offline, root-only migration precondition
// helper. configurationCommand holds coordinator.lock from run and adapter.lock
// around this method, including every read, compare, evidence sync and update.
func (e *engine) archiveApprovedCandidate(signedCurrent string) error {
	a, err := readCandidateMigrationApproval()
	if err != nil {
		return err
	}
	if !hashRE.MatchString(a.State) {
		return errConfiguration
	}
	path := filepath.Join(e.root, "state.json")
	live, err := privateRead(path, 8<<20)
	var seen state
	if err != nil || distinctJSON(live) != nil || strict(live, &seen) != nil || !reflect.DeepEqual(seen, e.st) {
		return errConfiguration
	}
	base := filepath.Join(e.root, "candidate-migration-"+a.State)
	beforePath, intentPath, donePath := base+".before.json", base+".intent.json", base+".done"
	old, readErr := privateRead(beforePath, 8<<20)
	beforeMissing := os.IsNotExist(readErr)
	if beforeMissing {
		old = live
	} else if readErr != nil {
		return readErr
	}
	if hash(old) != a.State || distinctJSON(old) != nil {
		return errConfiguration
	}
	var original state
	if strict(old, &original) != nil || !reflect.DeepEqual(original.Current, e.st.Current) {
		return errConfiguration
	}
	after, err := archiveMigrationProjection(old)
	if err != nil || (!bytes.Equal(live, old) && !bytes.Equal(live, after)) {
		return errConfiguration
	}
	if _, err := os.Lstat(filepath.Join(e.public, "maintenance")); !os.IsNotExist(err) {
		return errConfiguration
	}
	current, err := signedInput(e.c, "current", original.Current)
	if err != nil || current != signedCurrent {
		return errConfiguration
	}
	candidateDigest, transitionDigest, err := readCandidateMigrationManifest(e.c, *original.Candidate)
	afterDigest := hash(after)
	if err != nil || !a.valid(a.State, current, candidateDigest, transitionDigest, original.Candidate.Asset, time.Now().Unix()) {
		return errConfiguration
	}

	intent := candidateMigrationReceipt{1, a.State, afterDigest, current, candidateDigest, transitionDigest, original.Candidate.Asset}
	intentBytes, err := json.Marshal(intent)
	if err != nil {
		return errConfiguration
	}
	oldIntent, intentErr := privateRead(intentPath, 4096)
	intentMissing := os.IsNotExist(intentErr)
	if intentErr != nil && !intentMissing {
		return intentErr
	}
	done, doneErr := privateRead(donePath, 64)
	doneMissing := os.IsNotExist(doneErr)
	if doneErr != nil && !doneMissing {
		return doneErr
	}
	if !candidateMigrationEvidenceMatches(!beforeMissing, !intentMissing, !doneMissing,
		oldIntent, done, intentBytes, live, old, after) {
		return errConfiguration
	}
	if beforeMissing {
		if err = sealCandidateEvidence(beforePath, old); err != nil {
			return err
		}
	}
	if intentMissing {
		if err = sealCandidateEvidence(intentPath, intentBytes); err != nil {
			return err
		}
	}
	if doneMissing {
		actual, x := privateRead(path, 8<<20)
		if x != nil || (!bytes.Equal(actual, old) && !bytes.Equal(actual, after)) {
			return errConfiguration
		}
		// Revalidate the exact signed inputs and live approval immediately before
		// the compare-and-swap, while both locks are still held.
		aNow, x := readCandidateMigrationApproval()
		if x != nil || !aNow.valid(a.State, current, candidateDigest, transitionDigest, original.Candidate.Asset, time.Now().Unix()) {
			return errConfiguration
		}
		currentNow, x := signedInput(e.c, "current", original.Current)
		candidateNow, transitionNow, y := readCandidateMigrationManifest(e.c, *original.Candidate)
		_, maintenanceErr := os.Lstat(filepath.Join(e.public, "maintenance"))
		if x != nil || y != nil || !os.IsNotExist(maintenanceErr) ||
			currentNow != current || candidateNow != candidateDigest || transitionNow != transitionDigest {
			return errConfiguration
		}
		if bytes.Equal(actual, old) {
			if err = atomicBytes(path, after, 0600); err != nil {
				return err
			}
		}
		actual, err = privateRead(path, 8<<20)
		if err != nil || !bytes.Equal(actual, after) {
			return errConfiguration
		}
		if err = sealCandidateEvidence(donePath, []byte(hash(intentBytes))); err != nil {
			return err
		}
	}
	fmt.Println("approved candidate archived; root-private receipt sealed")
	return nil
}
