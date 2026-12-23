/**
 * The card above the composer, for the one request that has a list in it.
 *
 * On 2026-12-22 three commands deleted a cloud account's servers, its database and its buckets.
 * The card for a command shows the command, and the one that went wrong was a forty-line heredoc:
 * nobody reads that for what it deletes. So a deletion shows what will go, in words, and has no
 * way to be allowed for next time.
 */
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PermissionRequest } from "@/lib/backend";
import { render, screen, waitFor } from "@/test/render";

import { PermissionPrompt } from "./permission-prompt";
import { permissionAloud } from "./voice-mode";

const COMMAND = "for b in one two; do aws s3 rb s3://$b --force; done";

const WIPE: PermissionRequest = {
  id: "p1",
  kind: "command",
  what: COMMAND,
  why: "this deletes things for good",
  items: ["Terminate 2 servers: i-1, i-2", "Delete database `shop`, without a last snapshot"],
  note: "",
  at: 1,
};

const ORDINARY: PermissionRequest = {
  id: "p2",
  kind: "command",
  what: "git push origin main",
  why: "that command involves pushing to a remote",
  items: [],
  note: "",
  at: 1,
};

function serve(pending: PermissionRequest[]) {
  const answered: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
      if (init?.method === "POST") answered.push({ url: String(url), body: JSON.parse(init.body ?? "{}") });
      return { ok: true, json: async () => ({ mode: "bypass", modes: [], pending, grants: [], sessionGrants: [] }) };
    }),
  );
  return answered;
}

describe("a request to delete for good", () => {
  let answered: ReturnType<typeof serve>;
  beforeEach(() => {
    answered = serve([WIPE]);
  });

  it("lists what will go, one line each", async () => {
    render(<PermissionPrompt />);
    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((one) => one.textContent)).toEqual([
      "Terminate 2 servers: i-1, i-2",
      "Delete database shop, without a last snapshot",
    ]);
  });

  it("has the whole command one click away, and not in the way", async () => {
    render(<PermissionPrompt />);
    const shown = await screen.findByText("The command");
    expect(shown.closest("details")).not.toHaveAttribute("open");
    expect(screen.getByText(COMMAND)).toBeInTheDocument();
  });

  it("offers Delete and Don't, and nothing about next time", async () => {
    render(<PermissionPrompt />);
    await screen.findByRole("button", { name: "Delete" });
    expect(screen.getByRole("button", { name: "Don't" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
  });

  it("answers this one request", async () => {
    render(<PermissionPrompt />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(answered).toHaveLength(1));
    expect(answered[0]?.url).toBe("/api/permissions/p1/approve");
    expect(answered[0]?.body).toEqual({ scope: "session" });
  });

  it("says when the list may not be all of it", async () => {
    serve([{ ...WIPE, note: "There may be more than is listed." }]);
    render(<PermissionPrompt />);
    expect(await screen.findByText("There may be more than is listed.")).toBeInTheDocument();
  });

  it("is read out whole, because nobody may be looking", () => {
    const many = Array.from({ length: 30 }, (_, index) => `shop-${index}`).join(", ");
    const said = permissionAloud({ ...WIPE, items: [`Delete 30 buckets: ${many}`], note: "There may be more." });
    expect(said).toContain("shop-29");
    expect(said).toContain("There may be more.");
    expect(said).toMatch(/say allow, or deny\.$/i);
  });
});

describe("any other request", () => {
  it("is the card it always was", async () => {
    serve([ORDINARY]);
    render(<PermissionPrompt />);
    expect(await screen.findByRole("button", { name: "Allow" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox")).toBeInTheDocument();
    expect(screen.getByText(ORDINARY.what)).toBeInTheDocument();
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("is still shown by a server from before there were lists", async () => {
    // The window can be newer than the server it is talking to for as long as an update takes.
    const { items: _items, note: _note, ...older } = ORDINARY;
    serve([older as PermissionRequest]);
    render(<PermissionPrompt />);
    expect(await screen.findByRole("button", { name: "Allow" })).toBeInTheDocument();
  });
});
