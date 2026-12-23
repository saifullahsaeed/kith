import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Bell, Check, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { inputClass } from "@/components/ui/input";
import {
  fetchNotifyLevel,
  patchServerConfig,
  sendTestNotification,
  setNotifyLevel,
  type ConnectionState,
  type NotifyState,
  type ServerConfig,
} from "@/lib/backend";
import { TuningPage } from "@/components/settings/tuning-page";
import type { TunableGroup } from "@/lib/backend";
import { NO_TALK_KEY, setTalkKey, subscribeTalkKey, TALK_KEYS, talkKey } from "@/lib/voice/keys";
import { PAUSES, setVoicePrefs, subscribeVoicePrefs, SYSTEM_VOICE, voicePrefs, type Pause } from "@/lib/voice/prefs";
import { refreshVoiceServed, useVoiceServed } from "@/lib/voice/served";
import { retryServerVoice, say } from "@/lib/voice/speaker";
import { setBrowserMuted, useBrowserMuted } from "@/lib/browser-sound";
import { cn } from "@/lib/utils";


/**
 * How he thinks, as opposed to where — reply length, reasoning, and who he is.
 *
 * Separate from the Model tab because these are the settings that outlive a model:
 * swapping providers shouldn't disturb the persona, and editing the persona shouldn't
 * make anyone re-validate a key. They were all one dialog before, which meant every
 * change went through a single Save and touched everything.
 *
 * The context window is shown only for a local model, because that is the only place
 * it does anything: `num_ctx` goes to Ollama and is absent from the OpenAI-compatible
 * request entirely. Offering it to a cloud user would be a control that silently does
 * nothing, over a number that is in fact a fixed property of the model they chose.
 * Locally it is the opposite — among the most consequential settings here, since Ollama
 * picks a small window unless told otherwise and then truncates without saying so.
 */
