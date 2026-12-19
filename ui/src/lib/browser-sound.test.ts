import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { forgetBrowserSound, setBrowserMuted, useBrowserMuted } from "@/lib/browser-sound";

/** A stand-in for the desktop shell: the switch, and the status pushes it sends after a change. */
function fakeShell(start: boolean) {
  let muted = start;
  const listeners = new Set<(status: Record<string, unknown>) => void>();
  const ask = vi.fn(async (request: Record<string, unknown>) => {
    if (request.verb === "mute") muted = request.muted === true;
    return { muted };
  });
  (window as unknown as { kith?: unknown }).kith = {
    webView: {
      ask,
      onStatus(listener: (status: Record<string, unknown>) => void) {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
    },
  };
  return { ask, push: (status: Record<string, unknown>) => listeners.forEach((one) => one(status)) };
}

afterEach(() => {
  forgetBrowserSound();
  delete (window as unknown as { kith?: unknown }).kith;
});

describe("the browser's sound switch in the window", () => {
  it("is absent outside the desktop app, so nothing offers to mute", () => {
    const { result } = renderHook(() => useBrowserMuted());
    expect(result.current).toBeNull();
  });

  it("reads what the shell has in force", async () => {
    fakeShell(true);
    const { result } = renderHook(() => useBrowserMuted());
    await waitFor(() => expect(result.current).toBe(true));
  });

  it("flips the whole browser, and every place showing it agrees", async () => {
    const shell = fakeShell(false);
    const pane = renderHook(() => useBrowserMuted());
    const settings = renderHook(() => useBrowserMuted());
    await waitFor(() => expect(pane.result.current).toBe(false));

    await act(async () => {
      await setBrowserMuted(true);
    });
    expect(shell.ask).toHaveBeenCalledWith({ verb: "mute", muted: true });
    expect(pane.result.current).toBe(true);
    expect(settings.result.current).toBe(true);
  });

  it("follows a change made from another window's status", async () => {
    const shell = fakeShell(false);
    const { result } = renderHook(() => useBrowserMuted());
    await waitFor(() => expect(result.current).toBe(false));
    act(() => shell.push({ owner: "c1", url: "", muted: true }));
    expect(result.current).toBe(true);
  });
});
