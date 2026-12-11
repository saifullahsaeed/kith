import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiveOutput, liveOutputOf, tailLines } from "./live-output";

describe("tailLines", () => {
  it("keeps the newest lines, newest last", () => {
    const text = Array.from({ length: 20 }, (_, i) => `line ${i}`).join("\n") + "\n";
    expect(tailLines(text, 3)).toEqual(["line 17", "line 18", "line 19"]);
  });

  it("shows a line rewritten with a carriage return as it ends up", () => {
    expect(tailLines("installing\n[1/3]\r[2/3]\r[3/3]\n")).toEqual(["installing", "[3/3]"]);
  });

  it("treats Windows line endings as line endings", () => {
    expect(tailLines("a\r\nb\r\n")).toEqual(["a", "b"]);
  });
});

describe("liveOutputOf", () => {
  it("reads the output only when there is a string there", () => {
    expect(liveOutputOf({ output: "hi" })).toBe("hi");
    expect(liveOutputOf(undefined)).toBe("");
    expect(liveOutputOf({ output: 3 })).toBe("");
  });
});

describe("LiveOutput", () => {
  it("draws the last lines and nothing for blank output", () => {
    const { container, rerender } = render(<LiveOutput text={"compiling\nbuilt in 2.1s\n"} />);
    expect(screen.getByText("built in 2.1s")).toBeTruthy();
    rerender(<LiveOutput text={"\n\n"} />);
    expect(container.querySelector("[data-slot=tool-live-output]")).toBeNull();
  });
});
