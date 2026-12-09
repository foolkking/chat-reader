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

// Offline housekeeping before first gateway registration. This is not a
// general discard operation: even an unprepared, genuinely newer release is
// ineligible. No host operation, HTTP command or feed lookup is involved.
type archiveApproval struct {
	Version int    `json:"version"`
	State   string `json:"state_sha256"`
	Current string `json:"current_manifest_sha256"`
	Expires int64  `json:"expires"`
}

func (a archiveApproval) valid(signed string, now int64) bool {
	return a.Version == 1 && hashRE.MatchString(a.State) && hashRE.MatchString(signed) &&
		a.Current == signed && a.Expires > now && a.Expires <= now+86400
}

func archiveProjection(before []byte) ([]byte, error) {
	var s state
	if distinctJSON(before) != nil || strict(before, &s) != nil || s.Prepared != nil ||
		blocked(s.Job) || (s.Job != nil && s.Job.Phase == "prepared") ||
		s.GatewayPending != "" || s.GatewayAccepted != "" || s.ConfigJobID != "" ||
		!hashRE.MatchString(s.Fingerprint) || !tagRE.MatchString(s.Current.Version) ||
		s.Current.Layout != nil || s.Candidate == nil || s.Candidate.Asset <= 0 ||
		!reflect.DeepEqual(s.Candidate.Release, s.Current) {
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
	if lo <= 0 || !hasPrepared || x != nil || y != nil || !reflect.DeepEqual(cur, target) {
		return nil, errConfiguration
	}
	after := append([]byte(nil), before[:lo]...)
	after = append(after, "null"...)
	return append(after, before[hi:]...), nil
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
