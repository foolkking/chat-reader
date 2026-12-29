package main

import (
	"bytes"
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

type host struct {
	// Only the local root CLI constructs this envelope. No HTTP argument,
	// environment variable or on-disk pending plan selects these capabilities.
	lock            *os.File
	gateway         *gatewayProof
	gatewayPrevious *gatewayProof
	gatewayResume   bool
	plan            *aliasPlan
}

func (h host) perform(op string, old, next Release, fp, dir string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Hour)
	defer cancel()
	payload := map[string]any{"old": old, "next": next, "fingerprint": fp, "directory": dir}
	if h.gateway != nil {
		payload["gateway"] = h.gateway
	}
	if h.gatewayPrevious != nil {
		payload["gateway_previous"] = h.gatewayPrevious
	}
	if h.gatewayResume {
		payload["gateway_resume"] = true
	}
	if h.plan != nil {
		payload["configuration"] = h.plan
	}
	if h.lock != nil {
		payload["inherited_adapter_lock"] = true
	}
	data, err := json.Marshal(payload)
	if err != nil {
		return "", err
	}
	cmd := exec.CommandContext(ctx, "/usr/bin/python3", "-I", helper, op)
	cmd.Env = []string{"PATH=/usr/sbin:/usr/bin:/sbin:/bin", "LANG=C", "HOME=/root"}
	if h.lock != nil {
		cmd.ExtraFiles = []*os.File{h.lock}
		cmd.Stderr = os.Stderr
	}
	cmd.Stdin = bytes.NewReader(data)
	var buf bytes.Buffer
	cmd.Stdout = &buf
	if err := cmd.Run(); err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			switch exit.ExitCode() {
			case 73:
				return "", errSpace
			case 74:
				return "", errPublicProbe
			}
		}
		return "", errors.New("host_check_failed")
	}
	return strings.TrimSpace(buf.String()), nil
}

const cookieName = "cr_update_monitor"
const monitorPath = "/__updates/"

func jsonOut(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "private, no-store")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(v)
}
func (e *engine) commands(w http.ResponseWriter, r *http.Request) {
	if r.URL.RawQuery != "" {
		http.NotFound(w, r)
		return
	}
	if r.Method == "GET" && r.URL.Path == "/state" {
		jsonOut(w, 200, e.view())
		return
	}
	if r.Method != "POST" {
		http.NotFound(w, r)
		return
	}
	b, x := io.ReadAll(http.MaxBytesReader(w, r.Body, 1024))
	if x != nil {
		jsonOut(w, 400, "invalid_request")
		return
	}
	switch r.URL.Path {
	case "/check":
		if strings.TrimSpace(string(b)) != "{}" {
			jsonOut(w, 400, "invalid_request")
			return
		}
		if e.check() != nil {
			jsonOut(w, 409, "check_failed")
			return
		}
		jsonOut(w, 200, e.view())
	case "/ticket":
		var q struct {
			ID string `json:"id"`
		}
		if strict(b, &q) != nil {
			jsonOut(w, 400, "invalid_request")
			return
		}
		t, x := e.ticket(q.ID)
		if x != nil {
			jsonOut(w, 409, "busy")
			return
		}
		jsonOut(w, 200, map[string]string{"ticket": t})
	case "/prepare", "/apply", "/rollback":
		var i intent
		if strict(b, &i) != nil {
			jsonOut(w, 400, "invalid_request")
			return
		}
		if x = e.start(r.URL.Path[1:], i); x != nil {
			jsonOut(w, 409, "stale_or_incompatible")
			return
		}
		jsonOut(w, 202, e.view())
	default:
		http.NotFound(w, r)
	}
}

// Only the ticket-scoped JSON projection stays reachable during maintenance.
// All user-facing text, including refusal and recovery guidance, lives in the panel.
func knownPhase(phase string) bool {
	switch phase {
	case "admission", "downloading", "staging", "prepared", "fencing", "draining", "backup", "migration",
		"switching", "health", "commit", "program-switch", "program-health", "program-commit",
		"succeeded", "restored", "refused", "recovery_required":
		return true
	}
	return false
}

