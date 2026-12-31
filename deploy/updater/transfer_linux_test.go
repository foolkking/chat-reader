package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestTransferCleanupNeverFollowsLinksOrSearchesOtherJobs(t *testing.T) {
	job, other := t.TempDir(), t.TempDir()
	path := filepath.Join(job, archiveName)
	retained := filepath.Join(other, archiveName)
	if err := os.WriteFile(path, []byte("partial"), 0600); err != nil {
		t.Fatal(err)
	}
	owned, err := os.Lstat(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(path, retained); err != nil {
		t.Fatal(err)
	}
	// The link resolves to the original inode. Stat alone would accept it.
	if err := os.Symlink(retained, path); err != nil {
		t.Fatal(err)
	}
	if releaseTransfer(path, owned) == nil {
		t.Fatal("accepted link")
	}
	if target, err := os.Readlink(path); err != nil || target != retained {
		t.Fatal("removed another caller's link")
	}
	if data, err := os.ReadFile(retained); err != nil || string(data) != "partial" {
		t.Fatal("changed another job")
	}
}
