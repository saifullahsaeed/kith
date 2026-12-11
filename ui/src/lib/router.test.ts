/**
 * A route to a page that no longer exists still lands somewhere real.
 *
 * Task pages went with the project board, but their addresses did not: old alerts link to
 * `/tasks/<id>`, and a bookmark or a restored window can hold one. Those open the control panel
 * on Projects — where the board used to live — rather than a blank window.
 */
import { describe, expect, it } from "vitest";

import { parseLocation, pathForTab } from "@/lib/router";

describe("an address from before the board was removed", () => {
  it("opens Projects for a task page", () => {
    expect(parseLocation("/tasks/42")).toMatchObject({ panelOpen: true, tab: "projects" });
    expect(parseLocation("/tasks")).toMatchObject({ panelOpen: true, tab: "projects" });
  });

  it("carries no task to open", () => {
    expect(parseLocation("/tasks/42")).not.toHaveProperty("taskId");
  });

  it("leaves the panel's own tabs as they were", () => {
    expect(parseLocation(pathForTab("projects"))).toMatchObject({ panelOpen: true, tab: "projects" });
    expect(parseLocation("/control-panel/not-a-tab")).toMatchObject({ panelOpen: true, tab: "overview" });
  });
});
