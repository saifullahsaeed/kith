import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Markdown } from "@/components/files/markdown";

describe("KaTeX, fetched when a message needs it", () => {
  it("typesets maths once the typesetter has loaded", async () => {
    const { container, findAllByText } = render(
      <Markdown>{"Governed by wavelength ($\\lambda/2$) and channel bandwidth ($c / 2B$)."}</Markdown>,
    );
    // The lazy import resolves, every renderer showing maths re-renders, and the spans are set.
    await findAllByText((_, el) => el?.classList.contains("katex") ?? false);
    expect(container.querySelectorAll(".katex").length).toBe(2);
  });

  it("does not render a typeset island for prose and prices", () => {
    const { container } = render(<Markdown>{"Budget is $5,000–$8,000, and A $\\to$ B."}</Markdown>);
    expect(container.querySelectorAll(".katex").length).toBe(0);
    expect(container.textContent).toContain("A → B");
  });
});
