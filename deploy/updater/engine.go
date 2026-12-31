package main

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"runtime"
	"strings"
	"sync"
	"time"
)

const stateRoot = "/var/lib/chat-reader-updater"
const publicRoot = "/var/lib/chat-reader-update-progress"
const etc = "/etc/chat-reader/updater"
const helper = "/usr/local/lib/chat-reader-updater/host.py"

type job struct {
	ID        string           `json:"id"`
	Action    string           `json:"action"`
	Phase     string           `json:"phase"`
	Reason    string           `json:"reason,omitempty"`
	Expected  string           `json:"expected"`
	Target    string           `json:"target"`
	Updated   int64            `json:"updated"`
	StartedMS int64            `json:"started_ms,omitempty"`
	PhaseMS   int64            `json:"phase_ms,omitempty"`
	Times     map[string]int64 `json:"timings_ms,omitempty"`
}

// Bound to the full signed manifest and immutable asset, the incumbent program and
// the enrolled host. Preparing a version never authorizes the subsequent restart.
type staged struct {
	Candidate                    candidate
	JobID                        string
	From, Fingerprint            string
	Expires, DownloadMS, ReadyMS int64
	Plan                         cutover    `json:",omitempty"`
	Configuration                *aliasPlan `json:",omitempty"`
}
type fastPair struct {
	StageID string
	Plan    cutover
}
type state struct {
	ConfigJobID     string `json:",omitempty"`
	GatewayPending  string `json:",omitempty"`
	GatewayAccepted string `json:",omitempty"`
	// Crossing these two layouts is not an image-only rollback.
	ConfigPrevious string `json:",omitempty"`
	Current        Release
	Previous       *Release
	Fingerprint    string
	Candidate      *candidate
	Prepared       *staged
	Job            *job
	Used           []string
	FastPrevious   *fastPair `json:",omitempty"`
	LastFullMS     int64     `json:",omitempty"`
}
type intent struct {
	Expected    string `json:"expected"`
	Target      string `json:"target"`
	ID          string `json:"id"`
	Preparation string `json:"preparation,omitempty"`
}
type grant struct {
	ID, Hash string
	Expires  int64
}
type view struct {
	Source       string   `json:"source"`
	Channel      string   `json:"channel"`
	Current      string   `json:"current"`
	Revision     string   `json:"revision"`
	Target       string   `json:"target,omitempty"`
	TargetID     string   `json:"target_id,omitempty"`
	Notes        string   `json:"notes,omitempty"`
	Previous     string   `json:"previous,omitempty"`
	PreviousID   string   `json:"previous_id,omitempty"`
	Blocked      string   `json:"blocked,omitempty"`
	Bytes        int64    `json:"archive_bytes,omitempty"`
	Prepared     bool     `json:"prepared,omitempty"`
	DownloadMS   int64    `json:"download_ms,omitempty"`
	ReadyMS      int64    `json:"ready_ms,omitempty"`
	Preparation  string   `json:"preparation,omitempty"`
	Plan         *cutover `json:"plan,omitempty"`
	RollbackPlan *cutover `json:"rollback_plan,omitempty"`
	LastFullMS   int64    `json:"last_full_ms,omitempty"`
	Job          *job     `json:"job,omitempty"`
}
type deployHost interface {
	perform(string, Release, Release, string, string) (string, error)
}
type originSource interface {
	check() (candidate, error)
	download(candidate, string) (os.FileInfo, error)
}
type engine struct {
	mu            sync.Mutex
	c             Config
	root, public  string
	st            state
	h             deployHost
	s             originSource
	launch        func(func())
	checkMu       sync.Mutex
	configuration *aliasPlan // local CLI only; immutable for this invocation
}

var idRE = regexp.MustCompile(`^[a-f0-9]{32}$`)

