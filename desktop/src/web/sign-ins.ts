/**
 * Sign-ins the browser has watched succeed, kept so the next one costs no rounds.
 *
 * ## What is kept, and why both halves
 *
 * A **login** is a name the model gives a tab — `open(url, login: "admin")` — and it is two things.
 * Its own cookie jar (`persist:kith-login-<name>`, see `web-views`), so "admin" and "member" can be
 * signed in side by side and stay signed in across restarts like the browser's own jar does. And,
 * per site, the steps that signed it in: the fields filled and the button pressed, recorded the
 * first time they worked. The jar is what makes the second visit free; the steps are for the
 * visit after the session ran out or the dev database was seeded again, which on an app being
 * built is most mornings. Eight of his conversations typed the same login by hand.
 *
 * ## Where the secrets go
 *
 * A password typed into a password field is sealed with `safeStorage` — the key lives in the login
 * keychain under Kith's name, the same key Chromium's own cookie store uses — and never written in
 * the clear. Where that is not available the sign-in is not saved, and the model is told why,
 * rather than kept in a form anybody reading the file could use.
 *
 * In the desktop app's own data rather than the server's, because the replay happens here and the
 * key is here: the password never crosses into the Python process or the transcript.
 */

import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

import { app, safeStorage } from "electron";

/** One recorded act of a sign-in, as `Step` has it, with a secret's text sealed. */
export type SavedStep =
  | { kind: "goto"; url: string }
  | { kind: "fill"; by: string; key: string; text?: string; sealed?: string }
  | { kind: "select"; by: string; key: string; option: string }
  | { kind: "click"; role: string; name: string; selector: string }
  | { kind: "press"; key: string }
  | { kind: "wait"; text: string; selector: string; url: string; gone: boolean };

/** A step ready to replay: every text back in the clear. */
export type ReplayStep =
  | { kind: "goto"; url: string }
  | { kind: "fill"; by: string; key: string; text: string; secret: boolean }
  | { kind: "select"; by: string; key: string; option: string }
  | { kind: "click"; role: string; name: string; selector: string }
  | { kind: "press"; key: string }
  | { kind: "wait"; text: string; selector: string; url: string; gone: boolean };

interface SignIn {
  login: string;
  origin: string;
  /** Where the sign-in form was, so a replay on another page of the site knows where to go. */
  url: string;
  steps: SavedStep[];
  saved: string;
}

/** A login's name as the model wrote it, made safe for a partition and a key: "Admin user" → "admin-user". */
export function loginSlug(raw: string): string {
  return String(raw ?? "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
}

let file_ = "";
function file(): string {
  if (!file_) file_ = join(app.getPath("userData"), "browser-sign-ins.json");
  return file_;
}

/** For tests: keep the sign-ins somewhere else. */
export function useFile(path: string): void {
  file_ = path;
}

function readAll(): SignIn[] {
  try {
    if (!existsSync(file())) return [];
    const parsed = JSON.parse(readFileSync(file(), "utf8")) as { signIns?: SignIn[] };
    return Array.isArray(parsed.signIns) ? parsed.signIns : [];
  } catch {
    return [];
  }
}

function writeAll(all: SignIn[]): void {
  mkdirSync(dirname(file()), { recursive: true });
  const temporary = `${file()}.${process.pid}.tmp`;
  writeFileSync(temporary, JSON.stringify({ signIns: all }, null, 2), { mode: 0o600 });
  renameSync(temporary, file());
}

/** The sign-in kept for this login on this site, ready to replay — or null, with why when it
 *  exists and cannot be opened (the key is not available on this machine any more). */
export function savedFor(login: string, origin: string): { steps: ReplayStep[]; url: string } | { why: string } | null {
  const found = readAll().find((one) => one.login === login && one.origin === origin);
  if (!found) return null;
  const steps: ReplayStep[] = [];
  for (const step of found.steps) {
    if (step.kind !== "fill") {
      steps.push(step);
      continue;
    }
    if (step.sealed !== undefined) {
      try {
        steps.push({ kind: "fill", by: step.by, key: step.key, text: safeStorage.decryptString(Buffer.from(step.sealed, "base64")), secret: true });
      } catch {
        return { why: "the password kept for it can no longer be unsealed on this machine" };
      }
    } else {
      steps.push({ kind: "fill", by: step.by, key: step.key, text: step.text ?? "", secret: false });
    }
  }
  return { steps, url: found.url };
}

/** Keep a sign-in that just worked. Answers with why not, when it was not kept. */
export function save(login: string, origin: string, url: string, steps: ReplayStep[]): string {
  const sealed: SavedStep[] = [];
  for (const step of steps) {
    if (step.kind !== "fill") {
      sealed.push(step);
      continue;
    }
    if (!step.secret) {
      sealed.push({ kind: "fill", by: step.by, key: step.key, text: step.text });
      continue;
    }
    if (!safeStorage.isEncryptionAvailable()) {
      return "this machine has no keychain key to seal the password with, so it was not kept";
    }
    sealed.push({ kind: "fill", by: step.by, key: step.key, sealed: safeStorage.encryptString(step.text).toString("base64") });
  }
  const rest = readAll().filter((one) => !(one.login === login && one.origin === origin));
  writeAll([...rest, { login, origin, url, steps: sealed, saved: new Date().toISOString() }]);
  return "";
}

/** Forget one — a sign-in that replays into a refusal is worse than none. */
export function forget(login: string, origin: string): void {
  const all = readAll();
  const rest = all.filter((one) => !(one.login === login && one.origin === origin));
  if (rest.length !== all.length) writeAll(rest);
}

/** What is kept, without the secrets — for the pane to list. */
export function listed(): { login: string; origin: string; saved: string }[] {
  return readAll().map((one) => ({ login: one.login, origin: one.origin, saved: one.saved }));
}
