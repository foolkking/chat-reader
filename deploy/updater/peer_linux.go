//go:build linux

package main

import (
	"errors"
	"io"
	"net"
	"os"
	"path/filepath"
	"syscall"
)

type peers struct {
	net.Listener
	uid uint32
}

func (p peers) Accept() (net.Conn, error) {
	for {
		c, x := p.Listener.Accept()
		if x != nil {
			return nil, x
		}
		u, ok := c.(*net.UnixConn)
		if ok {
			raw, e := u.SyscallConn()
			if e == nil {
				var cred *syscall.Ucred
				err := raw.Control(func(fd uintptr) { cred, _ = syscall.GetsockoptUcred(int(fd), syscall.SOL_SOCKET, syscall.SO_PEERCRED) })
				if err == nil && cred != nil && cred.Uid == p.uid {
					return c, nil
				}
			}
		}
		c.Close()
	}
}
func permitted(l net.Listener, uid int) net.Listener {
	if uid < 0 {
		return l
	}
	return peers{l, uint32(uid)}
}
func lockHost() (func(), error) {
	f, e := os.OpenFile(stateRoot+"/coordinator.lock", os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return nil, e
	}
	if e = syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); e != nil {
		f.Close()
		return nil, e
	}
	return func() { f.Close() }, nil
}

// All configuration inputs have fixed names in a private root-owned directory.
// Trusted ancestors cannot be replaced by an unprivileged process between checks.
func privateParent(path string) error {
	dir := filepath.Dir(path)
	if !filepath.IsAbs(path) || filepath.Clean(path) != path {
		return errors.New("invalid configuration path")
	}
	for p := dir; ; p = filepath.Dir(p) {
		i, err := os.Lstat(p)
		if err != nil {
			return err
		}
		if !i.IsDir() || i.Sys().(*syscall.Stat_t).Uid != 0 || i.Mode().Perm()&0022 != 0 || (p == dir && i.Mode().Perm() != 0700) {
			return errors.New("untrusted configuration directory")
		}
		if p == "/" {
			return nil
		}
	}
}

func privateOpen(path string, flags int, lock bool) (*os.File, error) {
	if err := privateParent(path); err != nil {
		return nil, err
	}
	fd, err := syscall.Open(path, flags|syscall.O_CLOEXEC|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0600)
	if err != nil {
		return nil, err
	}
	f := os.NewFile(uintptr(fd), path)
	i, err := f.Stat()
	if err == nil {
		s := i.Sys().(*syscall.Stat_t)
		if i.Mode().IsRegular() && s.Uid == 0 && s.Gid == 0 && s.Nlink == 1 &&
			(i.Mode().Perm() == 0600 || (lock && i.Mode().Perm()&0022 == 0)) {
			return f, nil
		}
	}
	f.Close()
	return nil, errors.New("untrusted configuration file")
}

func privateRead(path string, limit int64) ([]byte, error) {
	f, err := privateOpen(path, syscall.O_RDONLY, false)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(b)) > limit {
		return nil, errors.New("invalid configuration input")
	}
	return b, nil
}

func lockAdapter() (*os.File, error) {
	f, err := privateOpen(stateRoot+"/adapter.lock", syscall.O_RDWR|syscall.O_CREAT, true)
	if err == nil {
		err = syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
		if err != nil {
			f.Close()
		}
	}
	if err != nil {
		return nil, err
	}
	return f, nil
}
