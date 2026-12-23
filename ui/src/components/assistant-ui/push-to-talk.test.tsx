/**
 * Push to talk in a real chat pane: the mic button, the strip, the words in the box, the send.
 *
 * The machine underneath has its own tests (`lib/voice/talk.test.ts`) for every edge; these hold
 * the wiring to its word — that the button is in the composer, that what is heard goes to the
 * server with the conversation named, lands in *this* composer, and is sent the way the send
 * button sends. The microphone is faked; the server is a stubbed `fetch`.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { act, fireEvent, render, screen, waitFor } from "@/test/render";
import { ConfirmProvider } from "@/components/ui/confirm";
import { ChatPane } from "@/components/chat/chat-pane";
import { useLayout } from "@/components/shell/layout/store";
import { pane } from "@/components/shell/layout/tree";
import { OpenConversation } from "@/lib/open-conversation";
import { setVoiceServedForTest } from "@/lib/voice/served";
import type { Recording } from "@/lib/voice/talk";

const mic = vi.hoisted(() => ({ open: vi.fn() }));
vi.mock("@/lib/voice/recorder", () => ({ openMic: mic.open }));

const WAV = new Blob(["RIFF"], { type: "audio/wav" });

function recording(): Recording {
  return {
    device: "MacBook Pro Microphone",
    level: () => 0.2,
    stop: async () => ({ audio: WAV, ms: 2_000, peak: 0.2 }),
    cancel: () => {},
  };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function detail() {
  return {
    id: "c1",
    title: "voice",
    sessionId: "s1",
    createdAt: "",
    updatedAt: "",
    messageCount: 1,
    lastSaid: "",
    transcript: "",
    projectId: null,
    working: false,
    waiting: false,
    parentId: null,
    agentName: "",
    agentState: "",
    agents: 0,
    agentsWorking: 0,
    turnCount: 1,
    windowStart: 0,
    hasMore: false,
    timeline: [{ role: "assistant", parts: [{ kind: "text", text: "Ready when you are." }], at: "" }],
  };
}

type Call = { url: string; method: string; body: BodyInit | null | undefined; headers: Headers };

/** A turn in flight, as `/attach` streams one: the thread shows him working. */
function running() {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(
        new TextEncoder().encode("\n" + JSON.stringify({ type: "delta", role: "text", text: "Working on it" }) + "\n"),
      );
    },
  });
  return new Response(stream, { status: 200, headers: { "X-Kith-Turn": "t1" } });
}

function server(heard: string | { error: string; status: number } = "open thread.tsx", { live = false } = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? "GET", body: init?.body, headers: new Headers(init?.headers) });
    if (url.startsWith("/api/voice/transcribe")) {
      return typeof heard === "string"
        ? json({ text: heard, model: "test/model", ms: 900, seconds: 2 })
        : json({ error: heard.error }, heard.status);
    }
    if (url.includes("/attach")) return live ? running() : new Response(null, { status: 204 });
    if (url.includes("/checkpoints")) return json({ checkpoints: [] });
    if (url.endsWith("/api/chat/live")) return json({ conversations: live ? ["c1"] : [] });
    if (url.endsWith("/api/chat/c1/steer")) return json({ steering: true });
    if (url === "/api/chat" && init?.method === "POST") return new Response("", { status: 200 });
    if (url.includes("/api/conversations/c1/agents")) return json({ agents: [] });
    if (url.includes("/api/conversations/c1")) return json(detail());
    return json({});
  });
  return calls;
}

function open() {
  render(
    <ConfirmProvider>
      <OpenConversation.Provider value={vi.fn()}>
        <ChatPane conversationId="c1" uid="tab-voice" active />
      </OpenConversation.Provider>
    </ConfirmProvider>,
  );
}

/** From the keyboard or VoiceOver the mic button gets a click with no pointer under it
 *  (`detail: 0`): one starts it, the next sends. */
async function talk() {
  const button = await screen.findByRole("button", { name: "Talk to Kith" });
  fireEvent.click(button, { detail: 0 });
  await screen.findByText("Listening");
  fireEvent.click(screen.getByRole("button", { name: "Stop and send" }), { detail: 0 });
}

function box(): HTMLElement {
  const editor = document.querySelector<HTMLElement>(".ProseMirror");
  if (!editor) throw new Error("no composer");
  return editor;
}

