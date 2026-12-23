/**
 * What the interface holds, named — and what each kind of change makes stale.
 *
 * This is the piece the app did not have. There was a push channel saying "tasks changed" and
 * seven widgets subscribed to it, and each one then refetched *its own* endpoint into *its own*
 * `useState`. So a turn that filed three tasks fired three events, and each event ran the board's
 * refetch, the project page's refetch and the task detail's refetch separately, none of them deduping
 * against another or against a request already in flight. Meanwhile eleven other widgets ignored
 * the channel entirely and polled on clocks between 1.2 and 30 seconds, which is why one part of
 * the screen could agree with the server and the part beside it not.
 *
 * A cache fixes both halves at once, but only if there is one place that says which cached thing a
 * change invalidates. That place is `STALE_ON` below. Adding a widget is then a `useQuery` with a
 * key from here; adding a *kind* is a line here; and nothing anywhere owns a timer.
 *
 * Keys are arrays because a prefix invalidates everything under it: invalidating `["workingOn"]`
 * reaches `["workingOn", id]` for every chat without anyone listing the ids. That property is what lets these stay this short.
 */

import type { ChangeKind } from "@/lib/backend/events";

/** Every key the app fetches under. One factory, so a typo is a type error rather than a miss. */
export const keys = {
  /** What he last asked you to look at, if anything. */
  showing: () => ["showing"] as const,
  /** One canvas's index and file versions. Stale on `canvas`, by prefix. */
  canvas: (slug: string) => ["canvas", slug] as const,
  /** What leads where on a canvas. Under `["canvas"]`: a changed file can change its links. */
  canvasLinks: (slug: string) => ["canvas", slug, "links"] as const,
  /** The screens that say something. */
  canvasSaid: (slug: string, query: string) => ["canvas", slug, "said", query] as const,
  /** Every canvas, as the list answers. */
  canvases: () => ["canvases"] as const,
  /** Where a canvas's frames load from: a saved canvas's slug, or a temporary view (`canvasKey`)
   *  and the project its relative paths are in. Not under `["canvas"]`: a ticket names the
   *  canvas, not what is in it, so a `canvas` change does not make it stale. */
  canvasTicket: (target: string, project: number | null = null) => ["canvasTicket", target, project] as const,
  /** One artboard's `data-props` (Tweaks), at a version of its file. Not under `["canvas"]`: a
   *  version's props cannot change, and a new version is a new key, so a `canvas` change (every
   *  drag and every tweak saved) has nothing here to refetch. */
  canvasProps: (slug: string, file: string, version: string) => ["canvasProps", slug, file, version] as const,
  /** The control panel's snapshot — everything `GET /api/brain` answers with. */
  brain: () => ["brain"] as const,
  /** Names and statuses only. The conversations panel groups by project and needs nothing else;
   *  `brain()` is the whole database and is a third of a megabyte. */
  projects: () => ["projects"] as const,
  /** The lifetime event log, as pages (`useInfiniteQuery` over `fetchTimelinePage`). A second
   *  endpoint, so a second key — one key must mean one shape, and an infinite query's shape is
   *  its pages, so nothing else may sit under this one. The change map below invalidates by the
   *  `["timeline"]` prefix, which reaches it. */
  timeline: () => ["timeline", "pages"] as const,
  /** What is installed, and what each plugin decided/offers. */
  plugins: () => ["plugins"] as const,
  /** Only the tabs, which is what the layout needs and is a much smaller answer. */
  pluginSurfaces: () => ["plugins", "surfaces"] as const,
  /** What one plugin is holding. Invalidated by `plugin_state` and nothing else. */
  /** What one plugin is holding, in one conversation. Keyed by both, because a plugin scoped
   *  per-conversation genuinely holds different things in each and one key must mean one shape. */
  pluginState: (plugin: string, conversation: string) =>
    ["plugins", "state", plugin, conversation] as const,
  /** What a surface is being asked. Keyed by conversation only — a renderer delivers every
   *  pending call for the chat it is showing, whichever plugin asked. */
  pluginCalls: (conversation: string) => ["plugins", "calls", conversation] as const,
  /** Separate from `pluginCalls` so the frame's collector and the app's do not share a cache
   *  entry — they ask the same route for different kinds and claim what they are handed. */
  pluginHostCalls: (conversation: string) => ["plugins", "calls", "host", conversation] as const,
  /** What one conversation's next turn would send, itemised — the Context panel's breakdown.
   *
   *  Keyed by conversation and not global, for the same reason `conversation` is: two panes can
   *  have two chats' context open at once, and one key must mean one shape. */
  contextDetail: (conversation: string) => ["context", conversation] as const,
  /** The history list.
   *
   * Keyed by the active conversation as well as the page size, because the answer genuinely differs
   * by it: opening one moves it to the top of the list and starting one adds it. A key that says so
   * gets the right list from cache when you go back to a conversation instead of refetching for it. */
  conversations: (limit: number, activeId: string) => ["conversations", limit, activeId] as const,
  /** The inbox. */
  messages: () => ["messages"] as const,
  /** What he is doing, as a status rather than as the line-by-line feed. */
  activityStatus: () => ["activity", "status"] as const,
  /** The feed's backlog — the snapshot a window opens with, before the stream takes over. */
  activityRecent: () => ["activity", "recent"] as const,
  /** Mode, pending requests and standing grants, together as the endpoint answers them. */
  permissions: () => ["permissions"] as const,
  /** `GET /api/setup`: the connection, provider choices and readiness checks. Asked once at
   *  launch (`useSetup` seeds it) and read from here by Settings, so opening it is instant. */
  setup: () => ["setup"] as const,
  /** `GET /api/tuning`: every knob with its value, for the settings pages and their badges. */
  tuning: () => ["tuning"] as const,
  /** What is queued for this conversation's running turn, not yet delivered. */
  steers: (conversationId: string) => ["steers", conversationId] as const,
  /** The question this conversation is waiting on, if any. */
  question: (conversationId: string) => ["question", conversationId] as const,
  /** Long-running work started from this conversation. */
  processes: (conversationId: string) => ["processes", conversationId] as const,
  /** This conversation's terminals, and the same long-running work, as the Terminal panel lists it. */
  terminals: (conversationId: string) => ["terminals", conversationId] as const,
  /** The agents under one conversation, nested, with the chain above it — `GET …/agents`. Keyed by
   *  the conversation asked about, because the answer is that conversation's subtree: the sidebar
   *  asks about a root, an agent's own page about itself. */
  agentTree: (conversationId: string) => ["agentTree", conversationId] as const,
  /** One conversation's stored messages — what opening it needs. */
  conversation: (id: string) => ["conversation", id] as const,
  /** Standing jobs only. The Work panel is open the whole time and needs nothing else. */
  schedules: () => ["schedules"] as const,
  update: () => ["update"] as const,
  /** Which conversations have a turn running right now. */
  liveTurns: () => ["turns", "live"] as const,
  /** This conversation's own task list — `GET /api/chat/<id>/working-on`. */
  workingOn: (conversationId: string) => ["workingOn", conversationId] as const,
  /** One folder's listing in his workspace. */
  workspace: (path: string) => ["workspace", path] as const,
  /** One file's text, for the Files screen's preview. Under `workspace` so the same `workspace`
   *  change that refreshes the folder refreshes the file he just wrote; a file path is never a
   *  folder path, so it cannot collide with a listing. */
  workspaceFile: (path: string) => ["workspace", path, "content"] as const,
  /** What the ⌘K palette found in his folder for one query — names and lines inside files. Its own
   *  root rather than under `workspace`: the palette reads every `["workspace", path]` entry as a
   *  folder listing, and a search answer is not one. Made stale by the same `workspace` change. */
  workspaceSearch: (query: string) => ["workspace-search", query] as const,
} as const;

