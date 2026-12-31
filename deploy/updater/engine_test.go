package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func testRelease(v, ch string) Release {
	id := "sha256:" + strings.Repeat(ch, 64)
	im := Image{Config: id, EngineIDs: []string{id}, Digest: id, RootFS: []string{id}}
	return Release{Format: 1, Version: v, Repository: "fixture/archive", RepoID: 12, Revision: strings.Repeat(ch, 40), Notes: "Synthetic", BuiltAt: "2026-11-18T00:00:00Z", Run: 1, Attempt: 1, Artifact: 2, ArtifactDigest: id, ArchiveSHA: strings.Repeat(ch, 64), Bytes: 3, Schema: "20261117_0062", From: []string{"20261117_0062"}, ABI: "local-assets-v1", JobABI: "reader-jobs-v1", MinUpdater: 1, Images: map[string]Image{"api": im, "web": im}}
}
func TestSignature(t *testing.T) {
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	r := testRelease("v2.0.0", "a")
	c := Config{Repository: r.Repository, RepoID: r.RepoID, PublicKey: base64.StdEncoding.EncodeToString(pub)}
	verify := func(r Release, bad bool) error {
		raw, _ := json.Marshal(r)
		sig := base64.StdEncoding.EncodeToString(ed25519.Sign(priv, raw))
		if bad {
			raw = append(raw, ' ')
		}
		_, e := verified(c, "v2.0.0", raw, []byte(sig))
		return e
	}
	if verify(r, false) != nil || verify(r, true) == nil {
		t.Fatal("signature")
	}
	for _, mut := range []func(*Release){func(r *Release) { r.RepoID++ }, func(r *Release) { r.Repository = "fork/archive" }, func(r *Release) { r.MinUpdater++ }, func(r *Release) { r.ABI = "unknown" }, func(r *Release) { r.Images["api"] = Image{} }, func(r *Release) { r.From = nil }, func(r *Release) { r.Version = "v2.0.0-rc.1" }} {
		v := testRelease("v2.0.0", "a")
		mut(&v)
		if verify(v, false) == nil {
			t.Fatal("admitted incompatible manifest")
		}
	}
	if !newer("v2.10.0", "v2.2.0") || !newer("v2.0.0", "v2.0.0-rc.12") || newer("v2.0.0-rc.1", "v2.0.0") {
		t.Fatal("semver order")
	}
}

type fakeHost struct {
	fail    string
	cause   error
	called  []string
	restore bool
}

func (h *fakeHost) perform(op string, _, _ Release, _, _ string) (string, error) {
	h.called = append(h.called, op)
	if op == h.fail && h.cause != nil {
		return "", h.cause
	}
	if op == h.fail || (op == "restore-old" && !h.restore) {
		return "", errors.New("not verified")
	}
	return "", nil
}

type fakeSource struct {
	c   candidate
	bad bool
}