func progress(dir string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Set("Referrer-Policy", "no-referrer")
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
		if (r.Method != "GET" && r.Method != "HEAD") || r.URL.RawQuery != "" || r.URL.Path != monitorPath+"status" {
			http.NotFound(w, r)
			return
		}
		c, err := r.Cookie(cookieName)
		var g grant
		if err != nil || !hashRE.MatchString(c.Value) || readJSON(filepath.Join(dir, "ticket.json"), &g) != nil || g.Expires <= time.Now().Unix() || subtle.ConstantTimeCompare([]byte(hash([]byte(c.Value))), []byte(g.Hash)) != 1 {
			http.NotFound(w, r)
			return
		}
		var j job
		if readJSON(filepath.Join(dir, "progress.json"), &j) != nil || j.ID != g.ID {
			// A ticket can arrive before the command. Do not report fictitious
			// admission, or leak timing data from the preceding task.
			http.NotFound(w, r)
			return
		}
		if !knownPhase(j.Phase) {
			http.Error(w, "Unavailable", 503)
			return
		}
		jsonOut(w, 200, map[string]any{
			"job_hash": hash([]byte(j.ID)), "phase": j.Phase, "reason": j.Reason,
			"updated": j.Updated, "timings_ms": j.Times,
		})
	}
}
func serve(sock string, gid, uid int, h http.Handler) error {
	if i, e := os.Lstat(sock); e == nil {
		if i.Mode()&os.ModeSocket == 0 {
			return errors.New("invalid socket path")
		}
		if e = os.Remove(sock); e != nil {
			return e
		}
	}
	l, e := net.Listen("unix", sock)
	if e != nil {
		return e
	}
	defer l.Close()
	if gid >= 0 {
		if e = os.Chown(sock, -1, gid); e != nil {
			return e
		}
	}
	if e = os.Chmod(sock, 0660); e != nil {
		return e
	}
	return (&http.Server{Handler: h, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 15 * time.Second, WriteTimeout: 90 * time.Second, IdleTimeout: 15 * time.Second, MaxHeaderBytes: 4096}).Serve(permitted(l, uid))
}
func run() error {
	if runtime.GOOS != "linux" || runtime.GOARCH != "amd64" || len(os.Args) != 2 {
		return errors.New("usage: updater enroll | control | progress | <configuration-command>")
	}
	if os.Args[1] == "progress" {
		return serve("/run/chat-reader-update-status/status.sock", -1, -1, progress(publicRoot))
	}
	c := Config{Channel: "stable"}
	if readJSON(etc+"/source.json", &c) != nil || !c.valid() {
		return errors.New("invalid source configuration")
	}
	unlock, err := lockHost()
	if err != nil {
		return err
	}
	defer unlock()
	token, err := os.ReadFile(etc + "/release-read-token")
	if err != nil && !os.IsNotExist(err) {
		return errors.New("credential unreadable")
	}
	e := &engine{c: c, root: stateRoot, public: publicRoot, h: host{}, s: newSource(c, strings.TrimSpace(string(token))), launch: func(f func()) { go f() }}
	if os.Args[1] == "enroll" {
		if _, x := os.Lstat(stateRoot + "/state.json"); !os.IsNotExist(x) {
			return errors.New("already enrolled or unreadable")
		}
		var old Release
		if raw, x := os.ReadFile(etc + "/installed-update-v1.json"); x == nil {
			sig, x := os.ReadFile(etc + "/installed-update-v1.json.sig")
			if x != nil || strict(raw, &old) != nil {
				return errors.New("invalid signed baseline")
			}
			old, x = verified(c, old.Version, raw, sig)
			if x != nil {
				return x
			}
		} else if !os.IsNotExist(x) || readJSON(etc+"/baseline.json", &old) != nil || !shaRE.MatchString(old.Revision) || !schemaRE.MatchString(old.Schema) || old.Repository != c.Repository || old.RepoID != c.RepoID || old.Version != "legacy" || old.ABI != "local-assets-v1" || old.JobABI != "reader-jobs-v1" {
			return errors.New("invalid baseline")
		}
		fp, x := e.h.perform("enroll", old, old, "", "")
		if x != nil || !hashRE.MatchString(fp) {
			return errors.New("running instance does not match trusted baseline")
		}
		e.st.Current = old
		e.st.Fingerprint = fp
		return e.save()
	}
	registration := os.Args[1] == "audit-registration" || os.Args[1] == "accept-registration"
	if !registration && !configCommand(os.Args[1]) && os.Args[1] != "control" && os.Args[1] != "audit-hardening" && os.Args[1] != "enroll-hardening" && os.Args[1] != "refresh-recovery" {
		return errors.New("unknown command")
	}
	if err = readJSON(stateRoot+"/state.json", &e.st); err != nil {
		return errors.New("enroll verified current instance first")
	}
	if e.st.Current.Repository != c.Repository || e.st.Current.RepoID != c.RepoID {
		return errors.New("enrolled source changed")
	}
	if registration {
		return e.registrationCommand(os.Args[1] == "audit-registration")
	}
	if configCommand(os.Args[1]) {
		return e.configurationCommand(os.Args[1])
	}
	if e.st.GatewayPending != "" {
		return errConfiguration
	}
	if os.Args[1] != "control" {
		if (e.st.Prepared != nil && e.st.Prepared.Configuration != nil) || blocked(e.st.Job) {
			return errors.New("unresolved update")
		}
		fp, x := e.h.perform(os.Args[1], e.st.Current, e.st.Current, e.st.Fingerprint, "")
		if x != nil {
			return x
		}
		if os.Args[1] == "enroll-hardening" || os.Args[1] == "refresh-recovery" {
			if !hashRE.MatchString(fp) {
				return errors.New("invalid enrollment")
			}
			e.st.Fingerprint = fp
			e.st.Prepared = nil
			e.st.Candidate = nil
			return e.save()
		}
		return nil
	}
	if active(e.st.Job) && e.st.ConfigJobID == e.st.Job.ID {
		// A killed CLI may have left a Python adapter finishing a bounded
		// operation. Never finalize its journal while it still owns this lock.
		lock, x := lockAdapter()
		if x != nil {
			return x
		}
		e.h = host{lock: lock}
		err = e.reconcile()
		e.h = host{}
		lock.Close()
	} else {
		err = e.reconcile()
	}
	if err != nil {
		return err
	}
	return serve("/run/chat-reader-updater/control.sock", c.CommandGID, c.CommandUID, http.HandlerFunc(e.commands))
}
func main() {
	if run() != nil {
		fmt.Fprintln(os.Stderr, "Updater unavailable: verify enrollment, permissions, configuration and local journal.")
		os.Exit(1)
	}
}
