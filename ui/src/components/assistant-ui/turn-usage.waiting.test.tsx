/**
 * A wait for a full host is said as a wait. It was "Reconnecting — attempt 47", which is a fault
 * counting up, over a turn that has nothing wrong with it and moves on by itself.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { TurnStatus } from "./turn-usage";

const message = "Cloud model returned 429: full";

describe("the line under a turn that is held up", () => {
  it("names the host it waits for, and counts nothing", () => {
    render(<TurnStatus usage={{ rounds: [], retrying: { attempt: 47, message, host: "google-ai-studio/flex" } }} />);
    expect(screen.getByText("Waiting")).toBeTruthy();
    expect(screen.getByText("— google-ai-studio/flex is full")).toBeTruthy();
    expect(screen.queryByText(/47|48|Reconnecting/)).toBeNull();
  });

  it("still says reconnecting for a round that failed", () => {
    render(<TurnStatus usage={{ rounds: [], retrying: { attempt: 1, message } }} />);
    expect(screen.getByText("Reconnecting")).toBeTruthy();
    expect(screen.getByText("— attempt 2")).toBeTruthy();
  });
});