func hash(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }
func nonce() (string, error) {
	b := make([]byte, 32)
	_, e := rand.Read(b)
	return hex.EncodeToString(b), e
}
func atomic(path string, v any, mode os.FileMode) error {
	b, e := json.Marshal(v)
	if e != nil {
		return e
	}
	return atomicBytes(path, b, mode)
}
func atomicBytes(path string, b []byte, mode os.FileMode) error {
	dir := filepath.Dir(path)
	f, e := os.CreateTemp(dir, ".pending-")
	if e != nil {
		return e
	}
	name := f.Name()
	defer os.Remove(name)
	if e = f.Chmod(mode); e == nil {
		_, e = f.Write(b)
	}
	if e == nil {
		e = f.Sync()
	}
	ce := f.Close()
	if e != nil {
		return e
	}
	if ce != nil {
		return ce
	}
	if e = os.Rename(name, path); e != nil {
		return e
	}
	// The shipping daemon is Linux-only. Windows does not support fsync on a directory handle.
	if runtime.GOOS == "windows" {
		return nil
	}
	d, e := os.Open(dir)
	if e != nil {
		return e
	}
	defer d.Close()
	return d.Sync()
}
func readJSON(path string, v any) error {
	b, e := os.ReadFile(path)
	if e != nil {
		return e
	}
	return strict(b, v)
}
func active(j *job) bool {
	return j != nil && !contains([]string{"prepared", "succeeded", "refused", "restored", "recovery_required"}, j.Phase)
}
func blocked(j *job) bool { return active(j) || (j != nil && j.Phase == "recovery_required") }
func eligible(old, next Release) bool {
	return old.JobABI == next.JobABI && old.ABI == next.ABI && contains(next.From, old.Schema)
}

// V1 never downgrades a database; a tested same-schema/job/provider contract is required.
func reversible(old, next Release) bool {
	return old.Schema == next.Schema && old.ABI == next.ABI && old.JobABI == next.JobABI
}
func identity(r Release) string {
	if r.Version == "legacy" {
		return r.Revision
	}
	return r.ArchiveSHA
}
func (e *engine) save() error { return atomic(filepath.Join(e.root, "state.json"), e.st, 0600) }
func (e *engine) projection() error {
	if e.st.Job == nil {
		return nil
	}
	j := e.st.Job
	return atomic(filepath.Join(e.public, "progress.json"), j, 0640)
}

// The private state is authoritative. A stale result (e.g. a recovery that
// finished after the original refusal) can be repaired without invoking the host.
func (e *engine) result() error {
	j := e.st.Job
	if j == nil || active(j) {
		return nil
	}
	if !idRE.MatchString(j.ID) {
		return errors.New("invalid job id")
	}
	dir := filepath.Join(e.root, "jobs", j.ID)
	info, err := os.Lstat(dir)
	if os.IsNotExist(err) {
		return nil // admission can fail before the job directory exists
	}
	if err != nil || !info.IsDir() {
		return errors.New("invalid job directory")
	}
	path := filepath.Join(dir, "result.json")
	if info, err := os.Lstat(path); err == nil {
		var saved job
		if !info.Mode().IsRegular() || readJSON(path, &saved) != nil || saved.ID != j.ID || saved.StartedMS != j.StartedMS ||
			saved.Action != j.Action || saved.Expected != j.Expected || saved.Target != j.Target {
			return errors.New("unexpected job result")
		}
		if reflect.DeepEqual(&saved, j) {
			return nil
		}
	} else if !os.IsNotExist(err) {
		return err
	}
	return atomic(path, j, 0600)
}

