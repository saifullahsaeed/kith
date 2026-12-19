/**
 * Pictures in the thread: one of his files, as a URL an `<img>` can use, kept between mounts.
 *
 * `useMedia` (the file viewer's) fetches on mount and revokes on unmount, which is right for a
 * viewer you open and close. The thread is different: every reload or new turn resets it, and a
 * reset remounts every message. A reply with three pictures would fetch them again and flash
 * empty boxes on each turn, and the boxes would shift the scroll while they loaded. So the bytes
 * are kept here by path, a bounded number of them, and a remount is a lookup.
 *
 * Fetched rather than pointed at, for the reason `useMedia` gives: `/api` wants a token header
 * and an `<img>` cannot send one.
 */
import { useEffect, useState } from "react";

import { rawFileUrl, toSandboxPath } from "@/lib/files";

type Held = { url: string; bytes: number };

/** The most pictures kept, and the most bytes. Past either, the oldest go. */
const MAX_PICTURES = 48;
const MAX_BYTES = 96 * 1024 * 1024;

const held = new Map<string, Held>();
const loading = new Map<string, Promise<string>>();

function keyOf(path: string, projectId?: number | null): string {
  return `${projectId ?? ""}|${path}`;
}

/** Most recent last, so the first entry is the one to drop. */
function touch(key: string, value: Held): void {
  held.delete(key);
  held.set(key, value);
  let bytes = 0;
  for (const one of held.values()) bytes += one.bytes;
  for (const [old, one] of held) {
    if (held.size <= MAX_PICTURES && bytes <= MAX_BYTES) break;
    if (old === key) continue;
    held.delete(old);
    bytes -= one.bytes;
    // An `<img>` already showing it keeps its decoded picture; only a new mount refetches.
    URL.revokeObjectURL(one.url);
  }
}

function load(path: string, projectId?: number | null): Promise<string> {
  const key = keyOf(path, projectId);
  const hit = held.get(key);
  if (hit) {
    touch(key, hit);
    return Promise.resolve(hit.url);
  }
  const pending = loading.get(key);
  if (pending) return pending;
  const started = fetch(rawFileUrl(path, projectId))
    .then(async (response) => {
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { error?: string };
        throw new Error(body.error ?? `couldn't read it (${response.status})`);
      }
      const blob = await response.blob();
      if (!blob.type.startsWith("image/")) throw new Error("not a picture");
      const url = URL.createObjectURL(blob);
      touch(key, { url, bytes: blob.size });
      return url;
    })
    .finally(() => loading.delete(key));
  loading.set(key, started);
  return started;
}

/** The URL of a picture already held, without waiting — so a remount draws it at once. */
function cached(path: string, projectId?: number | null): string {
  return held.get(keyOf(path, projectId))?.url ?? "";
}

/** Is this the address of one of his files rather than of the web or of bytes inline? */
export function isFilePicture(src: string): boolean {
  const raw = src.trim();
  return !!raw && !/^[a-z][a-z0-9+.-]*:/i.test(raw) && !raw.startsWith("//");
}

/** A picture from his files, held across remounts. `path` empty means nothing to load. */
export function usePicture(
  path: string,
  projectId?: number | null,
): { url: string; error: string; loading: boolean } {
  const clean = path ? toSandboxPath(path) : "";
  const [state, setState] = useState(() => ({ key: keyOf(clean, projectId), url: cached(clean, projectId), error: "" }));
  const key = keyOf(clean, projectId);
  // A different picture asked for: start from what is held for it, the "adjust while rendering"
  // way, so the old one is never shown under the new name for a frame.
  if (state.key !== key) setState({ key, url: cached(clean, projectId), error: "" });

  useEffect(() => {
    if (!clean) return;
    let live = true;
    load(clean, projectId).then(
      (url) => live && setState((was) => (was.key === key && was.url === url ? was : { key, url, error: "" })),
      (err: unknown) =>
        live && setState({ key, url: "", error: err instanceof Error ? err.message : String(err) }),
    );
    return () => {
      live = false;
    };
  }, [clean, projectId, key]);

  const url = state.key === key ? state.url : "";
  const error = state.key === key ? state.error : "";
  return { url, error, loading: !!clean && !url && !error };
}

/** For tests: forget every held picture. */
export function forgetPictures(): void {
  for (const one of held.values()) URL.revokeObjectURL(one.url);
  held.clear();
  loading.clear();
}
