/**
 * Tweaks: the levers an artboard's component declares, as a quiet inspector beside the canvas.
 *
 * A `.dc.html` component says what can be tweaked in its `data-props` (`dc-runtime/props.ts`):
 * each prop's `editor`, `default`, `section` and `options`. The panel reads them from the file as
 * its frame is served (through the ticket), and draws one compact control per prop, grouped by
 * section. `editor: null` is a prop the component keeps to itself, so it is not drawn; a prop with
 * no `editor` gets the one its default implies.
 *
 * **A change is live at once and saved once.** It goes straight to the frames showing that
 * artboard (`{type: "props"}`; the runtime redraws the component with it), and to the canvas as
 * one `tweak` when he stops for `TWEAK_SAVE_AFTER`, so a dragged slider is one write, not forty. A
 * change still waiting when the panel goes (another artboard, closed) is saved on the way out.
 * The value shown is his, then what the canvas saved, then the component's default.
 *
 * Tweaks are the only hand control inside a frame. They are not copy: a prop is a lever the
 * component was written to take.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { IconButton } from "@/components/ui/icon-button";
import { inputClass } from "@/components/ui/input";
import { defaultsOf, type DataProps, type PropSpec } from "@/dc-runtime/props";
import { fetchDataProps, frameSrc, patchCanvas, type CanvasData } from "@/lib/canvas/api";
import { send } from "@/lib/canvas/protocol";
import { tweaked } from "@/lib/canvas/view";
import { keys } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/** A change is saved once he has stopped changing things for this long. */
export const TWEAK_SAVE_AFTER = 400;

const KINDS = ["text", "color", "int", "float", "range", "boolean", "enum"] as const;
export type EditorKind = (typeof KINDS)[number];

export interface Control {
  key: string;
  kind: EditorKind;
  spec: PropSpec;
  label: string;
  section: string;
}

const isColor = (value: unknown): value is string => typeof value === "string" && /^#[0-9a-f]{3,8}$/i.test(value);

/** Which control a prop gets: its `editor`, else what its default implies; null for none. */
export function kindOf(spec: PropSpec): EditorKind | null {
  if (spec.editor === null) return null;
  if (typeof spec.editor === "string") return (KINDS as readonly string[]).includes(spec.editor) ? (spec.editor as EditorKind) : null;
  const value = spec.default;
  if (isColor(value)) return "color";
  if (Array.isArray(spec.options) && spec.options.length) return "enum";
  if (typeof value === "boolean") return "boolean";
  if (typeof value === "number") return Number.isInteger(value) ? "int" : "float";
  if (typeof value === "string") return "text";
  return null;
}

/** The props the panel draws, in the order declared. */
export function controlsOf(declared: DataProps): Control[] {
  const out: Control[] = [];
  for (const [key, spec] of Object.entries(declared.props)) {
    const kind = kindOf(spec);
    if (!kind) continue;
    const label = typeof spec.label === "string" && spec.label ? spec.label : key;
    out.push({ key, kind, spec, label, section: typeof spec.section === "string" ? spec.section : "" });
  }
  return out;
}

/** Only a component file has props to tweak. */
export const tweakable = (file: string | null | undefined): file is string => !!file && /\.dc\.html$/i.test(file);

/**
 * An artboard's declared props, read once per version of its file. While a new version is read,
 * the last one's stand in, for the same file only: the panel stays up, and he keeps his focus
 * and a half-typed number, rather than the panel going for a moment every time the file is
 * written.
 */
export function useDataProps(slug: string | null, base: string | null, file: string | null, version: string | undefined) {
  const key = keys.canvasProps(slug ?? "", file ?? "", version ?? "");
  return useQuery({
    queryKey: key,
    queryFn: () => fetchDataProps(frameSrc(base ?? "", file ?? "", version ?? "")),
    enabled: !!slug && !!base && tweakable(file) && version !== undefined,
    staleTime: Infinity,
    placeholderData: (previous, query) => (query?.queryKey[1] === key[1] && query.queryKey[2] === key[2] ? previous : undefined),
  });
}

export interface TweaksPanelProps {
  host: string;
  slug: string;
  file: string;
  title: string;
  /** The artboard file's version. */
  version: string;
  base: string;
  /** What the canvas has saved for it. */
  saved?: Record<string, unknown>;
  /** The live frames showing this artboard, at the moment of a change. */
  frames: () => HTMLIFrameElement[];
  onClose: () => void;
}