beforeEach(() => {
  useLayout.setState({ tree: pane([{ surface: "chat", conversationId: "c1" }]), focused: "" });
  mic.open.mockReset();
  mic.open.mockImplementation(async () => recording());
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("push to talk in the composer", () => {
  it("sends what was heard to the server as WAV, naming this conversation for its words", async () => {
    const calls = server();
    open();
    await talk();
    await waitFor(() => expect(calls.some((call) => call.url.startsWith("/api/voice/transcribe"))).toBe(true));
    const sent = calls.find((call) => call.url.startsWith("/api/voice/transcribe"))!;
    expect(sent.method).toBe("POST");
    expect(sent.url).toBe("/api/voice/transcribe?conversation=c1");
    expect(sent.headers.get("Content-Type")).toBe("audio/wav");
    expect(sent.body).toBe(WAV);
  });

  it("puts the words in the box where you can read them, then sends them", async () => {
    const calls = server("open thread.tsx");
    open();
    await talk();
    await waitFor(() => expect(box()).toHaveTextContent("open thread.tsx"));
    expect(screen.getByText("Sending")).toBeInTheDocument();
    await waitFor(
      () => expect(calls.some((call) => call.url === "/api/chat" && String(call.body).includes("open thread.tsx"))).toBe(true),
      { timeout: 3_000 },
    );
  });

  it("while he is working, the words steer the turn — they never start a new one, which would end his", async () => {
    const calls = server("check the dyno panel too", { live: true });
    open();
    await screen.findByText("Working on it");
    await talk();
    await waitFor(() => expect(calls.some((call) => call.url === "/api/chat/c1/steer")).toBe(true), { timeout: 3_000 });
    expect(calls.some((call) => call.url === "/api/chat" && call.method === "POST")).toBe(false);
    expect(calls.some((call) => call.url.endsWith("/stop"))).toBe(false);
  });

  it("Esc during the countdown keeps the words in the box and sends nothing", async () => {
    const calls = server("open thread.tsx");
    open();
    await talk();
    await screen.findByText("Sending");
    fireEvent.keyDown(window, { key: "Escape", code: "Escape" });
    expect(await screen.findByText(/Not sent/)).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    expect(calls.some((call) => call.url === "/api/chat")).toBe(false);
    expect(box()).toHaveTextContent("open thread.tsx");
  });

  it("a refused microphone says where to allow it, and nothing is recorded", async () => {
    const calls = server();
    mic.open.mockImplementation(async () => {
      throw new DOMException("Permission denied by system", "NotAllowedError");
    });
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Talk to Kith" }), { detail: 0 });
    expect(await screen.findByRole("alert")).toHaveTextContent("Privacy & Security → Microphone");
    // Nothing was sent to be transcribed. (What voice is on offer is asked of the server, once.)
    expect(calls.some((call) => call.url.startsWith("/api/voice/transcribe"))).toBe(false);
  });

  it("voice input turned off in the settings is no mic button at all", async () => {
    server();
    open();
    expect(await screen.findByRole("button", { name: "Talk to Kith" })).toBeInTheDocument();
    act(() =>
      setVoiceServedForTest({
        available: true,
        voices: [],
        default: "",
        line: false,
        hear: false,
        connected: true,
        models: { hear: "", speak: "x/tts", call: "x/rt" },
      }),
    );
    expect(screen.queryByRole("button", { name: "Talk to Kith" })).toBeNull();
    act(() => setVoiceServedForTest(null));
  });

  it("the server's reason is what a failed transcription shows", async () => {
    server({ error: "Voice goes through OpenRouter, and this install isn't connected to OpenRouter.", status: 409 });
    open();
    await talk();
    expect(await screen.findByRole("alert")).toHaveTextContent("isn't connected to OpenRouter");
  });

  it("holding right ⌥ is the same as holding the button", async () => {
    server();
    open();
    await screen.findByRole("button", { name: "Talk to Kith" });
    fireEvent.keyDown(window, { key: "Alt", code: "AltRight", altKey: true });
    expect(await screen.findByText("Listening")).toBeInTheDocument();
    expect(screen.getByText(/let go to send/)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape", code: "Escape" });
    await waitFor(() => expect(screen.queryByText("Listening")).toBeNull());
  });
});