func (s fakeSource) check() (candidate, error) { return s.c, nil }
func (s fakeSource) download(_ candidate, path string) (os.FileInfo, error) {
	if s.bad {
		return nil, errors.New("broken transfer")
	}
	f, err := os.OpenFile(path, os.O_EXCL|os.O_CREATE|os.O_WRONLY, 0600)
	if err != nil {
		return nil, err
	}
	_, err = f.Write([]byte("abc"))
	owned, statErr := f.Stat()
	return owned, errors.Join(err, statErr, f.Close())
}
func fixture(t *testing.T) (*engine, *fakeHost, func()) {
	t.Helper()
	old := testRelease("v1.0.0", "a")
	c := candidate{testRelease("v1.1.0", "b"), 123}
	h := new(fakeHost)
	root := t.TempDir()
	if os.Mkdir(filepath.Join(root, "jobs"), 0700) != nil {
		t.Fatal("temp")
	}
	var async func()
	e := &engine{root: root, public: t.TempDir(), st: state{Current: old, Candidate: &c}, s: fakeSource{c, false}, h: h, launch: func(fn func()) { async = fn }}
	return e, h, func() { async() }
}
func accepted(t *testing.T, e *engine, action string, target Release, id string) intent {
	t.Helper()
	i := intent{ID: strings.Repeat(id, 32), Expected: identity(e.st.Current), Target: identity(target)}
	if _, x := e.ticket(i.ID); x != nil {
		t.Fatal(x)
	}
	if x := e.start(action, i); x != nil {
		t.Fatal(x)
	}
	return i
}
func TestWebUpdateRejectsUnsignedOrFullFallback(t *testing.T) {
	e, h, _ := fixture(t)
	target := e.st.Candidate.Release
	if err := e.start("prepare", intent{ID: strings.Repeat("a", 32), Expected: identity(e.st.Current), Target: identity(target)}); err == nil {
		t.Fatal("web prepare accepted an unsigned transition")
	}
	if len(h.called) != 0 {
		t.Fatal("host touched before signed transition admission", h.called)
	}
	previous := target
	e.st.Previous = &previous
	if err := e.start("rollback", intent{ID: strings.Repeat("b", 32), Expected: identity(e.st.Current), Target: identity(previous)}); err == nil {
		t.Fatal("web rollback accepted a release without an exact program rollback plan")
	}
	if len(h.called) != 0 {
		t.Fatal("unsafe rollback reached host", h.called)
	}
}
func TestRefusalsAndCrash(t *testing.T) {
	e, _, run := fixture(t)
	h := &programHost{}
	e.h = h
	target := e.st.Candidate.Release
	target.Transition = pair(e.st.Current, target)
	e.st.Candidate.Release = target
	e.s = fakeSource{*e.st.Candidate, false}
	_, _ = e.ticket(strings.Repeat("a", 32))
	if e.start("apply", intent{ID: strings.Repeat("a", 32), Expected: "stale", Target: identity(target)}) == nil {
		t.Fatal("stale")
	}
	e.s = fakeSource{*e.st.Candidate, true}
	accepted(t, e, "prepare", target, "a")
	run()
	if e.st.Job.Phase != "refused" || contains(h.calls, "fencing") {
		t.Fatal("bad download")
	}
	target = testRelease(target.Version, "d")
	target.Schema = "20261118_0063"
	e.st.Previous = &target
	if e.start("rollback", intent{ID: strings.Repeat("f", 32), Expected: identity(e.st.Current), Target: identity(target)}) == nil {
		t.Fatal("cross-schema rollback")
	}
	e.st.Job.Phase = "migration"
	h.calls = nil
	h.fail = "restore-old"
	if e.reconcile() != nil || e.st.Job.Phase != "recovery_required" || contains(h.calls, "migration") {
		t.Fatal("blind migration replay")
	}
}
func TestPreparedIdentityAndLocalRestart(t *testing.T) {
	e, _, run := fixture(t)
	h := &programHost{}
	e.h = h
	r := e.st.Candidate.Release
	r.Transition = pair(e.st.Current, r)
	e.st.Candidate.Release = r
	e.s = fakeSource{*e.st.Candidate, false}
	id := strings.Repeat("d", 32)
	e.ticket(id)
	i := intent{ID: id, Expected: identity(e.st.Current), Target: identity(r)}
	if e.start("apply", i) == nil {
		t.Fatal("unprepared restart")
	}
	accepted(t, e, "prepare", r, "a")
	run()
	e.s = fakeSource{} // No network access needed once staged.
	exp := e.st.Prepared.Expires
	e.st.Prepared.Expires = 1
	if e.start("apply", i) == nil {
		t.Fatal("expired staging")
	}
	e.st.Prepared.Expires = exp
	e.st.Candidate.Asset++
	if e.start("apply", i) == nil {
		t.Fatal("retargeted staging")
	}
	e.st.Candidate.Asset--
	id = strings.Repeat("d", 32)
	i = intent{ID: id, Expected: identity(e.st.Current), Target: identity(r), Preparation: e.st.Prepared.JobID}
	if _, err := e.ticket(i.ID); err != nil || e.start("apply", i) != nil {
		t.Fatal("failed to admit exact program preparation")
	}
	run()
	if e.st.Job.Phase != "succeeded" || !contains(h.calls, "program-preflight") ||
		contains(h.calls, "restart-preflight") || contains(h.calls, "backup") || contains(h.calls, "migration") {
		t.Fatal("local confirmed cutover")
	}
}
func TestSpecificRefusalBeforeMaintenance(t *testing.T) {
	for _, tc := range []struct {
		op, reason string
	}{
		{"admit", "configuration_or_runtime"},
		{"classify-program", "program_profile_or_state"},
	} {
		t.Run(tc.op+"/"+tc.reason, func(t *testing.T) {
			e, _, run := fixture(t)
			h := &programHost{fail: tc.op}
			e.h = h
			target := e.st.Candidate.Release
			target.Transition = pair(e.st.Current, target)
			e.st.Candidate.Release = target
			e.s = fakeSource{*e.st.Candidate, false}
			accepted(t, e, "prepare", target, "a")
			run()
			if e.st.Job.Phase != "refused" || e.st.Job.Reason != tc.reason ||
				contains(h.calls, "fencing") || contains(h.calls, "backup") || contains(h.calls, "migration") {
				t.Fatal(e.st.Job.Phase, e.st.Job.Reason, h.calls)
			}
		})
	}
}