export function TweaksPanel({ host, slug, file, title, version, base, saved, frames, onClose }: TweaksPanelProps) {
  const client = useQueryClient();
  const { data: declared, error } = useDataProps(slug, base, file, version);
  const [mine, setMine] = useState<Record<string, unknown>>({});
  const waiting = useRef<Record<string, unknown>>({});
  /** How many saves of each key are on their way. */
  const sending = useRef<Record<string, number>>({});
  const timer = useRef<number | undefined>(undefined);

  const save = useRef(() => {});
  save.current = () => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
    const props = waiting.current;
    waiting.current = {};
    if (!Object.keys(props).length) return;
    const version = client.getQueryData<CanvasData>(keys.canvas(slug))?.version ?? "";
    for (const key of Object.keys(props)) sending.current[key] = (sending.current[key] ?? 0) + 1;
    const sent = () => {
      for (const key of Object.keys(props)) sending.current[key] -= 1;
    };
    void patchCanvas(slug, version, [{ op: "tweak", artboards: [{ file, props }] }]).then(
      (now) => {
        sent();
        client.setQueryData<CanvasData>(keys.canvas(slug), (old) => (old ? { ...old, index: now.index, version: now.version } : old));
      },
      () => {
        sent();
        void client.invalidateQueries({ queryKey: keys.canvas(slug) });
      },
    );
  };
  // Keyed by file where it is used, so this is also "another artboard".
  useEffect(() => () => save.current(), []);

  /* A saved value that changed from outside (Kith's `canvas tweak`, another window) replaces what
   * he set earlier for that key: shown over it, his older value would hide the change. Not a key
   * he has changed and not yet seen saved: that is still his, and it is on its way. */
  const savedKey = JSON.stringify(saved ?? {});
  const savedWas = useRef(savedKey);
  useEffect(() => {
    const before = JSON.parse(savedWas.current) as Record<string, unknown>;
    savedWas.current = savedKey;
    const now = JSON.parse(savedKey) as Record<string, unknown>;
    const moved = new Set(
      [...Object.keys(before), ...Object.keys(now)].filter(
        (key) => JSON.stringify(before[key]) !== JSON.stringify(now[key]) && !(key in waiting.current) && !sending.current[key],
      ),
    );
    if (!moved.size) return;
    setMine((was) => {
      if (!Object.keys(was).some((key) => moved.has(key))) return was;
      return Object.fromEntries(Object.entries(was).filter(([key]) => !moved.has(key)));
    });
  }, [savedKey]);

  const change = (key: string, value: unknown) => {
    setMine((was) => ({ ...was, [key]: value }));
    for (const frame of frames()) send(frame, { dc: 1, type: "props", props: { [key]: value } });
    tweaked(host, file);
    waiting.current = { ...waiting.current, [key]: value };
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => save.current(), TWEAK_SAVE_AFTER);
  };

  const controls = declared ? controlsOf(declared) : [];
  const values: Record<string, unknown> = { ...(declared ? defaultsOf(declared) : {}), ...saved, ...mine };
  const sections: [string, Control[]][] = [];
  for (const control of controls) {
    const found = sections.find(([name]) => name === control.section);
    if (found) found[1].push(control);
    else sections.push([control.section, [control]]);
  }

  return (
    <aside aria-label="Tweaks" className="border-border bg-background flex w-64 shrink-0 flex-col border-l">
      <div className="border-border flex h-9 shrink-0 items-center gap-1.5 border-b ps-3 pe-1.5">
        <span className="text-ui-sm text-foreground font-medium">Tweaks</span>
        <span className="text-muted-foreground text-ui-xs min-w-0 truncate">{title}</span>
        <IconButton label="Close Tweaks" size="xs" className="ms-auto" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto pb-3">
        {error ? (
          <p className="text-muted-foreground text-ui-sm px-3 pt-3">Its props can't be read: {(error as Error).message}</p>
        ) : !declared ? (
          <p className="text-muted-foreground text-ui-sm px-3 pt-3">Reading its props…</p>
        ) : !controls.length ? (
          <p className="text-muted-foreground text-ui-sm px-3 pt-3">Nothing in this artboard can be tweaked.</p>
        ) : (
          sections.map(([section, group]) => (
            <section key={section || "-"} aria-label={section || undefined} className="pt-2">
              {section ? (
                <h3 className="text-muted-foreground text-ui-2xs px-3 pt-1 pb-1 font-medium tracking-wide uppercase">{section}</h3>
              ) : null}
              {group.map((control) => (
                <Row key={control.key} control={control} value={values[control.key]} onChange={(value) => change(control.key, value)} />
              ))}
            </section>
          ))
        )}
      </div>
    </aside>
  );
}

/** The app's one input look (`ui/input.tsx`), at the inspector's compact size. */
const field = cn(inputClass, "border-border text-ui-sm h-6 w-28 px-1.5 py-0 shadow-none");

/** `options` as `{value, label}`: a bare value is its own label. */
function optionsOf(options: unknown): { value: unknown; label: string }[] {
  if (!Array.isArray(options)) return [];
  return options.map((one) =>
    one && typeof one === "object" && "value" in one
      ? { value: (one as { value: unknown }).value, label: String((one as { label?: unknown }).label ?? (one as { value: unknown }).value) }
      : { value: one, label: String(one) },
  );
}

const numberOr = (value: unknown, fallback?: number): number | undefined => (typeof value === "number" && Number.isFinite(value) ? value : fallback);

