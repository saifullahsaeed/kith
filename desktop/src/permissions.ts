/**
 * Which permission requests the window grants: the decision on its own, with no Electron in it,
 * so a test can hold it to its word. `hardening.ts` installs it on the session.
 *
 * Two are granted:
 *
 * - **`notifications`**, which the UI asks for to say a reply arrived while you were elsewhere.
 * - **The microphone, for push to talk** — and only on narrow terms, because this renderer shows
 *   HTML and markdown that an agent wrote. Audio and never video; only Kith's own page (the
 *   origin the window was built to load), never a frame inside it or anything it navigated to;
 *   only the main frame. A permission-name check alone would hand the microphone to any page
 *   that ever ended up in this session.
 *
 * Everything else is refused. With no handler at all Electron grants every permission, camera
 * and screen capture included, with no prompt and no record — which is why there is a handler.
 */

/** What a request or a check says about itself, in the shape both of Electron's hooks share. */
export type PermissionAsk = {
  /** The origin asking: `requestingUrl` for a request, `requestingOrigin` for a check. */
  origin: string | undefined;
  isMainFrame: boolean;
  /** For `media`: what is wanted. A check names one type, a request a list. */
  mediaTypes?: ReadonlyArray<string> | undefined;
};

const ALWAYS = new Set(["notifications"]);

export function mayGrant(permission: string, ask: PermissionAsk, ownOrigin: string): boolean {
  if (ALWAYS.has(permission)) return true;
  if (permission !== "media") return false;
  return isAudioOnly(ask.mediaTypes) && ask.isMainFrame && sameOrigin(ask.origin, ownOrigin);
}

/** Audio and nothing else. An empty list is not "nothing asked for": Chromium sends one when it
 *  could not say, and the answer to a request nobody can describe is no. */
function isAudioOnly(types: ReadonlyArray<string> | undefined): boolean {
  return !!types && types.length > 0 && types.every((type) => type === "audio");
}

function sameOrigin(asking: string | undefined, own: string): boolean {
  if (!asking) return false;
  try {
    return new URL(asking).origin === new URL(own).origin;
  } catch {
    return false;
  }
}
