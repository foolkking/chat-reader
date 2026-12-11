package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"time"
)

var errConfiguration = errors.New("configuration proof, state or local approval does not match")

// Unlike decoding to a map, retain evidence of repeated keys all the way down.
func distinctJSON(data []byte) error {
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var value func(int) error
	value = func(depth int) error {
		if depth > 64 {
			return errConfiguration
		}
		v, err := d.Token()
		if err != nil {
			return err
		}
		switch v {
		case json.Delim('{'):
			seen := map[string]bool{}
			for d.More() {
				k, x := d.Token()
				key, ok := k.(string)
				if x != nil || !ok || seen[key] {
					return errConfiguration
				}
				seen[key] = true
				if x := value(depth + 1); x != nil {
					return x
				}
			}
			t, err := d.Token()
			if err != nil || t != json.Delim('}') {
				return errConfiguration
			}
		case json.Delim('['):
			for d.More() {
				if x := value(depth + 1); x != nil {
					return x
				}
			}
			t, err := d.Token()
			if err != nil || t != json.Delim(']') {
				return errConfiguration
			}
		}
		return nil
	}
	if err := value(0); err != nil {
		return err
	}
	if _, err := d.Token(); err != io.EOF {
		return errConfiguration
	}
	return nil
}

type gatewayProof struct {
	BeforeHost string `json:"before_host"`
	AfterHost  string `json:"after_host"`
	BeforeFP   string `json:"before_fp"`
	AfterFP    string `json:"after_fp"`
	Alias      string `json:"alias"`
	Approval   string `json:"approval"`
}

func (p gatewayProof) valid() bool {
	for _, s := range []string{p.BeforeHost, p.AfterHost, p.BeforeFP, p.AfterFP, p.Approval} {
		if !hashRE.MatchString(s) {
			return false
		}
	}
	// Full canonical DNS/HTTPS parsing and site binding are in the root adapter.
	return p.BeforeHost != p.AfterHost && p.BeforeFP != p.AfterFP && p.Alias != ""
}

type gatewayRecord struct {
	Before []byte // exact private journal, including any prior job and history
	Proof  gatewayProof
	// Previous binds a registered-alias rotation to the accepted proof it replaces.
	Previous string `json:",omitempty"`
}

// Preserve fields not owned by configuration registration, including their
// actual values when default-valued fields were omitted by an older updater.
func gatewayStates(record gatewayRecord, key string) (pending, after []byte, err error) {
	var original state
	if !record.Proof.valid() || record.Previous != "" || !hashRE.MatchString(key) || distinctJSON(record.Before) != nil ||
		strict(record.Before, &original) != nil || original.Fingerprint != record.Proof.BeforeFP ||
		original.Prepared != nil || original.Candidate != nil || blocked(original.Job) ||
		original.GatewayAccepted != "" || original.GatewayPending != "" {
		return nil, nil, errConfiguration
	}
	var doc map[string]json.RawMessage
	if err = json.Unmarshal(record.Before, &doc); err != nil {
		return
	}
	doc["GatewayPending"], _ = json.Marshal(key)
	if pending, err = json.Marshal(doc); err != nil {
		return
	}
	delete(doc, "GatewayPending")
	doc["GatewayAccepted"], _ = json.Marshal(key)
	doc["Fingerprint"], _ = json.Marshal(record.Proof.AfterFP)
	after, err = json.Marshal(doc)
	return
}

// A rotation has its own recovery tuple: the old accepted registration remains
// active while pending, and is replaced only after the root adapter confirms
// the exact new host configuration.
func gatewayRotationStates(record gatewayRecord, key, previousKey string, previous gatewayProof) (pending, after []byte, err error) {
	var original state
	if !record.Proof.valid() || !previous.valid() || !hashRE.MatchString(key) ||
		!hashRE.MatchString(previousKey) || record.Previous != previousKey ||
		distinctJSON(record.Before) != nil || strict(record.Before, &original) != nil ||
		original.Fingerprint != record.Proof.BeforeFP || original.GatewayAccepted != previousKey ||
		original.GatewayPending != "" || original.Prepared != nil || original.Candidate != nil ||
		blocked(original.Job) || record.Proof.Alias == previous.Alias {
		return nil, nil, errConfiguration
	}
	var doc map[string]json.RawMessage
	if err = json.Unmarshal(record.Before, &doc); err != nil {
		return
	}
	doc["GatewayPending"], _ = json.Marshal(key)
	if pending, err = json.Marshal(doc); err != nil {
		return
	}
	delete(doc, "GatewayPending")
	doc["GatewayAccepted"], _ = json.Marshal(key)
	doc["Fingerprint"], _ = json.Marshal(record.Proof.AfterFP)
	after, err = json.Marshal(doc)
	return
}