func TestMonitor(t *testing.T) {
	e, _, _ := fixture(t)
	id := strings.Repeat("a", 32)
	token, x := e.ticket(id)
	if x != nil {
		t.Fatal(x)
	}
	status := monitorPath + "status"
	read := func(method, path, val string, code int) string {
		t.Helper()
		w := httptest.NewRecorder()
		r := httptest.NewRequest(method, path, nil)
		r.AddCookie(&http.Cookie{Name: cookieName, Value: val})
		progress(e.public)(w, r)
		body := w.Body.String()
		if w.Code != code || strings.Contains(body, token) || strings.Contains(body, id) || w.Header().Get("Cache-Control") != "private, no-store" {
			t.Fatal(method, w.Code)
		}
		if code == 200 && w.Header().Get("Content-Type") != "application/json" {
			t.Fatal("not JSON")
		}
		return body
	}
	read("GET", status, token, 404)
	e.st.Job = &job{ID: strings.Repeat("b", 32), Phase: "succeeded", Updated: 42}
	if e.projection() != nil {
		t.Fatal("projection")
	}
	read("GET", status, token, 404)
	e.st.Job.ID = id
	if e.projection() != nil {
		t.Fatal("projection")
	}
	for _, tc := range []struct{ method, path, val string }{
		{"GET", monitorPath, token}, {"POST", monitorPath, token}, {"GET", monitorPath + "?token=" + token, token},
		{"GET", monitorPath, ""}, {"GET", status, "wrong"}, {"GET", status, ""}, {"POST", status, token},
		{"GET", status + "?token=" + token, token}, {"GET", "/apply", token},
	} {
		read(tc.method, tc.path, tc.val, 404)
	}
	var data map[string]any
	if json.Unmarshal([]byte(read("GET", status, token, 200)), &data) != nil || data["phase"] != "succeeded" || data["job_hash"] != hash([]byte(id)) || len(data) != 5 {
		t.Fatal("unsafe or unbound projection")
	}
	read("HEAD", status, token, 200)
	e.st.Job.Phase = "unknown"
	if e.projection() != nil {
		t.Fatal("projection")
	}
	read("GET", status, token, 503)
	if atomic(filepath.Join(e.public, "ticket.json"), grant{id, hash([]byte(token)), time.Now().Unix() - 1}, 0600) != nil {
		t.Fatal("expiry")
	}
	read("GET", status, token, 404)
}
func TestDownloadIntegrity(t *testing.T) {
	r := testRelease("v1.0.0", "a")
	r.ArchiveSHA = hash([]byte("abc"))
	for _, body := range []string{"abc", "abcd", "ab", "xyz"} {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
			if req.URL.Path != "/repos/fixture/archive/releases/assets/9" || req.Header.Get("Authorization") != "Bearer test-read-only" {
				t.Error("source binding")
			}
			w.Write([]byte(body))
		}))
		s := newSource(Config{RepoID: 12, Repository: "fixture/archive"}, "test-read-only")
		s.base = srv.URL
		path := filepath.Join(t.TempDir(), "archive")
		_, err := s.download(candidate{r, 9}, path)
		srv.Close()
		if (err == nil) != (body == "abc") {
			t.Fatal("size/digest not enforced")
		}
		if err != nil {
			if _, statErr := os.Lstat(path); !os.IsNotExist(statErr) {
				t.Error("failed transfer retained bytes", len(body))
			}
		} else if data, readErr := os.ReadFile(path); readErr != nil || string(data) != body {
			t.Fatal("verified archive missing before staging")
		}
	}
}

