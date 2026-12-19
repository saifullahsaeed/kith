import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ConnectStep } from "@/components/onboarding/connect-step";
import { ModelStep, Prices } from "@/components/onboarding/model-step";
import { ProviderChoice } from "@/components/onboarding/provider-choice";
import { useConnectionProbe } from "@/hooks/use-connection-probe";
import { cn } from "@/lib/utils";
import {
  completeSetup,
  type ConnectionState,
  type ProviderCard,
  type ProviderKind,
} from "@/lib/backend";

/**
 * Where he thinks — changed after the fact rather than during onboarding.
 *
 * Built from the same three components onboarding uses, because the decision is
 * identical and a second implementation of it would drift. What differs is the frame:
 * no wizard, no forward motion, and the current setup is shown as the starting point
 * so the common case (swap the model, keep the key) is two clicks.
 *
 * The page is laid out for that common case. A working connection folds down to one
 * line — a saved key that works is not something to look at every visit — so the model
 * list starts near the top instead of under a screen of provider and key. And the save
 * bar stays in view, because the list is four hundred rows long and the button used to
 * be underneath it.
 *
 * Switching provider is deliberately a separate act from editing a model. It clears
 * the credential — a key for one endpoint means nothing at another — so it should not
 * be something you fall into by mis-clicking a card.
 */