export function ChatTab({
  config,
  connection,
  onSave,
  voiceModels,
  onTuningSaved,
}: {
  config: ServerConfig;
  connection: ConnectionState;
  onSave: (config: ServerConfig) => void;
  /** The server's `voice` group of settings: which models hear him and speak for him. */
  voiceModels: TunableGroup[];
  onTuningSaved: () => void;
}) {
  const local = connection.kind === "ollama";
  const [draft, setDraft] = useState(config);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  const dirty =
    (local && draft.numCtx !== config.numCtx) ||
    draft.numPredict !== config.numPredict ||
    draft.think !== config.think;

  function edit(patch: Partial<ServerConfig>) {
    setDraft((current) => ({ ...current, ...patch }));
    setSaved(false);
    setError("");
  }

  async function save() {
    setSaving(true);
    setError("");
    try {
      const server = await patchServerConfig({
        // Sent only where it applies, so a cloud user's stored value is never
        // rewritten by a page that wasn't showing it to them.
        ...(local ? { numCtx: positiveOr(draft.numCtx, config.numCtx) } : {}),
        numPredict: predictOr(draft.numPredict, config.numPredict),
        think: draft.think,
      });
      // The persona stays a local override; everything else comes back from the server.
      onSave(server);
      setSaved(true);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-6">
      <section>
        <div className="mb-3">
          <h2 className="text-sm font-semibold">{local ? "Room to think" : "Reply length"}</h2>
          <p className="text-muted-foreground text-xs">
            {local
              ? "Ollama picks a small window unless you set one, then truncates without " +
                "saying so. A turn can run forty rounds carrying tool output, so this is " +
                "what keeps him coherent to the end of one."
              : "His context window comes from the model itself — see the Model tab. " +
                "There's nothing to set here."}
          </p>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {local ? (
            <Field label="Context window (tokens)">
              <input
                type="number"
                className={inputClass}
                value={draft.numCtx}
                onChange={(event) => edit({ numCtx: Number(event.target.value) })}
              />
            </Field>
          ) : null}
          <Field label="Longest single reply (-1 lets the model decide)">
            <input
              type="number"
              className={inputClass}
              value={draft.numPredict}
              onChange={(event) => edit({ numPredict: Number(event.target.value) })}
            />
          </Field>
        </div>
        <label className="mt-4 flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-[var(--kith)]"
            checked={draft.think}
            onChange={(event) => edit({ think: event.target.checked })}
          />
          <span>
            <span className="block text-sm font-medium">Let him reason before answering</span>
            <span className="text-muted-foreground block text-xs">
              Slower and costs more tokens. On a model that reasons well, it's the difference
              between a plan and a guess.
            </span>
          </span>
        </label>
      </section>

      <section>
        <div className="mb-3">
          <h2 className="text-sm font-semibold">Push to talk</h2>
          <p className="text-muted-foreground text-xs">
            Hold the key anywhere in the window, speak, and let go: the words land in the chat in
            front and send a moment later. Esc cancels. Pressing another key with it is an ordinary
            shortcut, not a recording.
          </p>
        </div>
        <TalkKey />
      </section>

      <section>
        <div className="mb-3">
          <h2 className="text-sm font-semibold">Voice mode</h2>
          <p className="text-muted-foreground text-xs">
            The button beside the mic, <code>/voice</code>, or saying “voice mode”: the box steps
            aside and you are on a call with him. He hears you as you speak and answers at once.
            What you ask for he gets on with, a correction steers what he is doing, and he tells
            you when it is done; talk over him and he stops. “Allow” and “deny” answer a
            permission, “goodbye” ends the call. Without an OpenRouter connection, or with the live
            call model left blank below, it is the slower way instead: a pause sends what you
            said, and the start of his reply is read back.
          </p>
        </div>
        <VoiceModeChoices />
      </section>

      {/* Which models do the hearing and the speaking — the server's own settings, drawn by the
          same component as every other page of them, with its own save bar. Saved, the window
          asks again what voice is on offer, so a model blanked here takes its button away (and
          one filled in brings it back) without a reload. */}
      {voiceModels.length ? (
        <TuningPage
          groups={voiceModels}
          bare
          onSaved={() => {
            onTuningSaved();
            retryServerVoice();
            refreshVoiceServed();
          }}
        />
      ) : null}

      <BrowserSound />

      <section>
        <div className="mb-3">
          <h2 className="text-sm font-semibold">When he may interrupt you</h2>
          <p className="text-muted-foreground text-xs">
            Every message is kept whatever you pick — this decides which of them light the badge and
            reach your desktop. Quieter never means you don&apos;t find out.
          </p>
        </div>
        <NotifyLevel />
      </section>

      {error ? <p className="text-destructive text-sm">{error}</p> : null}

      {/* Shown when it has something to say. The voice models above save through their own bar,
          and a standing "Nothing to save." under an unsaved model read as a contradiction. */}
      {dirty || saving || saved ? (
        <div className="flex items-center gap-3 border-t pt-4">
          <span className="text-muted-foreground text-xs">
            {dirty ? "Unsaved change to reply length or reasoning." : "Saved."}
          </span>
          <div className="flex-1" />
          <Button onClick={save} disabled={!dirty || saving}>
            {saving ? <Loader2 className="size-4 animate-spin" /> : null}
            {saving ? "Saving…" : "Save"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="grid gap-1.5">
      <span className="text-muted-foreground text-xs">{label}</span>
      {children}
    </label>
  );
}

/**
 * Which key talks.
 *
 * Kept in this window rather than on the server, and saved as it is picked rather than with the
 * button below: it is about this keyboard, not about him, and a key you have to press Save to
 * try is a key you cannot try.
 */
function TalkKey() {
  const chosen = useSyncExternalStore(subscribeTalkKey, talkKey, () => NO_TALK_KEY);
  const options = [...TALK_KEYS.map((one) => ({ value: one.code as string, label: one.name })), { value: NO_TALK_KEY, label: "Off" }];
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div role="radiogroup" aria-label="Talk key" className="border-border/60 bg-muted flex flex-wrap gap-0.5 rounded-[10px] border p-0.5">
        {options.map((option) => (
          <button
            key={option.value || "off"}
            type="button"
            role="radio"
            aria-checked={option.value === chosen}
            onClick={() => setTalkKey(option.value)}
            className={cn(
              "h-7 rounded-lg px-3 text-ui-sm transition-colors",
              option.value === chosen
                ? "bg-background text-foreground shadow-[0_1px_2px_oklch(0_0_0/6%)]"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {option.label}
          </button>
        ))}
      </div>
      <span className="text-muted-foreground text-xs">
        {chosen ? "Takes effect at once." : "Off — the mic button in the composer still works."}
      </span>
    </div>
  );
}

/**
 * How voice mode listens and speaks. Kept in this window and saved as it is picked, like the
 * talk key and for the same reason.
 */
function VoiceModeChoices() {
  const prefs = useSyncExternalStore(subscribeVoicePrefs, voicePrefs, voicePrefs);
  // Shared with the composer's buttons, and asked again each time this page opens: what is on
  // offer follows the voice models below and the connection on another page.
  const served = useVoiceServed();
  useEffect(() => refreshVoiceServed(), []);

  /** A live call can be placed, so the settings that only shape the slower way are not shown. */
  const live = Boolean(served?.line);
  const his = served?.available ? served.voices : [];
  const chosen = prefs.voice === SYSTEM_VOICE || his.includes(prefs.voice) ? prefs.voice : (his[0] ?? SYSTEM_VOICE);
  const voiceOptions = [
    ...his.map((name) => ({ value: name, label: name.charAt(0).toUpperCase() + name.slice(1) })),
    { value: SYSTEM_VOICE, label: "This Mac’s" },
  ];
  /** The sample being played, so a second click replaces it rather than talking over it. */
  const heard = useRef<AbortController | null>(null);
  useEffect(() => () => heard.current?.abort(), []);
  const pauseOptions = (Object.keys(PAUSES) as Pause[]).map((value) => ({ value, label: PAUSES[value].name }));

  return (
    <div className="grid gap-4">
      <label className="flex cursor-pointer items-start gap-3">
        <input
          type="checkbox"
          className="mt-0.5 size-4 accent-[var(--kith)]"
          checked={prefs.speak}
          onChange={(event) => setVoicePrefs({ speak: event.target.checked })}
        />
        <span>
          <span className="block text-sm font-medium">{live ? "Say what came of each turn" : "Read his replies out"}</span>
          <span className="text-muted-foreground block text-xs">
            {live
              ? "When he finishes, he tells you the gist; the whole reply is on screen. Off, he still answers you and says when he needs you, and tells you what he found only if you ask."
              : "The opening of each reply, and anything he asks you. Code, tables and long lists stay on screen. Off, voice mode only listens."}
          </span>
        </span>
      </label>

      {prefs.speak && !live ? (
        <div className="grid gap-1.5">
          <span className="text-muted-foreground text-xs">His voice</span>
          <div className="flex flex-wrap items-center gap-2">
            <Segmented label="His voice" options={voiceOptions} value={chosen} onChange={(voice) => setVoicePrefs({ voice })} />
            <button
              type="button"
              className="text-muted-foreground hover:text-foreground text-xs underline-offset-2 hover:underline"
              onClick={() => {
                heard.current?.abort();
                heard.current = new AbortController();
                void say("This is how I sound when I read a reply back to you.", chosen, heard.current.signal);
              }}
            >
              Hear it
            </button>
          </div>
          <span className="text-muted-foreground text-xs">
            {served && !served.available
              ? served.connected
                ? "No text-to-speech model is set below, so replies are read in this Mac’s voice."
                : "His own voices come through OpenRouter, which this install isn't connected to."
              : "His own voices are made on OpenRouter, about half a cent a reply on the default model. This Mac’s is free and works offline."}
          </span>
        </div>
      ) : null}

      <div className="grid gap-1.5">
        <span className="text-muted-foreground text-xs">
          {live ? "How long a pause before he answers" : "How long a pause ends what you were saying"}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented label="Pause" options={pauseOptions} value={prefs.pause} onChange={(pause) => setVoicePrefs({ pause })} />
          <span className="text-muted-foreground text-xs">Takes effect the next time voice mode starts.</span>
        </div>
      </div>

      {prefs.speak || live ? (
        <label className="flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            className="mt-0.5 size-4 accent-[var(--kith)]"
            checked={prefs.interrupt}
            onChange={(event) => setVoicePrefs({ interrupt: event.target.checked })}
          />
          <span>
            <span className="block text-sm font-medium">Talking over him stops him</span>
            <span className="text-muted-foreground block text-xs">
              The microphone stays open while he speaks, with his own voice cancelled out of it.
              If he keeps cutting himself off through speakers, turn this off: the microphone is
              then shut while he speaks, and Esc stops him.
            </span>
          </span>
        </label>
      ) : null}
    </div>
  );
}

function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="border-border/60 bg-muted flex flex-wrap gap-0.5 rounded-[10px] border p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          aria-checked={option.value === value}
          onClick={() => onChange(option.value)}
          className={cn(
            "h-7 rounded-lg px-3 text-ui-sm transition-colors",
            option.value === value
              ? "bg-background text-foreground shadow-[0_1px_2px_oklch(0_0_0/6%)]"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/** The built-in browser's sound, for all of it at once. Saved by the app itself the moment it is
 *  flipped — not part of this page's Save — and the same switch as the speaker in the browser's
 *  header. Absent outside the desktop app, which has no browser to silence. */
function BrowserSound() {
  const muted = useBrowserMuted();
  if (muted === null) return null;
  return (
    <section>
      <div className="mb-3">
        <h2 className="text-sm font-semibold">Browser sound</h2>
        <p className="text-muted-foreground text-xs">
          For every tab in his browser, in every chat — pages he opens while you watch something or
          take a call. Stays as you leave it.
        </p>
      </div>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={muted}
          onChange={(event) => void setBrowserMuted(event.target.checked)}
        />
        <span>
          <span className="block text-sm font-medium">Mute the browser</span>
          <span className="text-muted-foreground block text-xs">
            Takes effect at once, on tabs already open too.
          </span>
        </span>
      </label>
    </section>
  );
}

function positiveOr(value: number, fallback: number): number {
  return Number.isInteger(value) && value > 0 ? value : fallback;
}

function predictOr(value: number, fallback: number): number {
  return Number.isInteger(value) && (value > 0 || value === -1) ? value : fallback;
}

/**
 * How much of what he writes is allowed to reach you.
 *
 * Its own control rather than a checkbox, because the useful answer is not on/off. He writes
 * a lot while working — a note per step — and that commentary used to arrive with the same
 * weight as "I'm stuck and I've set this aside", which meant the second was buried in the
 * first and the only remedy was to stop looking.
 */
function NotifyLevel() {
  const [state, setState] = useState<NotifyState | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchNotifyLevel()
      .then(setState)
      .catch(() => {});
  }, []);

  if (!state) return null;

  return (
    <div className="space-y-1.5">
      {state.levels.map((option) => (
        <button
          key={option.value}
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setState({ ...state, level: option.value });
            void setNotifyLevel(option.value)
              .then(setState)
              .catch(() => {})
              .finally(() => setBusy(false));
          }}
          className={`flex w-full items-start gap-2.5 rounded-xl border p-3 text-left transition-colors ${
            state.level === option.value
              ? "border-kith/60 bg-kith-soft/40"
              : "hover:border-border bg-card/40"
          }`}
        >
          <span className="mt-0.5 size-3.5 shrink-0">
            {state.level === option.value ? <Check className="text-kith size-3.5" /> : null}
          </span>
          <span className="min-w-0">
            <span className="block text-sm">{option.label}</span>
            <span className="text-muted-foreground mt-0.5 block text-xs leading-relaxed">
              {option.hint}
            </span>
          </span>
        </button>
      ))}
      <TestNotification />
    </div>
  );
}

/**
 * Prove they still arrive.
 *
 * This existed only in onboarding, which is exactly backwards: the interesting moment is
 * six weeks later, when you have not heard from him in a while and cannot tell whether
 * that means he had nothing to say. macOS notifications fail *silently* and for reasons
 * that have nothing to do with this app — permission revoked in System Settings, Do Not
 * Disturb, a broken code signature after a rebuild — and every one of them looks
 * identical to a quiet week.
 */
function TestNotification() {
  const [result, setResult] = useState<"" | "sent" | "failed">("");
  const [busy, setBusy] = useState(false);

  return (
    <div className="flex items-center gap-2.5 pt-1">
      <Button
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => {
          setBusy(true);
          setResult("");
          void sendTestNotification()
            .then((shown) => setResult(shown ? "sent" : "failed"))
            .catch(() => setResult("failed"))
            .finally(() => setBusy(false));
        }}
      >
        {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Bell className="size-3.5" />}
        Send a test notification
      </Button>
      {/* "Sent" is not "you saw it", so the confirmation asks rather than asserts — the
          failure this is meant to catch is one where the app is told all is well. */}
      {result === "sent" ? (
        <span className="text-muted-foreground text-xs">Sent — did it show up?</span>
      ) : null}
      {result === "failed" ? (
        <span className="text-destructive text-xs">
          Nothing went out. Check Notifications in System Settings.
        </span>
      ) : null}
    </div>
  );
}
