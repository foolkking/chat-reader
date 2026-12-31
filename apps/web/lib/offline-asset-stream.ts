import { Sha256Accumulator } from "./offline-sha256";
import { withRequestDeadline } from "./request-deadline";

type Digest = Pick<Sha256Accumulator, "update" | "digestHex">;
let retryAccelerationAfter = 0;

/** Choose the implementation before consuming any bytes. A failed read or
 * digest must propagate, even if the optional accelerator loaded successfully. */
export async function createAssetDigest(size: number, signal?: AbortSignal): Promise<Digest> {
  signal?.throwIfAborted();
  if (size >= 1024 * 1024 && Number.isFinite(size) && typeof WebAssembly !== "undefined"
      && performance.now() >= retryAccelerationAfter) {
    try {
      const hash = await withRequestDeadline(async () => {
        const { createSHA256 } = await import("hash-wasm");
        return createSHA256();
      }, signal, 300);
      return { update: bytes => hash.update(bytes), digestHex: () => hash.digest("hex") };
    } catch {
      signal?.throwIfAborted();
      // An uncached chunk can be unavailable offline. Avoid delaying each file.
      retryAccelerationAfter = performance.now() + 30_000;
    }
  }
  return new Sha256Accumulator();
}

// A stream of already-buffered reads can run entirely as microtasks. Bound
// both the work per check and the time until an input/paint task can run.
export const ASSET_SLICE_BYTES = 256 * 1024;

export function assetWorkBudget(check: () => void) {
  let next = performance.now() + 8;
  const scheduler = (globalThis as { scheduler?: { yield?: () => Promise<void> } }).scheduler;
  return async () => {
    if (performance.now() < next) return;
    if (scheduler?.yield) await scheduler.yield();
    else await new Promise<void>(resolve => setTimeout(resolve, 0));
    check();
    next = performance.now() + 8;
  };
}