func (e *engine) phase(p, reason string) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.phaseLocked(p, reason)
}
func (e *engine) phaseLocked(p, reason string) error {
	j := e.st.Job
	now := time.Now()
	if j.Times == nil {
		j.Times = map[string]int64{}
	}
	if j.PhaseMS != 0 {
		j.Times[j.Phase] += max(int64(0), now.UnixMilli()-j.PhaseMS)
	}
	j.Phase, j.Reason, j.Updated, j.PhaseMS = p, reason, now.Unix(), now.UnixMilli()
	if x := e.save(); x != nil {
		// Never present a volatile preparation or successful cutover as a
		// durable result. Keep the last checkpoint for restart reconciliation.
		switch p {
		case "prepared":
			e.st.Prepared = nil
			j.Phase, j.Reason = "refused", "job_storage"
		case "succeeded", "restored":
			j.Phase, j.Reason = "recovery_required", "preserve_and_recover"
		}
		if !active(j) {
			return errors.Join(x, e.projection())
		}
		return x
	}
	return errors.Join(e.result(), e.projection())
}
func (s *state) ready() bool {
	p := s.Prepared
	return p != nil && idRE.MatchString(p.JobID) && s.Candidate != nil && p.Expires > time.Now().Unix() && p.From == identity(s.Current) &&
		p.Fingerprint == s.Fingerprint && reflect.DeepEqual(*s.Candidate, p.Candidate) &&
		(p.Configuration != nil || matchesProgram(s.Current, p.Candidate.Release, p.Plan))
}
func (e *engine) view() view {
	e.mu.Lock()
	defer e.mu.Unlock()
	s := e.st
	v := view{Source: e.c.Repository, Channel: e.c.Channel, Current: s.Current.Version, Revision: identity(s.Current)}
	// Retain private recovery evidence, but don't advertise a usable receipt
	// or rollback pair when the host's current version is still uncertain.
	unresolved := s.Job != nil && s.Job.Phase == "recovery_required"
	if s.Job != nil {
		j := *s.Job
		j.Times = map[string]int64{}
		for k, v := range s.Job.Times {
			j.Times[k] = v
		}
		v.Job = &j
	}
	if s.Candidate != nil && newer(s.Candidate.Release.Version, s.Current.Version) {
		r := s.Candidate.Release
		v.Target = r.Version
		v.TargetID = identity(r)
		v.Notes = r.Notes
		v.Bytes = r.Bytes
		v.Prepared = !unresolved && s.ready()
		if e.configuration == nil && !qualifies(s.Current, r) {
			v.Blocked = "program_transition_required"
		}
		if v.Prepared {
			v.DownloadMS = s.Prepared.DownloadMS
			v.ReadyMS = s.Prepared.ReadyMS
			p := s.Prepared.Plan
			v.Plan = &p
			v.Preparation = s.Prepared.JobID
		}
		if !eligible(s.Current, r) {
			v.Blocked = "incompatible_release"
		}
	}
	if !unresolved && s.canRollBackProgram() {
		v.Previous = s.Previous.Version
		v.PreviousID = identity(*s.Previous)
		v.RollbackPlan = &s.FastPrevious.Plan
	}
	if s.Prepared != nil && s.Prepared.Configuration != nil {
		// A root-only plan has no web confirmation action or transferable plan.
		v.TargetID = ""
		v.PreviousID = ""
		v.Previous = ""
		v.Preparation = ""
		v.Plan = nil
		v.RollbackPlan = nil
	}
	v.LastFullMS = s.LastFullMS
	return v
}
func (e *engine) check() error {
	if !e.checkMu.TryLock() {
		return errors.New("busy")
	}
	defer e.checkMu.Unlock()
	e.mu.Lock()
	if blocked(e.st.Job) || (e.st.Prepared != nil && e.st.Prepared.Configuration != nil) {
		e.mu.Unlock()
		return errors.New("busy")
	}
	baseline := identity(e.st.Current)
	e.st.Candidate = nil
	err := e.save()
	e.mu.Unlock()
	if err != nil {
		return err
	}
	c, err := e.s.check()
	if err != nil {
		return err
	}
	e.mu.Lock()
	defer e.mu.Unlock()
	if blocked(e.st.Job) || baseline != identity(e.st.Current) {
		return errors.New("stale")
	}
	if c.Asset > 0 {
		e.st.Candidate = &c
	}
	return e.save()
}
func (e *engine) ticket(id string) (string, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if !idRE.MatchString(id) || (blocked(e.st.Job) && id != e.st.Job.ID) {
		return "", errors.New("busy")
	}
	t, x := nonce()
	if x != nil {
		return "", x
	}
	return t, atomic(filepath.Join(e.public, "ticket.json"), grant{id, hash([]byte(t)), time.Now().Add(90 * time.Minute).Unix()}, 0640)
}
func (e *engine) start(action string, i intent) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	s := &e.st
	if !e.configurationIntent(action, i) || !idRE.MatchString(i.ID) {
		return errors.New("invalid_request")
	}
	if j := s.Job; j != nil && j.ID == i.ID {
		if j.Action == action && j.Expected == i.Expected && j.Target == i.Target {
			return nil
		}
		return errors.New("stale")
	}
	if blocked(s.Job) || contains(s.Used, i.ID) || i.Expected != identity(s.Current) {
		return errors.New("stale")
	}
	var c candidate
	switch action {
	case "prepare", "apply":
		if s.Candidate == nil || !newer(s.Candidate.Release.Version, s.Current.Version) || !eligible(s.Current, s.Candidate.Release) {
			return errors.New("incompatible_release")
		}
		c = *s.Candidate
		ready := s.ready()
		if action == "apply" && !ready {
			return errors.New("preparation_required_or_already_ready")
		}
		if action == "prepare" && ready {
			return errors.New("preparation_required_or_already_ready")
		}
		if action == "apply" && ((i.Preparation != "" && i.Preparation != s.Prepared.JobID) ||
			(e.configuration == nil && (s.Prepared.Plan.Mode != "program" ||
				!qualifies(s.Current, c.Release) || i.Preparation != s.Prepared.JobID))) {
			return errors.New("stale_preparation")
		}
		if e.configuration == nil && !qualifies(s.Current, c.Release) {
			return errors.New("program_transition_required")
		}
	case "rollback":
		if s.Previous == nil || s.ConfigPrevious == identity(*s.Previous) || !reversible(s.Current, *s.Previous) {
			return errors.New("unsafe_rollback")
		}
		if e.configuration == nil && !s.canRollBackProgram() {
			return errors.New("program_rollback_unavailable")
		}
		c.Release = *s.Previous
	default:
		return errors.New("invalid_request")
	}
	if identity(c.Release) != i.Target || c.Release.Revision == s.Current.Revision {
		return errors.New("stale")
	}
	var g grant
	if readJSON(filepath.Join(e.public, "ticket.json"), &g) != nil || g.ID != i.ID || g.Expires <= time.Now().Unix() {
		return errors.New("monitor_required")
	}
	// Reserve the private directory before the first durable reference to this
	// command. Even a refusal or a crash must not publish into an older job.
	if err := os.Mkdir(filepath.Join(e.root, "jobs", i.ID), 0700); err != nil {
		return errors.New("job_storage")
	}
	now := time.Now()
	s.Job = &job{ID: i.ID, Action: action, Phase: "admission", Expected: i.Expected, Target: i.Target, Updated: now.Unix(), StartedMS: now.UnixMilli(), PhaseMS: now.UnixMilli()}
	s.ConfigJobID = ""
	if e.configuration != nil {
		s.ConfigJobID = i.ID
	}
	s.Used = append(s.Used, i.ID)
	if len(s.Used) > 128 {
		s.Used = s.Used[len(s.Used)-128:]
	}
	if x := e.save(); x != nil {
		e.phaseLocked("refused", "job_storage")
		return x
	}
	if x := e.projection(); x != nil {
		e.phaseLocked("refused", "job_storage")
		return x
	}
	old, fp := s.Current, s.Fingerprint
	preparedID := ""
	plan := cutover{Mode: "full", Reason: "no_pair_proof"}
	if action == "apply" {
		preparedID = s.Prepared.JobID
		if s.Prepared.Plan.Mode != "" {
			plan = s.Prepared.Plan
		}
	} else if action == "rollback" && s.FastPrevious != nil {
		preparedID = s.FastPrevious.StageID
		plan = s.FastPrevious.Plan
	}
	e.launch(func() { e.run(i.ID, old, c, fp, action, preparedID, plan) })
	return nil
}

