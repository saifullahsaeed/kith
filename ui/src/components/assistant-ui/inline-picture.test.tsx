/**
 * Pictures in the thread: drawn where they are mentioned, and full screen on a click.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent } from "@testing-library/react";

import { MarkdownPicture } from "@/components/assistant-ui/inline-picture";
import { Lightbox } from "@/components/assistant-ui/lightbox";
import { useLightbox } from "@/lib/lightbox";
import { forgetPictures } from "@/lib/picture";
import { render, screen, waitFor } from "@/test/render";

const png = () => new Response(new Uint8Array([137, 80, 78, 71]), { status: 200, headers: { "Content-Type": "image/png" } });

beforeEach(() => {
  forgetPictures();
  useLightbox.getState().hide();
  let made = 0;
  URL.createObjectURL = vi.fn(() => `blob:picture-${(made += 1)}`);
  URL.revokeObjectURL = vi.fn();
  globalThis.fetch = vi.fn(async () => png()) as typeof fetch;
});

afterEach(() => vi.restoreAllMocks());

describe("a picture in a reply", () => {
  it("is one of his files, fetched with the token rather than resolved against the app", async () => {
    render(<MarkdownPicture src="shots/home.png" alt="The home screen" />);
    const img = await screen.findByRole("img", { name: "The home screen" });
    expect(img).toHaveAttribute("src", "blob:picture-1");
    expect(vi.mocked(fetch).mock.calls[0][0]).toContain("/api/workspace/raw?path=shots%2Fhome.png");
  });

  it("is fetched once, however often the thread remounts it", async () => {
    const first = render(<MarkdownPicture src="shots/home.png" alt="Home" />);
    await screen.findByRole("img", { name: "Home" });
    first.unmount();
    render(<MarkdownPicture src="shots/home.png" alt="Home" />);
    // Drawn on the first frame, from what is held, with no loading box in between.
    expect(screen.getByRole("img", { name: "Home" })).toHaveAttribute("src", "blob:picture-1");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("is a link when it is on the web, because the page loads pictures only from the app", () => {
    render(<MarkdownPicture src="https://example.com/a.png" alt="A chart" />);
    expect(screen.getByRole("link", { name: "A chart" })).toHaveAttribute("href", "https://example.com/a.png");
    expect(screen.queryByRole("img", { name: "A chart" })).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("says which file when it cannot be read, and still opens it", async () => {
    globalThis.fetch = vi.fn(async () =>
      new Response(JSON.stringify({ error: "no such file" }), { status: 404 }),
    ) as typeof fetch;
    render(<MarkdownPicture src="shots/gone.png" />);
    const chip = await screen.findByRole("button", { name: /gone\.png/ });
    expect(chip).toHaveAttribute("title", "gone.png: no such file");
  });
});

describe("full screen", () => {
  it("opens on a click and closes on Esc", async () => {
    render(
      <>
        <MarkdownPicture src="shots/home.png" alt="Home" />
        <Lightbox />
      </>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Home/ }));
    const dialog = screen.getByRole("dialog", { name: "Home" });
    expect(dialog).toBeInTheDocument();

    const esc = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    window.dispatchEvent(esc);
    // Taken, so the column behind does not also read it as "put the panel back".
    expect(esc.defaultPrevented).toBe(true);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("offers the Files column for one of his files", async () => {
    render(
      <>
        <MarkdownPicture src="shots/home.png" alt="Home" />
        <Lightbox />
      </>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Home/ }));
    expect(screen.getByRole("button", { name: "Open beside the chat" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Actual size" }));
    expect(screen.getByRole("button", { name: "Fit to the window" })).toHaveAttribute("aria-pressed", "true");
  });
});
