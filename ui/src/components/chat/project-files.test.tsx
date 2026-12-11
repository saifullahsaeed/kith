/**
 * Files beside a chat: the chat's project folder, or a plain "no project".
 *
 * The tab used to open the control panel's page of his whole folder — every project at once — from
 * a chat that is about one of them. What it shows is decided by the chat's project, so that is what
 * these pin down: no project says so, a project with no folder says so, and a project with one
 * lists that folder and nothing above it.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";

import { fireEvent, render, screen, testQueryClient } from "@/test/render";
import type { Project } from "@/lib/backend/brain";
import { useFileViewer } from "@/lib/files";
import { keys } from "@/lib/query-keys";
import { ProjectFiles } from "./project-files";

const project = (over: Partial<Project>): Project =>
  ({ id: 7, name: "Strata", status: "active", directory: "/Users/me/strata", ...over }) as Project;

/** A chat whose record the pane beside it has already loaded, the way the shell mounts this. */
function mount(projectId: number | null, projects: Project[] = []) {
  const client = testQueryClient();
  client.setQueryData(keys.conversation("c-1"), { id: "c-1", projectId, timeline: [] });
  client.setQueryData(keys.projects(), projects);
  return render(<ProjectFiles conversationId="c-1" />, { client });
}

const LISTINGS: Record<string, { name: string; type: "dir" | "file"; size: number; modified: number }[]> = {
  "/Users/me/strata": [
    { name: "src", type: "dir", size: 0, modified: 0 },
    { name: ".git", type: "dir", size: 0, modified: 0 },
    { name: "README.md", type: "file", size: 2048, modified: 0 },
  ],
  "/Users/me/strata/src": [{ name: "app.ts", type: "file", size: 10, modified: 0 }],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useFileViewer.getState().close();
});

describe("Files beside a chat", () => {
  it("says there is no project when the chat is in none", () => {
    mount(null);
    expect(screen.getByText("No project selected")).toBeInTheDocument();
  });

  it("says so when the project has no folder, rather than showing his whole one", () => {
    mount(7, [project({ directory: null })]);
    expect(screen.getByText("Strata has no folder")).toBeInTheDocument();
  });

  it("lists the project's folder — and only asks about paths inside it", async () => {
    const asked: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.startsWith("/api/projects")) {
          return Promise.resolve(new Response(JSON.stringify({ projects: [project({})] })));
        }
        const path = new URL(url, "http://x").searchParams.get("path") ?? "";
        asked.push(path);
        return Promise.resolve(new Response(JSON.stringify({ path, entries: LISTINGS[path] ?? [] })));
      }),
    );
    mount(7, [project({})]);

    expect(await screen.findByText("README.md")).toBeInTheDocument();
    expect(screen.getByText("src")).toBeInTheDocument();
    // Dot-folders wait for the switch.
    expect(screen.queryByText(".git")).toBeNull();

    fireEvent.click(screen.getByText("src"));
    fireEvent.click(await screen.findByText("app.ts"));
    expect(useFileViewer.getState().path).toBe("/Users/me/strata/src/app.ts");

    expect(asked.every((one) => one.startsWith("/Users/me/strata"))).toBe(true);
  });
});
