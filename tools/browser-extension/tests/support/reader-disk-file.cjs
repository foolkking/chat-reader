const fs = require("node:fs"), assert = require("node:assert/strict");

// Node 24's openAsBlob can report only the low 32 bits of the file size.
// Keep native Blobs for small files and give the real uploader a native Blob
// for each bounded range of a large file (including plain FormData uploads).
async function openDiskFile(filename, maxSlice = 8 * 1024 * 1024) {
  const {size} = fs.statSync(filename);
  if (size < 2 ** 32) return fs.openAsBlob(filename);
  const clamp = n => Math.min(size, Math.max(0, n < 0 ? size + n : n));
  return {size, slice(start = 0, end = size) {
    const at = clamp(start), length = Math.max(0, clamp(end) - at);
    assert.ok(Number.isSafeInteger(at) && Number.isSafeInteger(length) && length <= maxSlice,
      `Unexpected disk range at ${at} of length ${length}`);
    const data = new Uint8Array(length), fd = fs.openSync(filename, "r");
    try {
      for (let done = 0; done < length;) {
        const n = fs.readSync(fd, data, done, length - done, at + done);
        assert.ok(n > 0, `Short read at ${at + done}`);
        done += n;
      }
    } finally {
      fs.closeSync(fd);
    }
    return new Blob([data]);
  }};
}

// Only the final ranges of these synthetic files are read. NTFS needs the
// sparse flag BEFORE the first positional write or it may zero-fill the gap.
function writeSparseTail(filename, offset, bytes) {
  fs.writeFileSync(filename, "", {flag: "wx"});
  if (process.platform === "win32") {
    require("node:child_process").execFileSync("fsutil.exe", ["sparse", "setflag", filename], {windowsHide: true});
  }
  const fd = fs.openSync(filename, "r+");
  try {
    assert.equal(fs.writeSync(fd, bytes, 0, bytes.length, offset), bytes.length);
  } finally {
    fs.closeSync(fd);
  }
}

module.exports = {openDiskFile, writeSparseTail};
