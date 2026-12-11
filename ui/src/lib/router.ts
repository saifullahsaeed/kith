/** URL <-> view-state helpers for the app's routes (react-router drives the URL;
 * these just translate between a path and what's open).
 *
 * The app is a single Workspace with the Control Panel as an overlay; the URL
 * stays in step with what's open so deep links, refresh, and back/forward work:
 *   /                          → home (chat + mind)
 *   /control-panel/<tab>       → the panel open on a tab (e.g. /control-panel/memories)
 *   /tasks/<id>                → Projects. Task pages went with the project board; an old link
 *                                or a saved address lands on the list the board used to live in
 *   /settings/<tab>            → settings on a tab (model | tools | chat | advanced)
 *   /chat/<id>                 → that conversation open, which is where a question he is
 *                                waiting on has to land — the answer is in one chat and
 *                                nowhere else
 *   /messages                  → the inbox open, for a notice with nothing narrower to
 *                                point at (a reach-out, a stall, a session resting itself)
 *   /context                   → the context detail screen, itemised. Its own route rather than
 *                                a panel tab: the Control Panel is everything he *is*, which
 *                                outlives any conversation, and this is about the one on screen.
 */

// The panel's internal tab values. The URL uses these verbatim except for the
// one whose nav label ("Memories") differs from its value ("memory").
const TABS = [
  "overview",
  "lifetime",
  "memory",
  "projects",
  "reminders",
  "schedules",
  "workspace",
] as const;

export type PanelTab = (typeof TABS)[number];

const SLUG_FOR: Partial<Record<PanelTab, string>> = { memory: "memories" };
const TAB_FOR_SLUG: Record<string, PanelTab> = { memories: "memory" };

function tabSlug(tab: PanelTab): string {
  return SLUG_FOR[tab] ?? tab;
}

function slugTab(slug: string): PanelTab | null {
  if (TAB_FOR_SLUG[slug]) return TAB_FOR_SLUG[slug];
  return (TABS as readonly string[]).includes(slug) ? (slug as PanelTab) : null;
}

/** Settings' pages. Model and Tools are separate because they are separate decisions with
 *  separate costs — per token against per search — and each saves on its own.
 *
 * `advanced` is gone, and its thirty-one settings are here instead: `budget`, `context`,
 * `files` and `mcp`. A page called Advanced is where a setting goes when nobody decided where
 * it belongs, and it had grown a second tab strip of its own to cope — seven nested tabs, two
 * of which (Chat, Context) named a page that already existed. The server still groups them the
 * same way; `TUNING_PAGES` in `settings-page.tsx` is the map. */
const SETTINGS_TABS = [
  "model",
  "persona",
  "chat",
  "tools",
  "skills",
  "plugins",
  "mcp",
  "permissions",
  "budget",
  "context",
  "files",
  "cli",
  "updates",
] as const;

export type SettingsTab = (typeof SETTINGS_TABS)[number];

export type Route = {
  panelOpen: boolean;
  tab: PanelTab;
  settingsTab: SettingsTab | null;
  inboxOpen: boolean;
  contextOpen: boolean;
  /** A conversation to open. Notifications need it: "he is waiting on an answer" is useless
   *  if it lands you in whichever chat you happened to have open. */
  conversationId: string | null;
};

/** Read the current URL into the app's view state. */
const HOME: Route = {
  panelOpen: false,
  tab: "overview",
  settingsTab: null,
  inboxOpen: false,
  contextOpen: false,
  conversationId: null,
};

export function parseLocation(pathname: string = window.location.pathname): Route {
  if (pathname.startsWith("/settings")) {
    const slug = pathname.split("/")[2] ?? "";
    const tab = (SETTINGS_TABS as readonly string[]).includes(slug)
      ? (slug as SettingsTab)
      : "model";
    return { ...HOME, settingsTab: tab };
  }
  // A task page from before tasks were the conversation's own: an old alert's link, a bookmark.
  // There is no page to show, so it opens where that task's project lives rather than nowhere.
  if (pathname === "/tasks" || pathname.startsWith("/tasks/")) {
    return { ...HOME, panelOpen: true, tab: "projects" };
  }
  if (pathname.startsWith("/control-panel")) {
    const tab = slugTab(pathname.split("/")[2] ?? "") ?? "overview";
    return { ...HOME, panelOpen: true, tab };
  }
  if (pathname.startsWith("/chat/")) {
    const id = pathname.split("/")[2] ?? "";
    if (id) return { ...HOME, conversationId: decodeURIComponent(id) };
  }
  if (pathname.startsWith("/messages")) {
    return { ...HOME, inboxOpen: true };
  }
  if (pathname.startsWith("/context")) {
    return { ...HOME, contextOpen: true };
  }
  return HOME;
}

export const pathForHome = () => "/";
export const pathForTab = (tab: PanelTab) => `/control-panel/${tabSlug(tab)}`;
export const pathForSettings = (tab: SettingsTab = "model") => `/settings/${tab}`;
export const pathForMessages = () => "/messages";
export const pathForContext = () => "/context";
export const pathForConversation = (id: string) => `/chat/${encodeURIComponent(id)}`;