type aliasApproval struct {
	Version         int    `json:"version"`
	Alias           string `json:"alias"`
	FromAlias       string `json:"from_alias"`
	CurrentManifest string `json:"current_manifest_sha256"`
	TargetManifest  string `json:"target_manifest_sha256"`
	PrepareID       string `json:"prepare_id"`
	ApplyID         string `json:"apply_id"`
	Expires         int64  `json:"expires"`
}

type aliasLayout struct {
	BeforeCompose string `json:"before_compose"`
	AfterCompose  string `json:"after_compose"`
	BeforeSeal    string `json:"before_seal"`
	AfterSeal     string `json:"after_seal"`
}

func (l aliasLayout) valid() bool {
	return hashRE.MatchString(l.BeforeCompose) && hashRE.MatchString(l.AfterCompose) &&
		hashRE.MatchString(l.BeforeSeal) && hashRE.MatchString(l.AfterSeal) &&
		l.BeforeCompose != l.AfterCompose && l.BeforeSeal != l.AfterSeal
}

type aliasPlan struct {
	aliasApproval
	From     string       `json:"from"`
	Target   string       `json:"target"`
	BeforeFP string       `json:"before_fp"`
	Source   string       `json:"source_sha256"`
	Layout   *aliasLayout `json:"layout,omitempty"`
}

func (a aliasApproval) valid(now int64) bool {
	return a.Version == 1 && a.Alias != "" && hashRE.MatchString(a.CurrentManifest) &&
		hashRE.MatchString(a.TargetManifest) && a.CurrentManifest != a.TargetManifest &&
		(a.FromAlias == "" || a.FromAlias != a.Alias) &&
		idRE.MatchString(a.PrepareID) && idRE.MatchString(a.ApplyID) && a.PrepareID != a.ApplyID &&
		a.Expires > now && a.Expires <= now+86400
}

func configCommand(op string) bool {
	return contains([]string{"archive-current-candidate", "archive-approved-candidate", "audit-configuration", "accept-configuration", "prepare-configuration", "apply-configuration", "discard-configuration", "recover-configuration"}, op)
}
func (e *engine) checkForPlan() (candidate, error) {
	if e.configuration == nil {
		return e.s.check()
	}
	s, ok := e.s.(interface {
		checkManifest(string) (candidate, error)
	})
	if !ok {
		return candidate{}, errConfiguration
	}
	return s.checkManifest(e.configuration.TargetManifest)
}

func (e *engine) configurationIntent(action string, i intent) bool {
	staged := e.st.Prepared
	p := e.configuration
	if p == nil {
		return staged == nil || staged.Configuration == nil
	}
	if !p.aliasApproval.valid(time.Now().Unix()) || p.Layout == nil || !p.Layout.valid() ||
		!hashRE.MatchString(p.Source) || p.From != i.Expected || p.Target != i.Target ||
		e.st.Fingerprint != p.BeforeFP || e.st.Candidate == nil ||
		!reversible(e.st.Current, e.st.Candidate.Release) {
		return false
	}
	switch action {
	case "prepare":
		return i.ID == p.PrepareID && staged == nil
	case "apply":
		return i.ID == p.ApplyID && i.Preparation == p.PrepareID && staged != nil &&
			staged.JobID == p.PrepareID && staged.Plan.Mode == "full" && reflect.DeepEqual(staged.Configuration, p)
	}
	return false
}

func signedInput(c Config, name string, expected Release) (string, error) {
	path := filepath.Join(etc, "configuration-"+name+".json")
	raw, err := privateRead(path, 128<<10)
	if err != nil {
		return "", err
	}
	sig, err := privateRead(path+".sig", 512)
	if err != nil {
		return "", err
	}
	signed, err := verified(c, expected.Version, raw, sig)
	expected.Transition = nil // separately signed sidecar, never a v1 manifest field
	if distinctJSON(raw) != nil || err != nil || !reflect.DeepEqual(expected, signed) {
		return "", errConfiguration
	}
	return hash(raw), nil
}

