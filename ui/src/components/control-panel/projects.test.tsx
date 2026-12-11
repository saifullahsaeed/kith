/**
 * The Projects list as the 2026-10-01 redesign draws it, less the project board: one group per
 * status tab, the empty projects folded into one line, and the old card grid still reachable
 * from the view toggle.
 */
import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/components/ui/confirm";
import type { ConversationSummary } from "@/lib/backend";
import type { BrainSnapshot } from "@/lib/backend/brain";
import { keys } from "@/lib/query-keys";
import { Projects } from "./projects";

type Project = BrainSnapshot["projects"][number];

function project(id: number, name: string, status = "active"): Project {
  return {
    id,
    name,
    description: `About ${name}`,
    status,
    directory: `/Users/someone/Kith/${name.toLowerCase()}`,
    created_at: "2026-08-01T10:00:00Z",
    updated_at: `2026-09-${String(10 + id).padStart(2, "0")}T10:00:00Z`,
  };
}

function snapshot(): BrainSnapshot {
  return {
    counts: {},
    memories: [],
    reminders: [],
    messages: [],
    schedules: [],
    projects: [project(1, "Vigil"), project(2, "Sprout"), project(3, "Placeholder"), project(4, "Nightline", "archived")],
  };
}

const chats: ConversationSummary[] = [
  {
    id: "c1",
    title: "run this please",
    sessionId: "s",
    createdAt: "2026-09-22T10:00:00Z",
    updatedAt: "2026-09-22T10:00:00Z",
    messages: 4,
    lastSaid: "",
    transcript: "",
    projectId: 1,
    working: false,
    waiting: false,
    parentId: null,
    agentName: "",
    agentState: "",
    agents: 0,
    agentsWorking: 0,
  },
  {
    id: "c2",
    title: "tidy the onboarding",
    sessionId: "s",
    createdAt: "2026-09-25T10:00:00Z",
    updatedAt: "2026-09-25T10:00:00Z",
    messages: 2,
    lastSaid: "",
    transcript: "",
    projectId: 2,
    working: true,
    waiting: false,
    parentId: null,
    agentName: "",
    agentState: "",
    agents: 0,
    agentsWorking: 0,
  },
];

function renderProjects(onOpenProject = vi.fn()) {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  cache.setQueryData(keys.conversations(500, ""), chats);
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <ConfirmProvider>
          <Projects
            snap={snapshot()}
            query=""
            onOpenProject={onOpenProject}
            refresh={() => {}}
            remove={async () => false}
            relevel={() => {}}
            create={() => {}}
            update={() => {}}
          />
        </ConfirmProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onOpenProject;
}

const rowNames = () =>
  [...document.querySelectorAll("[data-project-row]")].map((row) => row.querySelector("span span")?.firstChild?.textContent);

describe("the Projects list", () => {
  it("lists active projects by when they were last active, with the empty ones folded", () => {
    renderProjects();
    // Sprout's conversation is the newer of the two.
    expect(rowNames()).toEqual(["Sprout", "Vigil"]);
    // The empty project is a chip on the folded line, not a row.
    expect(screen.getByText("No conversations yet:")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Placeholder" })).toBeInTheDocument();
    expect(screen.getByText("run this please")).toBeInTheDocument();
    // Nothing about tasks is left on it.
    expect(screen.queryByText("Needs you")).not.toBeInTheDocument();
    expect(screen.queryByText(/to approve/i)).not.toBeInTheDocument();
  });

  it("says when one of a project's conversations is working", () => {
    renderProjects();
    expect(screen.getByLabelText("1 working")).toBeInTheDocument();
  });

  it("unfolds the empty projects into rows", () => {
    renderProjects();
    fireEvent.click(screen.getByRole("button", { name: "Show as rows" }));
    expect(rowNames()).toContain("Placeholder");
    expect(screen.getByRole("button", { name: "Fold the empty projects" })).toBeInTheDocument();
  });

  it("counts each status tab and shows that tab's projects", () => {
    renderProjects();
    const tabs = screen.getByRole("group", { name: "Which projects" });
    const archived = within(tabs).getByRole("button", { name: /Archived/ });
    expect(archived).toHaveTextContent("1");
    fireEvent.click(archived);
    expect(screen.getByText("Nightline")).toBeInTheDocument();
  });

  it("opens a project from its row, and keeps the card grid one toggle away", () => {
    const open = renderProjects();
    fireEvent.click(document.querySelector("[data-project-row]")!);
    expect(open).toHaveBeenCalledWith(2);
    fireEvent.click(screen.getByRole("button", { name: "Grid view" }));
    expect(document.querySelector("[data-project-row]")).toBeNull();
    expect(screen.getByText("About Vigil")).toBeInTheDocument();
  });
});