var errSpace = errors.New("insufficient_space")
var errPublicProbe = errors.New("public_probe_failed")

func refusalReason(err error, fallback string) string {
	switch {
	case errors.Is(err, errSpace):
		return "insufficient_space"
	case errors.Is(err, errPublicProbe):
		return "public_probe_failed"
	default:
		return fallback
	}
}

func (e *engine) run(id string, old Release, c candidate, fp, action, preparedID string, plan cutover) {
	next := c.Release
	dir := filepath.Join(e.root, "jobs", id)
	call := func(op string) error { _, x := e.h.perform(op, old, next, fp, dir); return x }
	if action == "prepare" {
		if err := call("admit"); err != nil {
			e.phase("refused", refusalReason(err, "configuration_or_runtime"))
			return
		}
		fresh, x := e.checkForPlan()
		if x != nil || !reflect.DeepEqual(fresh, c) {
			e.phase("refused", "source_changed")
			return
		}
		if e.configuration != nil {
			plan = cutover{Mode: "full", Reason: "configuration_change"}
		} else if qualifies(old, next) {
			reply, err := e.h.perform("classify-program", old, next, fp, dir)
			if err != nil || strict([]byte(reply), &plan) != nil ||
				!(plan.Mode == "program" && reflect.DeepEqual(plan.Roles, next.Transition.Roles)) {
				e.phase("refused", refusalReason(err, "program_profile_or_state"))
				return
			}
		} else {
			e.phase("refused", "program_transition_required")
			return
		}
		if atomic(filepath.Join(dir, "plan.json"), plan, 0600) != nil {
			e.phase("refused", "job_storage")
			return
		}
		if err := call("space"); err != nil {
			e.phase("refused", refusalReason(err, "configuration_or_runtime"))
			return
		}
		if e.phase("downloading", "") != nil {
			e.phase("refused", "job_storage")
			return
		}
		path := filepath.Join(dir, archiveName)
		owned, err := e.s.download(c, path)
		if err != nil {
			e.phase("refused", "download_verification")
			return
		}
		if e.phase("staging", "") != nil {
			releaseTransfer(path, owned)
			e.phase("refused", "job_storage")
			return
		}
		err = call("stage")
		if err == nil && e.configuration != nil {
			err = call("alias-stage")
		}
		// No later step reads the transport. Keep the verified images,
		// rollback references and receipts, including after failed staging.
		cleanup := releaseTransfer(path, owned)
		if err != nil {
			e.phase("refused", refusalReason(err, "capacity_or_images"))
			return
		}
		if cleanup != nil {
			e.phase("refused", "job_storage")
			return
		}
		e.mu.Lock()
		e.st.Prepared = &staged{Configuration: e.configuration, Candidate: c, JobID: id, From: identity(old), Fingerprint: fp, Expires: time.Now().Add(30 * time.Minute).Unix(), DownloadMS: e.st.Job.Times["downloading"], ReadyMS: time.Now().UnixMilli() - e.st.Job.StartedMS, Plan: plan}
		e.phaseLocked("prepared", "")
		e.mu.Unlock()
		return
	}
	// No remote reads, image loading, or compilation on the restart path. Recheck
	// actual retained image identities and current disk headroom before fencing.
	if (action == "apply" || plan.Mode == "program") && (!idRE.MatchString(preparedID) || atomicBytes(filepath.Join(dir, "staging-job"), []byte(preparedID), 0600) != nil) {
		e.phase("refused", "job_storage")
		return
	}
	if e.configuration == nil && plan.Mode != "program" {
		e.phase("refused", "program_transition_required")
		return
	}
	if plan.Mode == "program" {
		if action == "apply" {
			if !matchesProgram(old, next, plan) {
				e.phase("refused", "source_changed")
				return
			}
			next = programLayout(old, next, plan.Roles)
		} else if !installedProgramPair(old, next, plan) {
			e.phase("refused", "source_changed")
			return
		}
		e.program(dir, old, next, fp, preparedID, plan, action)
		return
	}
	if err := call("restart-preflight"); err != nil || (e.configuration != nil && call("alias-preflight") != nil) {
		e.phase("refused", refusalReason(err, "capacity_or_images"))
		return
	}
	newFP := fp
	for _, p := range []string{"fencing", "draining", "backup", "migration", "switching", "health", "commit"} {
		if e.phase(p, "") != nil {
			return
		}
		op := p
		if e.configuration != nil {
			switch p {
			case "switching", "health", "commit":
				op = "alias-" + p
			case "migration":
				op = "alias-configure" // same-schema only: no migration command
			}
		}
		reply, err := e.h.perform(op, old, next, fp, dir)
		if op == "alias-commit" && err == nil {
			if hashRE.MatchString(reply) && reply != fp {
				newFP = reply
			} else {
				err = errConfiguration
			}
		}
		if err != nil {
			if e.configuration == nil && p != "commit" && call("restore-old") == nil {
				e.phase("restored", "old_version_verified")
				return
			}
			e.phase("recovery_required", "preserve_and_recover")
			return
		}
	}
	e.mu.Lock()
	e.st.Previous = &old
	e.st.FastPrevious = nil
	e.st.Current = next
	e.st.Fingerprint = newFP
	if e.configuration != nil {
		e.st.ConfigPrevious = identity(old)
	}
	e.st.Candidate = nil
	e.st.Prepared = nil
	err := e.save()
	e.mu.Unlock()
	if err != nil {
		return
	}
	finalOp := "unfence"
	if e.configuration != nil {
		finalOp = "configuration-committed"
	}
	if _, err = e.h.perform(finalOp, old, next, newFP, dir); err != nil {
		e.phase("recovery_required", "preserve_and_recover")
		return
	}
	e.mu.Lock()
	e.st.LastFullMS = time.Now().UnixMilli() - e.st.Job.StartedMS
	e.mu.Unlock()
	e.phase("succeeded", "")
}

