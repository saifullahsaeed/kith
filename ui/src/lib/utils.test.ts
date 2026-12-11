import { describe, expect, it } from "vitest";

import { cn } from "./utils";

describe("cn", () => {
  it("keeps a type-scale size beside a text colour", () => {
    expect(cn("text-ui-sm", "text-muted-foreground")).toBe("text-ui-sm text-muted-foreground");
  });
  it("lets a later type-scale size win over an earlier one", () => {
    expect(cn("text-ui-sm text-foreground", "text-ui")).toBe("text-foreground text-ui");
  });
  it("treats the chrome heights as sizes", () => {
    expect(cn("h-bar", "h-7")).toBe("h-7");
  });
});
