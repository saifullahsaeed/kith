/** How his `show` reads on its row. */
import { describe, expect, it } from "vitest";

import { describeCall } from "@/lib/tool-language";
import { digestOf } from "@/lib/tool-row";

describe("a show row", () => {
  it("names what he put in front of you, inside the project as relative paths", () => {
    const row = describeCall("show", { files: ["/Users/me/Kith/shop/shots/home.png"] }, "/Users/me/Kith/shop");
    expect(`${row.verb} ${row.subject}`).toBe("showed you shots/home.png");
  });

  it("says where each went", () => {
    expect(digestOf("show", {}, { in_chat: ["a.png", "b.png"], beside_chat: ["r.md"] })).toBe(
      "2 pictures · 1 file beside the chat",
    );
    expect(digestOf("show", {}, { not_opened: ["r.md"], why: "no window" })).toBe("1 file not opened");
  });
});