/** A key prefix — what `invalidateQueries` matches on. */
type Prefix = readonly (string | number | null)[];

/**
 * One thing a change makes stale.
 *
 * A bare prefix is the whole family: every conversation's transcript, every project's board. A
 * `{ scoped }` prefix is one whose *next* segment is a conversation id, and it says so because a
 * change carries the conversation it happened in — so the one that moved can be invalidated
 * without touching the rest.
 *
 * The distinction was missing and it was expensive. `turn` listed `["conversation"]`, and a turn
 * fires two of them (one when it starts, one when it ends), so any reply in any chat marked
 * **every** chat's stored transcript stale. With the default 60s `staleTime` on top, a chat you
 * opened a minute ago was always refetched — measured at 4.5MB and 3,000 parts for a forty-turn
 * conversation, on every visit.
 *
 * Scoped entries fall back to the bare prefix when the change names no conversation, which is the
 * honest answer for a change about the machine rather than about one chat.
 */
export type Stale = Prefix | { scoped: Prefix };

/**
 * Which keys a kind of change makes stale.
 *
 * Written as prefixes and deliberately generous. A `project` event invalidates the history list
 * because a conversation group is named after a project, and getting that wrong is not a crash —
 * it is a panel that shows a project's old name until something else happens to move, which is
 * exactly the class of bug this whole change exists to end. Refetching one list too many costs a
 * request; refetching one too few costs trust in the screen.
 *
 * Every kind in `ChangeKind` must appear here, and `test_every_kind_reaches_the_cache` in
 * `use-live.test.ts` asserts it: a kind with no entry is a change nothing responds to, which reads
 * from the interface as a feature that is merely quiet.
 */
