export const storageUnits = ["B", "KiB", "MiB", "GiB", "TiB"] as const;

export function storageSize(bytes: number) {
  const unit = Math.max(0, Math.min(storageUnits.length - 1, Math.floor(Math.log2(bytes || 1) / 10)));
  return `${Number((bytes / 1024 ** unit).toFixed(2))} ${storageUnits[unit]}`;
}

// Archive uploads use decimal MB in the picker. Keep small positive limits
// readable even when rounding to a single decimal would display zero.
export function archiveSize(bytes: number) {
  return bytes >= 1_000_000 && bytes < 1_000_000_000
    ? `${(bytes / 1_000_000).toFixed(1)} MB`
    : storageSize(bytes);
}
