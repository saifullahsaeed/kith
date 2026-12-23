import { describe, expect, it } from "vitest";

import { frameSrc } from "./api";

describe("where a frame loads from", () => {
  it("is the file under the ticket, at its version, in the state a link asked for", () => {
    expect(frameSrc("/f/T/", "My screens/Sign in.html", "12:9")).toBe("/f/T/My%20screens/Sign%20in.html?v=12%3A9");
    expect(frameSrc("/f/T/", "a.html", "")).toBe("/f/T/a.html");
    expect(frameSrc("/f/T/", "a.html", "1", "?status=rejected#history")).toBe("/f/T/a.html?v=1&status=rejected#history");
    expect(frameSrc("/f/T/", "a.html", "1", "#history")).toBe("/f/T/a.html?v=1#history");
    expect(frameSrc("/f/T/", "a.html", "", "?x=1")).toBe("/f/T/a.html?x=1");
  });
});
