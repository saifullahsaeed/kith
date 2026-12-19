import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import {
  FOLD_AFTER,
  FOLDED_HEIGHT,
  Folded,
  scrollShift,
  shouldFold,
} from "@/components/assistant-ui/folded";

/** jsdom lays nothing out, so every element is 0px tall; say how tall the message is. */
function messageIs(px: number) {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(px);
}

afterEach(() => vi.restoreAllMocks());

describe("a long agent message", () => {
  it("shows its opening and folds the rest", () => {
    messageIs(900);
    render(
      <Folded more="Show full report">
        <p>the report</p>
      </Folded>,
    );

    const button = screen.getByRole("button", { name: "Show full report" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    const clamp = document.getElementById(button.getAttribute("aria-controls")!)!;
    expect(clamp.style.maxHeight).toBe(`${FOLDED_HEIGHT}px`);
    expect(clamp.style.overflow).toBe("hidden");
    // A containing block, so the clip holds absolute children too: an `sr-only` label left to
    // the thread viewport stretched its scroll range by the folded length.
    expect(clamp.style.position).toBe("relative");
    // Folded, not cut: the whole report is still in the page.
    expect(screen.getByText("the report")).toBeInTheDocument();
  });

  it("opens to the whole of it, and folds again", () => {
    messageIs(900);
    render(
      <Folded more="Show full report">
        <p>the report</p>
      </Folded>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Show full report" }));
    const less = screen.getByRole("button", { name: "Show less" });
    expect(less).toHaveAttribute("aria-expanded", "true");
    expect(document.getElementById(less.getAttribute("aria-controls")!)!.style.maxHeight).toBe("");

    fireEvent.click(less);
    expect(screen.getByRole("button", { name: "Show full report" })).toBeInTheDocument();
  });

  it("stays open when the thread is rebuilt under it", () => {
    // A new turn reloads the page into the thread, which mounts every message afresh with a new
    // id. The report you were reading must not snap shut.
    messageIs(900);
    const first = render(
      <Folded more="Show full report" remember="v7art|report|1734530000000">
        <p>the report</p>
      </Folded>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Show full report" }));
    first.unmount();

    render(
      <Folded more="Show full report" remember="v7art|report|1734530000000">
        <p>the report</p>
      </Folded>,
    );
    // Folding it again forgets it, so the next test starts from nothing remembered.
    fireEvent.click(screen.getByRole("button", { name: "Show less" }));
  });

  it("does not open a different report because one was opened", () => {
    messageIs(900);
    render(
      <Folded more="Show full report" remember="v7art|report|1">
        <p>one</p>
      </Folded>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Show full report" }));
    render(
      <Folded more="Show full report" remember="v7art|report|2">
        <p>two</p>
      </Folded>,
    );
    expect(screen.getAllByRole("button", { name: "Show full report" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Show less" }));
  });

  it("is not folded when it is only a few lines", () => {
    messageIs(120);
    render(
      <Folded>
        <p>a short question</p>
      </Folded>,
    );
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("a short question")).toBeVisible();
  });

  it("is not folded for running a line or two past the fold", () => {
    expect(shouldFold(FOLDED_HEIGHT + 40)).toBe(false);
    expect(shouldFold(FOLD_AFTER)).toBe(false);
    expect(shouldFold(FOLD_AFTER + 1)).toBe(true);
  });
});

describe("opening or folding one keeps your place", () => {
  it("puts the card back where it was when the thread jumped to its end", () => {
    // Pressed with the card's top 300px down the screen; the thread followed its new bottom and
    // carried the card up to -1200. Scroll back up by the difference.
    expect(scrollShift({ before: 300, now: -1200, floor: 40, opened: true })).toBe(-1500);
  });

  it("does nothing when nothing moved", () => {
    expect(scrollShift({ before: 300, now: 300, floor: 40, opened: true })).toBe(0);
  });

  it("brings a report folded from its far end back into view", () => {
    // Read down to the bottom of a long report, its top 3000px above the screen: folding it
    // there would leave you looking at what follows it.
    expect(scrollShift({ before: -3000, now: -3000, floor: 40, opened: false })).toBe(-3064);
  });

  it("leaves a report folded with its top on screen where it is", () => {
    expect(scrollShift({ before: 200, now: 200, floor: 40, opened: false })).toBe(0);
  });
});
