package main

import (
	"bytes"
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

func TestManualRegistrationPreservesTrustWithoutInventingProgramRollback(t *testing.T) {
	a, b := testRelease("v0.1.84", "a"), testRelease("v0.1.83", "b")
	old := testRelease("v0.1.51", "c")
	old.Schema = "20261208_0071"
	s := state{Current: old, Fingerprint: hash([]byte("host")), GatewayAccepted: hash([]byte("alias")),
		Job: &job{Phase: "refused"}, Used: []string{strings.Repeat("a", 32)}, FastPrevious: &fastPair{},
		ConfigPrevious: hash([]byte("historical")), Candidate: &candidate{Release: testRelease("v0.1.80", "d"), Asset: 7}}
	c := Config{Repository: old.Repository, RepoID: old.RepoID}
	raw, _ := json.Marshal(s)
	input, err := registrationState(raw, c)
	if err != nil {
		t.Fatal(err)
	}
	after, err := adoptPair(input, a, b, s.Fingerprint)
	var got state
	if err != nil || strict(after, &got) != nil || !reflect.DeepEqual(got.Current, a) ||
		!reflect.DeepEqual(got.Previous, &b) || got.Job != nil || got.Candidate != nil || got.FastPrevious != nil ||
		got.ConfigPrevious != "" || !reflect.DeepEqual(s.Used, got.Used) || got.GatewayAccepted != s.GatewayAccepted ||
		(&engine{st: got}).view().Previous != "" {
		t.Fatal("adoption leaked an old authorization or lost operator state")
	}
	for _, change := range []func(*state){
		func(v *state) { v.Job = &job{Phase: "recovery_required"} },
		func(v *state) { v.Job = &job{Phase: "prepared"} },
		func(v *state) { v.Job = &job{Phase: "admission"} },
		func(v *state) { v.Prepared = &staged{} },
		func(v *state) { v.GatewayPending = "pending" },
		func(v *state) { v.ConfigJobID = "unfinished" },
		func(v *state) { v.Current.RepoID++ },
		func(v *state) { v.Current.Layout = map[string]installedRole{"web": {}} },
	} {
		v := s
		change(&v)
		in, _ := json.Marshal(v)
		if _, err := registrationState(in, c); err == nil {
			t.Fatal("unsafe journal accepted")
		}
	}
	for _, in := range [][]byte{
		bytes.Replace(raw, []byte(`"Prepared":null`), []byte(`"prepared":null,"Prepared":null`), 1),
		bytes.Replace(raw, []byte(`"Prepared":null`), []byte(`"Prepared":null,"Prepared":null`), 1),
	} {
		if _, err := registrationState(in, c); err == nil {
			t.Fatal("ambiguous journal accepted")
		}
	}
	for _, change := range []func(*Release, *Release){
		func(a, b *Release) { b.Schema = "20261208_0071" },
		func(a, b *Release) { b.Version = a.Version },
		func(a, b *Release) { a.From = nil },
		func(a, b *Release) { a.Version = "v0.1.79" },
		func(a, b *Release) { b.Transition = &transition{} },
		func(a, b *Release) { b.Revision = a.Revision },
	} {
		current, back := a, b
		change(&current, &back)
		if _, err := adoptPair(s, current, back, s.Fingerprint); err == nil {
			t.Fatal("invalid release pair")
		}
	}
	if _, err := adoptPair(s, a, b, hash([]byte("drift"))); err == nil {
		t.Fatal("configuration drift accepted")
	}
}

func TestRegistrationReviewRequiresFreshExactApproval(t *testing.T) {
	want := registrationReview{Version: 1, State: "old", After: "new", Active: "active",
		Rollback: "previous", Current: "a", Previous: "b", Candidate: "c", Fingerprint: "fp", Instance: "db"}
	signed := want
	signed.Expires = 120
	if !signed.approves(want, 100) || signed.approves(want, 120) || want.approves(want, 100) ||
		signed.approves(want, -86400) {
		t.Fatal("invalid approval lifetime")
	}
	for i := 0; i < reflect.TypeOf(want).NumField(); i++ {
		changed := signed
		reflect.ValueOf(&changed).Elem().Field(i).SetZero()
		if changed.approves(want, 100) {
			t.Fatalf("unbound approval field %d", i)
		}
	}
}
