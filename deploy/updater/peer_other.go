//go:build !linux

package main

import (
	"errors"
	"net"
	"os"
)

// Portable unit tests exercise protocol logic; no non-Linux command server exists.
func permitted(net.Listener, int) net.Listener  { panic("Linux host required") }
func lockHost() (func(), error)                 { return nil, errors.New("Linux host required") }
func lockAdapter() (*os.File, error)            { return nil, errors.New("Linux host required") }
func privateRead(string, int64) ([]byte, error) { return nil, errors.New("Linux host required") }