function Row({ control, value, onChange }: { control: Control; value: unknown; onChange: (value: unknown) => void }) {
  return (
    <div className="flex min-h-8 items-center justify-between gap-2 px-3 py-0.5">
      <span className="text-ui-sm text-foreground min-w-0 truncate" title={control.label}>
        {control.label}
      </span>
      <Editor control={control} value={value} onChange={onChange} />
    </div>
  );
}

/**
 * A number he types. The field keeps what he has typed while it is not yet a number (empty, a
 * lone "-", "1."), and the prop changes each time it is one: bound straight to the prop, the
 * field would be put back the moment it stopped being a number, and a digit could not be deleted.
 */
function NumberField({
  label,
  whole,
  value,
  min,
  max,
  step,
  onChange,
}: {
  label: string;
  whole: boolean;
  value: unknown;
  min?: number;
  max?: number;
  step?: number;
  onChange: (value: unknown) => void;
}) {
  const shown = typeof value === "number" ? String(value) : "";
  const [text, setText] = useState(shown);
  const read = (raw: string) => (whole ? Number.parseInt(raw, 10) : Number.parseFloat(raw));
  // Changed from elsewhere (Kith, a reload): show that, unless it is what is typed already.
  const [was, setWas] = useState(shown);
  if (was !== shown) {
    setWas(shown);
    if (read(text) !== value) setText(shown);
  }
  return (
    <input
      type="number"
      aria-label={label}
      className={cn(field, "w-20 text-right tabular-nums")}
      value={text}
      min={min}
      max={max}
      step={step}
      onChange={(event) => {
        setText(event.target.value);
        const next = read(event.target.value);
        if (Number.isFinite(next)) onChange(next);
      }}
    />
  );
}

function Editor({ control, value, onChange }: { control: Control; value: unknown; onChange: (value: unknown) => void }) {
  const { kind, spec, label } = control;
  const min = numberOr(spec.min);
  const max = numberOr(spec.max);
  switch (kind) {
    case "text":
      return <input type="text" aria-label={label} className={field} value={value == null ? "" : String(value)} onChange={(event) => onChange(event.target.value)} />;
    case "color": {
      const swatches = optionsOf(spec.options).filter((one): one is { value: string; label: string } => isColor(one.value));
      if (!swatches.length)
        return (
          <input
            type="color"
            aria-label={label}
            className="border-border h-6 w-8 cursor-pointer rounded-md border bg-transparent p-0.5"
            value={isColor(value) && value.length === 7 ? value : "#000000"}
            onChange={(event) => onChange(event.target.value)}
          />
        );
      return (
        <div role="radiogroup" aria-label={label} className="flex flex-wrap justify-end gap-1">
          {swatches.map((one) => {
            const on = typeof value === "string" && value.toLowerCase() === one.value.toLowerCase();
            return (
              <button
                key={one.value}
                type="button"
                role="radio"
                aria-checked={on}
                aria-label={one.label}
                title={one.label}
                onClick={() => onChange(one.value)}
                // A colour, and only a colour: never `background`, which would take a url().
                style={{ backgroundColor: one.value }}
                className={cn(
                  "ring-border size-5 cursor-pointer rounded-full ring-1 transition-shadow",
                  on && "ring-foreground ring-offset-background ring-2 ring-offset-1",
                )}
              />
            );
          })}
        </div>
      );
    }
    case "int":
    case "float":
      return <NumberField label={label} whole={kind === "int"} value={value} min={min} max={max} step={numberOr(spec.step, kind === "int" ? 1 : 0.1)} onChange={onChange} />;
    case "range":
      return (
        <div className="flex items-center gap-1.5">
          <input
            type="range"
            aria-label={label}
            className="accent-foreground h-4 w-24 cursor-pointer"
            value={typeof value === "number" ? value : (min ?? 0)}
            min={min ?? 0}
            max={max ?? 100}
            step={numberOr(spec.step, 1)}
            onChange={(event) => onChange(Number(event.target.value))}
          />
          <span className="text-muted-foreground text-ui-xs w-7 text-right tabular-nums">{typeof value === "number" ? value : ""}</span>
        </div>
      );
    case "boolean": {
      const on = value === true;
      return (
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-label={label}
          onClick={() => onChange(!on)}
          className={cn(
            "relative h-4 w-7 shrink-0 cursor-pointer rounded-full transition-colors",
            on ? "bg-foreground" : "bg-input",
          )}
        >
          <span className={cn("bg-background absolute top-0.5 left-0.5 size-3 rounded-full transition-transform", on && "translate-x-3")} />
        </button>
      );
    }
    case "enum": {
      const options = optionsOf(spec.options);
      const at = options.findIndex((one) => one.value === value);
      return (
        <select aria-label={label} className={cn(field, "cursor-pointer")} value={at < 0 ? "" : String(at)} onChange={(event) => onChange(options[Number(event.target.value)]?.value)}>
          {at < 0 ? <option value="" disabled /> : null}
          {options.map((one, i) => (
            <option key={i} value={String(i)}>
              {one.label}
            </option>
          ))}
        </select>
      );
    }
  }
}
