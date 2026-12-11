/**
 * Files open beside the chat they were clicked in.
 *
 * A file used to open in a dialog over the whole window. Now it opens in the chat's own column,
 * in a strip of open files — so what these pin down are the three ways that could turn into a
 * click that does nothing: the file not reaching the column it was clicked in, the column not
 * switching to Files when another panel is in front, and a chat with no project having nowhere to
 * show it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { FileText } from "lucide-react";
import type { ReactNode } from "react";

import { ProjectFiles } from "@/components/chat/project-files";
import { Companions } from "@/components/shell/companions";
import type { Project } from "@/lib/backend/brain";
import { FileHost, fileHostFor, openFileInFront, setFileHostInFront, useFilePanel, useOpenFile } from "@/lib/file-panel";
import { useFileViewer } from "@/lib/files";
import { keys } from "@/lib/query-keys";
import { act, fireEvent, render, screen, testQueryClient, within } from "@/test/render";

const stack = (host: string) => useFilePanel.getState().hosts[host];

beforeEach(() => {
  useFilePanel.setState({ hosts: {} });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useFileViewer.getState().close();
  setFileHostInFront(null);
});

describe("the open files of a column", () => {
  it("brings an open file forward rather than opening it twice", () => {
    const { open } = useFilePanel.getState();
    open("h", "notes.md");
    open("h", "src/app.ts");
    open("h", "./notes.md");
    expect(stack("h").files.map((one) => one.path)).toEqual(["notes.md", "src/app.ts"]);
    expect(stack("h").active).toBe("notes.md");
  });

  it("puts the neighbour in front when the file in front is closed, and the folder after the last", () => {
    const { open, close, show } = useFilePanel.getState();
    open("h", "a.md");
    open("h", "b.md");
    open("h", "c.md");
    show("h", "b.md");
    close("h", "b.md");
    expect(stack("h").active).toBe("c.md");
    close("h", "c.md");
    expect(stack("h").active).toBe("a.md");
    close("h", "a.md");
    expect(stack("h").active).toBeNull();
  });

  it("makes one tab of a bare name and the full path it turned out to be", () => {
    const { open, resolve } = useFilePanel.getState();
    open("h", "/Users/me/p/inbox/report.md");
    open("h", "report.md");
    resolve("h", "report.md", "/Users/me/p/inbox/report.md");
    expect(stack("h").files.map((one) => one.path)).toEqual(["/Users/me/p/inbox/report.md"]);
    expect(stack("h").active).toBe("/Users/me/p/inbox/report.md");
    // And a later link by the bare name finds it rather than opening a third.
    open("h", "/Users/me/p/inbox/report.md");
    expect(stack("h").files).toHaveLength(1);
  });

  it("swaps an ambiguous name for the one picked, in place", () => {
    const { open, replace } = useFilePanel.getState();
    open("h", "a.md");
    open("h", "notes.md");
    open("h", "z.md");
    replace("h", "notes.md", "/p/docs/notes.md");
    expect(stack("h").files.map((one) => one.path)).toEqual(["a.md", "/p/docs/notes.md", "z.md"]);
  });

  it("counts every request to show a file, the one already in front included", () => {
    const { open } = useFilePanel.getState();
    open("h", "a.md");
    open("h", "a.md");
    expect(stack("h").asked).toBe(2);
  });
});

describe("where a click opens a file", () => {
  it("opens in the chat's column inside a chat, and attaches the Files panel", () => {
    const attach = vi.fn();
    const host = fileHostFor("chat:x1", attach);
    const wrapper = ({ children }: { children: ReactNode }) => (
      <FileHost.Provider value={host}>{children}</FileHost.Provider>
    );
    const { result } = renderHook(() => useOpenFile(), { wrapper });
    act(() => result.current("~/notes.md"));
    expect(stack("chat:x1").active).toBe("notes.md");
    expect(attach).toHaveBeenCalledTimes(1);
    expect(useFileViewer.getState().path).toBeNull();
  });

  it("falls back to the dialog outside any chat", () => {
    const { result } = renderHook(() => useOpenFile());
    act(() => result.current("notes.md"));
    expect(useFileViewer.getState().path).toBe("notes.md");
  });

  it("opens from the palette in the chat in front, or the dialog when nothing is", () => {
    openFileInFront("a.md");
    expect(useFileViewer.getState().path).toBe("a.md");
    useFileViewer.getState().close();

    setFileHostInFront(fileHostFor("chat:x2", () => {}));
    openFileInFront("b.md");
    expect(stack("chat:x2").active).toBe("b.md");
    expect(useFileViewer.getState().path).toBeNull();
  });
});

describe("the column", () => {
  /* Attached panels only switch the column when they *arrive*. Files already attached behind
     Activity would arrive nowhere, and the click in the reply would look dead. */
  it("switches to Files when a file is opened, even with Files already attached behind Activity", () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("[]"))));
    const panels = [
      { key: "work@c1", title: "Work", icon: FileText, body: <p>the activity</p> },
      { key: "files@c1", title: "Files", icon: FileText, body: <p>the files</p> },
    ];
    render(<Companions host={<p>chat</p>} panels={panels} onClose={() => {}} conversationId="c1" />);
    fireEvent.click(screen.getByRole("tab", { name: "Activity" }));
    expect(screen.getByText("the activity")).toBeInTheDocument();

    act(() => useFilePanel.getState().open("chat:c1", "notes.md"));
    expect(screen.getByRole("tab", { name: "Files" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("the files")).toBeInTheDocument();

    // The same file again, after looking away, brings it back again.
    fireEvent.click(screen.getByRole("tab", { name: "Activity" }));
    act(() => useFilePanel.getState().open("chat:c1", "notes.md"));
    expect(screen.getByText("the files")).toBeInTheDocument();
  });
});