func (e *engine) configurationCommand(op string) error {
	if os.Geteuid() != 0 || (blocked(e.st.Job) && op != "recover-configuration") || !hashRE.MatchString(e.st.Fingerprint) {
		return errConfiguration
	}
	// main already owns coordinator.lock. Hold the *same open file description*
	// across host subprocesses and state fsync, not merely their individual calls.
	lock, err := lockAdapter()
	if err != nil {
		return err
	}
	defer lock.Close()
	h := host{lock: lock}
	manifestName := "current"
	if op == "recover-configuration" && e.st.Prepared == nil {
		manifestName = "target"
	}
	current, err := signedInput(e.c, manifestName, e.st.Current)
	if err != nil {
		return err
	}
	if op == "archive-current-candidate" {
		return e.archiveCurrentCandidate(current)
	}
	if op == "archive-approved-candidate" {
		return e.archiveApprovedCandidate(current)
	}
	if op == "audit-configuration" || op == "accept-configuration" {
		return e.registerGateway(op, h)
	}
	if e.st.GatewayPending != "" || !hashRE.MatchString(e.st.GatewayAccepted) {
		return errConfiguration
	}
	if op == "recover-configuration" {
		return e.recoverConfiguration(h)
	}
	if op == "discard-configuration" {
		s := e.st.Prepared
		if s == nil || s.Configuration == nil || s.From != identity(e.st.Current) || s.Fingerprint != e.st.Fingerprint ||
			e.st.Job == nil || !contains([]string{"prepared", "refused"}, e.st.Job.Phase) {
			return errConfiguration
		}
		if _, err = h.perform("alias-discard", e.st.Current, e.st.Current, e.st.Fingerprint, ""); err != nil {
			return err
		}
		e.st.Prepared = nil
		e.st.Candidate = nil
		return e.save()
	}
	var a aliasApproval
	raw, err := privateRead(etc+"/alias-authorization.json", 16384)
	if err != nil || distinctJSON(raw) != nil || strict(raw, &a) != nil || !a.valid(time.Now().Unix()) ||
		current != a.CurrentManifest {
		return errConfiguration
	}
	src, err := os.ReadFile(etc + "/source.json")
	var trusted Config
	if err != nil || distinctJSON(src) != nil || strict(src, &trusted) != nil || trusted != e.c {
		return errConfiguration
	}
	p := &aliasPlan{aliasApproval: a, From: identity(e.st.Current), BeforeFP: e.st.Fingerprint, Source: hash(src)}
	e.configuration = p
	var c candidate
	action, id := "prepare", a.PrepareID
	if op == "prepare-configuration" {
		if e.st.Prepared != nil || contains(e.st.Used, id) || contains(e.st.Used, a.ApplyID) {
			return errConfiguration
		}
		c, err = e.checkForPlan()
		if err != nil || c.Asset < 1 || (e.st.Candidate != nil && !reflect.DeepEqual(c, *e.st.Candidate)) {
			return errConfiguration
		}
	} else {
		action, id = "apply", a.ApplyID
		if !e.st.ready() || e.st.Prepared.Configuration == nil || contains(e.st.Used, id) {
			return errConfiguration
		}
		c = *e.st.Candidate
	}
	target, err := signedInput(e.c, "target", c.Release)
	if err != nil || target != a.TargetManifest || !newer(c.Release.Version, e.st.Current.Version) ||
		!eligible(e.st.Current, c.Release) || !reversible(e.st.Current, c.Release) {
		return errConfiguration
	}
	// Bind the on-disk gateway materials back to A, not just whatever files
	// happen to be present when the private recovery bundle is made.
	record, err := privateRead(filepath.Join(e.root, "gateway-"+e.st.GatewayAccepted+".json"), 12<<20)
	var registration gatewayRecord
	if err != nil || hash(record) != e.st.GatewayAccepted || strict(record, &registration) != nil ||
		!registration.Proof.valid() || registration.Proof.Alias != a.Alias {
		return errConfiguration
	}
	h.gateway = &registration.Proof
	p.Target = identity(c.Release)
	h.plan = p
	proof, err := h.perform("alias-plan", e.st.Current, c.Release, p.BeforeFP, "")
	var l aliasLayout
	if err != nil || strict([]byte(proof), &l) != nil || !l.valid() {
		return errConfiguration
	}
	p.Layout = &l
	i := intent{Expected: p.From, Target: p.Target, ID: id}
	if action == "apply" {
		i.Preparation = p.PrepareID
	}
	e.st.Candidate = &c
	if !e.configurationIntent(action, i) {
		return errConfiguration
	}
	e.h = h
	// Synchronous CLI owner, still using the regular journal, replay check,
	// monitor ticket, archive verification, capacity, backup and switch gates.
	var work func()
	e.launch = func(f func()) { work = f }
	// The administrator must obtain the existing /ticket for this exact id
	// before stopping control. Do not mint a ticket to satisfy our own check.
	if err = e.start(action, i); err != nil || work == nil {
		return errConfiguration
	}
	work()
	wanted := "prepared"
	if action == "apply" {
		wanted = "succeeded"
	}
	var saved state
	if readJSON(filepath.Join(e.root, "state.json"), &saved) != nil || !reflect.DeepEqual(saved, e.st) ||
		e.st.Job == nil || e.st.Job.ID != id || e.st.Job.Phase != wanted {
		return errConfiguration
	}
	return nil
}

