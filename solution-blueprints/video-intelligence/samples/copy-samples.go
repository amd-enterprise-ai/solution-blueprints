// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

// copy-samples copies the named clips from /samples into a directory. The samples image
// is built FROM scratch, so it has no shell or cp to do this with.
//
// Usage: copy-samples <dest-dir> <clip>...
package main

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
)

const srcDir = "/samples"

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	out, err := os.Create(dst)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		out.Close()
		return err
	}
	return out.Close()
}

func main() {
	if len(os.Args) < 3 {
		fmt.Fprintln(os.Stderr, "usage: copy-samples <dest-dir> <clip>...")
		os.Exit(2)
	}
	dest := os.Args[1]
	if err := os.MkdirAll(dest, 0o755); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	for _, name := range os.Args[2:] {
		base := filepath.Base(name)
		if err := copyFile(filepath.Join(srcDir, base), filepath.Join(dest, base)); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		fmt.Println("copied", base)
	}
}