export function ModelTab({
  connection,
  providers,
  onSaved,
}: {
  connection: ConnectionState;
  providers: ProviderCard[];
  onSaved: () => void;
}) {
  const [kind, setKind] = useState<ProviderKind>(connection.kind);
  const [switching, setSwitching] = useState(false);
  const [model, setModel] = useState(connection.model ?? "");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  const provider = providers.find((entry) => entry.kind === kind) ?? null;
  const probe = useConnectionProbe({ provider });
  const active = probe.probe.models.find((entry) => entry.id === connection.model) ?? null;
  // Pre-fill the endpoint when editing the provider already in use, so a probe runs
  // immediately and the model list is there without anyone typing anything.
  useEffect(() => {
    if (kind === connection.kind && connection.baseUrl) probe.setBaseUrl(connection.baseUrl);
    // Only on a provider change; probe.setBaseUrl is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, connection.kind, connection.baseUrl]);

  // A pasted key is a change on its own. Leaving it out meant the only way to save a
  // new key was to also change the model or the provider — which is what someone was
  // reduced to doing.
  const keyEdited = probe.apiKey.trim().length > 0;
  const urlEdited = probe.baseUrl.trim() !== (connection.baseUrl ?? "");
  const dirty =
    model !== (connection.model ?? "") || kind !== connection.kind || keyEdited || urlEdited;

  async function save() {
    setSaving(true);
    setError("");
    try {
      await completeSetup({
        kind,
        baseUrl: probe.baseUrl.trim() || undefined,
        apiKey: probe.apiKey.trim() || undefined,
        model,
      });
      setSaved(true);
      // Drop the plaintext now it's stored: the form goes back to a locked field, and
      // the key stops sitting in component state for the rest of the session.
      probe.setApiKey("");
      onSaved();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  const sameProvider = kind === connection.kind;
  // Three states, and the idle probe looks the same in two of them. Before the first
  // answer it says "no key" only because nobody has asked yet — that is checking. With a
  // blank endpoint, or no key where a key is needed to list, nobody is *going* to ask —
  // that is not checking, and a spinner there would turn for ever.
  const askable =
    provider !== null &&
    (!provider.needsBaseUrl || probe.baseUrl.trim().length > 0) &&
    (probe.apiKey.trim().length > 0 || provider.listsWithoutKey);
  const answered = probe.probe.reachable || Boolean(probe.probe.detail) || Boolean(probe.error);
  const checking = probe.probing || (askable && !answered);
  // Anything settled that is not a working connection needs a person, so it is not a
  // detail to fold away: no key, a rejected one, no address, a provider that did not answer.
  const trouble = !checking && !probe.probe.usable;
  const [connectionOpen, setConnectionOpen] = useState(false);
  const showConnection =
    connectionOpen || switching || !sameProvider || trouble || keyEdited || !connection.model;

  const chosen = probe.probe.models.find((entry) => entry.id === model) ?? null;
  const modelChanged = Boolean(model) && model !== (connection.model ?? "");

  return (
    <div className="space-y-6">
      <section>
        <div className="bg-card/60 flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border px-3 py-2.5">
          <div className="min-w-0 flex-1">
            <div className="text-muted-foreground/70 text-ui-2xs font-medium tracking-wide uppercase">
              {connection.model ? "Thinking with" : "No model yet"}
            </div>
            {connection.model ? (
              <>
                <div className="mt-0.5 font-mono text-sm break-all">{connection.model}</div>
                {/* Only once a probe has returned; the catalogue is where prices live. */}
                {active ? <Prices model={active} /> : null}
              </>
            ) : (
              <div className="text-muted-foreground mt-0.5 text-sm">Pick one below.</div>
            )}
          </div>

          <button
            type="button"
            aria-expanded={showConnection}
            onClick={() => setConnectionOpen((open) => !open)}
            className="hover:bg-accent/60 -me-1 flex shrink-0 items-center gap-2 rounded-md px-2 py-1.5 text-left text-ui-sm transition-colors"
          >
            {checking ? (
              <Loader2 className="text-muted-foreground size-3.5 animate-spin" />
            ) : trouble ? (
              <AlertCircle className="text-destructive size-3.5" />
            ) : (
              <CheckCircle2 className="text-roam size-3.5" />
            )}
            <span>
              <span className="font-medium">{provider?.label ?? connection.kind}</span>
              <span className="text-muted-foreground">
                {checking
                  ? " · checking…"
                  : trouble
                    ? " · needs a look"
                    : probe.probe.keyDetail
                      ? ` · ${probe.probe.keyDetail}`
                      : ""}
              </span>
            </span>
            <ChevronDown
              className={cn(
                "text-muted-foreground size-3.5 transition-transform",
                showConnection && "rotate-180",
              )}
            />
          </button>
        </div>
      </section>

      {showConnection ? (
        <Section
          title="Connection"
          hint={
            switching
              ? "Choosing a different provider clears the key you have saved."
              : `He thinks through ${provider?.label ?? connection.kind}.`
          }
          action={
            <Button variant="outline" size="sm" onClick={() => setSwitching((open) => !open)}>
              {switching ? "Keep it" : "Change provider"}
            </Button>
          }
        >
          {switching ? (
            <ProviderChoice
              providers={providers}
              onChoose={(next) => {
                setKind(next);
                setModel("");
                probe.reset();
                setSwitching(false);
              }}
            />
          ) : provider ? (
            <ConnectStep
              provider={provider}
              baseUrl={probe.baseUrl}
              apiKey={probe.apiKey}
              keyStored={connection.apiKeySet && connection.kind === provider.kind}
              probe={probe.probe}
              probing={probe.probing}
              onBaseUrl={probe.setBaseUrl}
              onApiKey={probe.setApiKey}
              // There is nowhere to continue to here; Enter should just not submit.
              onContinue={() => {}}
            />
          ) : null}
          {probe.error ? <p className="text-destructive mt-2 text-sm">{probe.error}</p> : null}
        </Section>
      ) : null}

      {probe.probe.models.length > 0 ? (
        <Section
          title="Find a model"
          hint="Click a row to choose it, a column to sort by it, the arrow to read about it."
        >
          <ModelStep
            models={probe.probe.models}
            suggested={probe.probe.suggested}
            selected={model}
            current={sameProvider ? (connection.model ?? "") : ""}
            flow
            onSelect={(id) => {
              setModel(id);
              setSaved(false);
              setError("");
            }}
          />
        </Section>
      ) : checking ? (
        <p className="text-muted-foreground flex items-center gap-2 text-sm">
          <Loader2 className="size-4 animate-spin" />
          Fetching the catalogue…
        </p>
      ) : null}

      {/* Stuck to the bottom of the page rather than left at the end of it. Choosing is
          the first half of switching; the second half should not be a scroll away. */}
      {/* `-bottom-7` because the page pads its end by that much and sticky measures from
          inside the padding: at 0 the bar floats with a strip of list showing beneath it. */}
      <div className="bg-background sticky -bottom-7 z-20 -mx-8 -mb-7 flex items-center gap-3 border-t px-8 py-3">
        <span className={cn("min-w-0 truncate text-xs", error ? "text-destructive" : "text-muted-foreground")}>
          {error
            ? error
            : saved && !dirty
              ? "Saved. He'll use it on his next message."
              : modelChanged
                ? `${chosen?.name ?? model} — not in use until you save.`
                : keyEdited
                  ? "New key — save to use it."
                  : dirty
                    ? "Unsaved change."
                    : "Nothing to save."}
        </span>
        <div className="flex-1" />
        {modelChanged && connection.model && sameProvider ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setModel(connection.model ?? "")}
            disabled={saving}
          >
            Keep {shortName(connection.model)}
          </Button>
        ) : null}
        <Button onClick={save} disabled={!dirty || !model || saving || !probe.probe.usable}>
          {saving ? <Loader2 className="size-4 animate-spin" /> : null}
          {saving ? "Saving…" : modelChanged ? `Switch to ${shortName(model)}` : "Save connection"}
        </Button>
      </div>
    </div>
  );
}

/** "deepseek/deepseek-v4.1-flash" → "deepseek-v4.1-flash": a button is no place for the
 *  whole slug, and the maker is the half you already know. */
function shortName(id: string): string {
  const slash = id.indexOf("/");
  return slash === -1 ? id : id.slice(slash + 1);
}

function Section({
  title,
  hint,
  action,
  children,
}: {
  title: string;
  hint?: string;
  action?: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <section>
      <div className="mb-3 flex items-baseline gap-3">
        <h2 className="text-sm font-semibold">{title}</h2>
        {hint ? <p className="text-muted-foreground min-w-0 flex-1 text-xs">{hint}</p> : null}
        {action}
      </div>
      {children}
    </section>
  );
}