func TestDownloadCollisionPreservesExistingFile(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte("abc")) }))
	defer srv.Close()
	src := newSource(Config{RepoID: 12, Repository: "fixture/archive"}, "test-read-only")
	src.base = srv.URL
	path := filepath.Join(t.TempDir(), archiveName)
	if err := os.WriteFile(path, []byte("original"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := src.download(candidate{testRelease("v1.0.0", "a"), 9}, path); err == nil {
		t.Fatal("expected exclusive creation")
	}
	if data, err := os.ReadFile(path); err != nil || string(data) != "original" {
		t.Fatal("removed or overwrote an unrelated file")
	}
}

type stagingHost struct {
	programHost
	stage func(string) error
}

func (h *stagingHost) perform(op string, old, next Release, fp, dir string) (string, error) {
	reply, err := h.programHost.perform(op, old, next, fp, dir)
	if op == "stage" && err == nil {
		return "", h.stage(dir)
	}
	return reply, err
}

func TestPrepareReclaimsOnlyTheOriginalTransferAfterStage(t *testing.T) {
	for _, kind := range []string{"ok", "space", "load", "replaced", "directory"} {
		t.Run(kind, func(t *testing.T) {
			e, _, run := fixture(t)
			c := *e.st.Candidate
			c.Release.Transition = pair(e.st.Current, c.Release)
			e.st.Candidate, e.s = &c, fakeSource{c, false}
			h := &stagingHost{}
			e.h = h
			h.stage = func(dir string) error {
				path := filepath.Join(dir, archiveName)
				if obj, err := os.Stat(path); err != nil || obj.Size() != c.Release.Bytes {
					t.Fatal("archive missing while staging")
				}
				if err := os.WriteFile(filepath.Join(dir, "incumbent"), []byte("keep"), 0600); err != nil {
					t.Fatal(err)
				}
				switch kind {
				case "space":
					return errSpace
				case "load":
					return errors.New("image rejected")
				case "replaced", "directory":
					if err := os.Rename(path, path+".elsewhere"); err != nil {
						t.Fatal(err)
					}
					if kind == "directory" {
						return os.Mkdir(path, 0700)
					}
					return os.WriteFile(path, []byte("new"), 0600)
				}
				return nil
			}
			i := accepted(t, e, "prepare", c.Release, "a")
			run()
			dir := filepath.Join(e.root, "jobs", i.ID)
			path := filepath.Join(dir, archiveName)
			if v, err := os.ReadFile(filepath.Join(dir, "incumbent")); err != nil || string(v) != "keep" {
				t.Fatal("lost receipt")
			}
			expected := map[string]string{"ok": "", "load": "capacity_or_images", "space": "insufficient_space",
				"replaced": "job_storage", "directory": "job_storage"}[kind]
			if e.st.Job.Reason != expected || (e.st.Job.Phase == "prepared") != (kind == "ok") ||
				!reflect.DeepEqual(h.calls, []string{"admit", "classify-program", "space", "stage"}) {
				t.Fatal(e.st.Job, h.calls)
			}
			switch kind {
			case "replaced":
				if data, err := os.ReadFile(path); err != nil || string(data) != "new" {
					t.Fatal("removed replacement")
				}
			case "directory":
				if info, err := os.Lstat(path); err != nil || !info.IsDir() {
					t.Fatal("removed directory")
				}
			default:
				if _, err := os.Lstat(path); !os.IsNotExist(err) {
					t.Fatal("transport spool retained")
				}
			}
		})
	}
}