// A root retry can finish only a verified *complete* pair of pointers: it
// never reconstructs a pointer or starts a stopped/partly switched program.
func (e *engine) recoverConfiguration(h host) error {
	s, j := &e.st, e.st.Job
	if j == nil || s.ConfigJobID != j.ID || (j.Phase != "commit" && j.Phase != "recovery_required") ||
		j.Action != "apply" || !idRE.MatchString(j.ID) {
		return errConfiguration
	}
	dir := filepath.Join(e.root, "jobs", j.ID)
	if staged := s.Prepared; staged != nil {
		p := staged.Configuration
		if p == nil || s.Candidate == nil || !reflect.DeepEqual(*s.Candidate, staged.Candidate) ||
			staged.JobID != p.PrepareID || staged.Plan.Mode != "full" || j.ID != p.ApplyID ||
			j.Expected != p.From || j.Target != p.Target || p.BeforeFP != s.Fingerprint ||
			!p.aliasApproval.valid(time.Now().Unix()) {
			return errConfiguration
		}
		old, next := s.Current, s.Candidate.Release
		if identity(old) != p.From || identity(next) != p.Target || !reversible(old, next) || !eligible(old, next) {
			return errConfiguration
		}
		from, x := signedInput(e.c, "current", old)
		to, y := signedInput(e.c, "target", next)
		if x != nil || y != nil || from != p.CurrentManifest || to != p.TargetManifest {
			return errConfiguration
		}
		h.plan = p
		fp, x := h.perform("alias-confirm-pointers", old, next, s.Fingerprint, dir)
		if x != nil || !hashRE.MatchString(fp) || fp == s.Fingerprint {
			return errConfiguration
		}
		s.Previous = &old
		s.Current = next
		s.ConfigPrevious = p.From
		s.Fingerprint = fp
		s.Prepared = nil
		s.Candidate = nil
		s.FastPrevious = nil
		if x = e.phase("commit", ""); x != nil {
			return x
		}
	}
	if s.Previous == nil || j.Expected != s.ConfigPrevious || j.Target != identity(s.Current) ||
		j.Expected != identity(*s.Previous) {
		return errConfiguration
	}
	if _, err := signedInput(e.c, "current", *s.Previous); err != nil {
		return err
	}
	if _, err := h.perform("configuration-committed", *s.Previous, s.Current, s.Fingerprint, dir); err != nil {
		if x := e.phase("recovery_required", "preserve_and_recover"); x != nil {
			return x
		}
		return err
	}
	return e.phase("succeeded", "")
}

func (e *engine) gatewayRecord(key string) (gatewayRecord, error) {
	var record gatewayRecord
	if !hashRE.MatchString(key) {
		return record, errConfiguration
	}
	raw, err := privateRead(filepath.Join(e.root, "gateway-"+key+".json"), 12<<20)
	if err != nil || hash(raw) != key || distinctJSON(raw) != nil || strict(raw, &record) != nil ||
		!record.Proof.valid() {
		return gatewayRecord{}, errConfiguration
	}
	return record, nil
}

func (e *engine) gatewayRecordStates(record gatewayRecord, key string) (pending, after []byte, err error) {
	if record.Previous == "" {
		return gatewayStates(record, key)
	}
	previous, err := e.gatewayRecord(record.Previous)
	if err != nil {
		return nil, nil, errConfiguration
	}
	return gatewayRotationStates(record, key, record.Previous, previous.Proof)
}

func (e *engine) storeGatewayRecord(key string, record gatewayRecord) error {
	data, err := json.Marshal(record)
	if err != nil || hash(data) != key {
		return errConfiguration
	}
	history := filepath.Join(e.root, "gateway-"+key+".json")
	saved, err := privateRead(history, 12<<20)
	if os.IsNotExist(err) {
		if err = atomicBytes(history, data, 0600); err != nil {
			return err
		}
		saved, err = privateRead(history, 12<<20)
	}
	if err != nil || hash(saved) != key || !bytes.Equal(saved, data) {
		return errConfiguration
	}
	return nil
}