// A crash never reruns a migration or guesses which pointer reached disk.
func (e *engine) reconcile() error {
	j := e.st.Job
	if !active(j) {
		return errors.Join(e.result(), e.projection())
	}
	if contains([]string{"admission", "downloading", "staging"}, j.Phase) {
		return e.phase("refused", "interrupted_before_maintenance")
	}
	dir := filepath.Join(e.root, "jobs", j.ID)
	if strings.HasPrefix(j.Phase, "program-") {
		return e.reconcileProgram(dir)
	}
	if j.Phase == "commit" && identity(e.st.Current) == j.Target {
		op, old := "reconcile-committed", e.st.Current
		if e.st.ConfigPrevious == j.Expected && e.st.Previous != nil && identity(*e.st.Previous) == j.Expected {
			op, old = "configuration-committed", *e.st.Previous
		}
		if _, x := e.h.perform(op, old, e.st.Current, e.st.Fingerprint, dir); x == nil {
			return e.phase("succeeded", "")
		}
	}
	if e.st.Prepared != nil && e.st.Prepared.Configuration != nil {
		// Do not guess which role, Compose seal or pointer reached disk.
		return e.phase("recovery_required", "preserve_and_recover")
	}
	if j.Phase != "commit" {
		old := e.st.Current
		var next *Release
		if j.Action == "apply" && e.st.Candidate != nil {
			next = &e.st.Candidate.Release
		} else if j.Action == "rollback" {
			next = e.st.Previous
		}
		if next != nil && identity(*next) == j.Target {
			if _, x := e.h.perform("restore-old", old, *next, e.st.Fingerprint, dir); x == nil {
				return e.phase("restored", "old_version_verified")
			}
		}
	}
	return e.phase("recovery_required", "preserve_and_recover")
}