export const STALE_ON: Record<ChangeKind, Stale[]> = {
  // He put something in front of you. `use-showing` fetches it and opens it.
  showing: [["showing"]],
  // A turn starting or finishing changes what he is doing and what he is working through.
  turn: [
    ["activity", "status"],
    ["workingOn"],
    ["turns", "live"],
    ["conversations"],
    // The stored transcript grows by a turn, so a conversation opened from cache after one
    // finished would be missing the reply — but only *that* conversation's. Scoped, because a
    // bare prefix here made every open chat refetch its whole transcript every time any chat
    // said anything, which is the single most expensive thing this table can do.
    { scoped: ["conversation"] },
    /* And what that turn did to the window.
     *
     * The Context panel is the one reading that is *only* true at a moment: every turn adds to
     * the window and a fold empties part of it. It held its own `useState` and fetched once on
     * mount, so it froze at whatever the numbers were when you opened it and went on showing
     * them, confidently, for the rest of the session. Scoped for the same reason the transcript
     * is — this is a per-conversation report and one chat's turn does not restate another's. */
    { scoped: ["context"] },
    /* A turn starting or ending in an agent is that agent going live or quiet, which its tree
     * draws as a dot — and the tree is asked about from the root and from every agent's own page,
     * so no one conversation id names every copy. Whole family: there are a handful at most. */
    ["agentTree"],
  ],
  // A conversation's task list moved — its `tasks` call. Scoped: the change names the conversation
  // whose list it is, and no other chat's list changed with it.
  task: [{ scoped: ["workingOn"] }],
  // A project's name and status reach the board and the history panel's groups.
  project: [["brain"], ["projects"], ["conversations"], ["timeline"]],
  // The inbox badge, and the board's own count of what is waiting on you.
  message: [["messages"], ["brain"], ["timeline"]],
  process: [{ scoped: ["processes"] }, { scoped: ["terminals"] }],
  workspace: [["workspace"], ["workspace-search"]],
  // The panel marks which conversation is blocked on you, so a question opening or being answered
  // changes the list as much as it changes the card.
  question: [{ scoped: ["question"] }, ["conversations"]],
  permission: [["permissions"]],
  // A standing job moving its next-fire time. The Work panel counts down to it, so a countdown
  // nobody refreshed would sit on "due" from the moment it rolled over.
  schedule: [["brain"], ["schedules"]],
  // Queued, delivered, or taken back — all three change what the thread is showing.
  steer: [{ scoped: ["steers"] }],
  // Install, enable, disable, upgrade, uninstall — a plugin can change what tabs exist, what
  // tools exist and what skills exist at once, so this invalidates all three. Deliberately
  // coarse *and* deliberately rare, which is why state writes get their own key below rather
  // than riding this one: `/api/skills` walks the folder tree, and paying for that at a
  // surface's write cadence is the whole reason the two are separate kinds.
  plugin: [["plugins"], ["mcp"], ["skills"]],
  // Only what a plugin is holding. Nothing else refetches.
  plugin_state: [["plugins", "state"]],
  // And only what is being asked of one. Narrow on purpose: a call opening and closing is the
  // most frequent event in this subsystem, and it must not drag the skills list behind it.
  plugin_call: [["plugins", "calls"]],
  /* An agent started, reported, asked, stopped or closed, or mail reached one. Every tree, because
   * the change names the session it happened in and a tree is cached under whichever conversation
   * asked for it — the root's sidebar row, an agent's breadcrumbs, the title bar's dialog. And the
   * list, because each chat row carries how many agents are open and working under it. And every
   * task list, because a task or step handed to an agent shows that agent's state beside it, and
   * the change names where the agent moved rather than whose list it sits on. */
  agents: [["agentTree"], ["conversations"], ["workingOn"]],
  /* A canvas's files or index changed on disk. The change names no canvas, so every cached one
   * goes stale: a pane is showing one or two, and a refetch of the index is a small read. */
  canvas: [["canvas"], ["canvases"]],
};