func (e *engine) gatewayStateCAS(path string, before, after []byte) error {
	actual, err := privateRead(path, 8<<20)
	if err != nil || !bytes.Equal(before, actual) {
		return errConfiguration
	}
	return atomicBytes(path, after, 0600)
}

func (e *engine) acceptPendingGateway(op string, h host, before []byte, live state, resume bool) error {
	if op != "accept-configuration" || !hashRE.MatchString(live.GatewayPending) {
		return errConfiguration
	}
	key := live.GatewayPending
	record, err := e.gatewayRecord(key)
	if err != nil {
		return errConfiguration
	}
	pending, after, err := e.gatewayRecordStates(record, key)
	if err != nil || !bytes.Equal(before, pending) {
		return errConfiguration
	}
	h.gateway = &record.Proof
	hostOp := "gateway-accept"
	if record.Previous != "" {
		if live.GatewayAccepted != record.Previous {
			return errConfiguration
		}
		previous, x := e.gatewayRecord(record.Previous)
		if x != nil {
			return errConfiguration
		}
		h.gatewayPrevious = &previous.Proof
		h.gatewayResume = resume
		hostOp = "gateway-rotate-accept"
	} else if live.GatewayAccepted != "" {
		return errConfiguration
	}
	out, err := h.perform(hostOp, live.Current, live.Current, live.Fingerprint, "")
	var confirmed gatewayProof
	if err != nil || strict([]byte(out), &confirmed) != nil || confirmed != record.Proof {
		return errConfiguration
	}
	return e.gatewayStateCAS(filepath.Join(e.root, "state.json"), pending, after)
}

func (e *engine) registerGateway(op string, h host) error {
	if (op != "audit-configuration" && op != "accept-configuration") ||
		e.st.Prepared != nil || e.st.Candidate != nil || blocked(e.st.Job) {
		return errConfiguration
	}
	path := filepath.Join(e.root, "state.json")
	before, err := privateRead(path, 8<<20)
	if err != nil {
		return err
	}
	var live state
	if distinctJSON(before) != nil || strict(before, &live) != nil || !reflect.DeepEqual(live, e.st) {
		return errConfiguration
	}
	if live.GatewayPending != "" {
		return e.acceptPendingGateway(op, h, before, live, true)
	}
	if live.GatewayAccepted == "" {
		result, x := h.perform("gateway-audit", live.Current, live.Current, live.Fingerprint, "")
		var proof gatewayProof
		if x != nil || strict([]byte(result), &proof) != nil || !proof.valid() ||
			proof.BeforeFP != live.Fingerprint {
			return errConfiguration
		}
		if op == "audit-configuration" {
			fmt.Println(result)
			return nil
		}
		record := gatewayRecord{Before: before, Proof: proof}
		data, x := json.Marshal(record)
		if x != nil {
			return errConfiguration
		}
		key := hash(data)
		if x = e.storeGatewayRecord(key, record); x != nil {
			return x
		}
		pending, _, x := gatewayStates(record, key)
		if x != nil || e.gatewayStateCAS(path, before, pending) != nil {
			return errConfiguration
		}
		live.GatewayPending = key
		return e.acceptPendingGateway(op, h, pending, live, false)
	}

	previousKey := live.GatewayAccepted
	previous, err := e.gatewayRecord(previousKey)
	if err != nil {
		return errConfiguration
	}
	// The accepted ingress proof remains the authority for the host binding;
	// its fingerprint can predate a later signed application/configuration update.
	h.gateway = &previous.Proof
	result, err := h.perform("gateway-rotate-audit", live.Current, live.Current, live.Fingerprint, "")
	var proof gatewayProof
	if err != nil || strict([]byte(result), &proof) != nil || !proof.valid() ||
		proof.BeforeFP != live.Fingerprint || proof.Alias == previous.Proof.Alias {
		return errConfiguration
	}
	if op == "audit-configuration" {
		fmt.Println(result)
		return nil
	}
	record := gatewayRecord{Before: before, Proof: proof, Previous: previousKey}
	data, err := json.Marshal(record)
	if err != nil {
		return errConfiguration
	}
	key := hash(data)
	if err = e.storeGatewayRecord(key, record); err != nil {
		return err
	}
	pending, _, err := gatewayRotationStates(record, key, previousKey, previous.Proof)
	if err != nil || e.gatewayStateCAS(path, before, pending) != nil {
		return errConfiguration
	}
	live.GatewayPending = key
	return e.acceptPendingGateway(op, h, pending, live, false)
}