describe("the Files panel", () => {
  const project = { id: 7, name: "Strata", status: "active", directory: "/Users/me/strata" } as Project;

  function mount(projectId: number | null) {
    const client = testQueryClient();
    client.setQueryData(keys.conversation("c-1"), { id: "c-1", projectId, timeline: [] });
    client.setQueryData(keys.projects(), [project]);
    const attach = vi.fn();
    render(
      <FileHost.Provider value={fileHostFor("chat:c-1", attach)}>
        <ProjectFiles conversationId="c-1" />
      </FileHost.Provider>,
      { client },
    );
    return attach;
  }

  function serve(files: Record<string, string>) {
    const asked: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        const at = new URL(url, "http://x");
        asked.push(`${at.pathname}?${at.searchParams}`);
        const path = at.searchParams.get("path") ?? "";
        if (at.pathname.startsWith("/api/projects")) {
          return Promise.resolve(new Response(JSON.stringify({ projects: [project] })));
        }
        if (at.pathname === "/api/workspace/file") {
          return Promise.resolve(new Response(JSON.stringify({ path, content: files[path] ?? "" })));
        }
        return Promise.resolve(
          new Response(
            JSON.stringify({
              path,
              entries: path === "/Users/me/strata" ? [{ name: "README.md", type: "file", size: 20, modified: 0 }] : [],
            }),
          ),
        );
      }),
    );
    return asked;
  }

  it("opens a file from the folder in the same panel, in a tab, read against the chat's project", async () => {
    const asked = serve({ "/Users/me/strata/README.md": "# Strata\n\nThe engine." });
    const attach = mount(7);

    fireEvent.click(await screen.findByText("README.md"));

    const strip = screen.getByRole("tablist", { name: "Open files" });
    expect(within(strip).getByRole("tab", { name: /README\.md/ })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("The engine.")).toBeInTheDocument();
    expect(asked).toContain("/api/workspace/file?path=%2FUsers%2Fme%2Fstrata%2FREADME.md&projectId=7");
    expect(attach).toHaveBeenCalled();
    expect(useFileViewer.getState().path).toBeNull();

    // The folder is a tab of its own, and closing the file puts it back.
    fireEvent.click(within(strip).getByRole("button", { name: /Close .*README\.md/ }));
    expect(within(strip).getByRole("tab", { name: /Folder/ })).toHaveAttribute("aria-selected", "true");
  });

  it("shows a file he mentioned in a chat with no project, rather than only saying there is none", async () => {
    serve({ "/tmp/report.md": "Findings, in full." });
    mount(null);
    expect(screen.getByText("No project selected")).toBeInTheDocument();

    act(() => useFilePanel.getState().open("chat:c-1", "/tmp/report.md"));
    expect(await screen.findByText("Findings, in full.")).toBeInTheDocument();
  });
});
