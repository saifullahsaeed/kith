/**
 * The canvas frames' own scripts, built apart from the app: `dist-dc/support.js` (the `.dc.html`
 * runtime) and `dist-dc/bridge.js` (inlined into every frame by the server).
 *
 * One IIFE per run, because Vite refuses several entries with `iife` output: `--mode support` or
 * `--mode bridge` picks the entry (`npm run build:runtime` runs both). Preact is bundled in; the
 * frames load nothing else.
 *
 * A frame's content policy has no `'unsafe-eval'`, so the build fails if either file contains
 * `eval(` or a `Function(` call, and since a frame has an opaque origin (where storage throws),
 * if it touches `localStorage` or `sessionStorage`. The bridge, which the server inlines in a
 * `<script>` element, may also not contain `</script` or `<!--`.
 */
import path from "node:path";
import { defineConfig, type Plugin } from "vite";

const ENTRIES: Record<string, string> = {
  support: "src/dc-runtime/support.ts",
  bridge: "src/dc-runtime/bridge.ts",
};

const FORBIDDEN: [RegExp, string][] = [
  [/\beval\s*\(/, "eval("],
  [/\bFunction\s*\(/, "Function( (new Function)"],
  [/\blocalStorage\b/, "localStorage"],
  [/\bsessionStorage\b/, "sessionStorage"],
];

/**
 * What the bridge may not contain either: the server inlines it between `<script>` tags, where
 * `</script` ends the element early and `<!--` can start a comment the parser reads on its own.
 */
const FORBIDDEN_INLINE: [RegExp, string][] = [
  [/<\/script/i, "</script"],
  [/<!--/, "<!--"],
];

/** Fails the build when the output holds anything a sealed frame refuses. */
function frameSafe(inline: boolean): Plugin {
  return {
    name: "kith-frame-safe",
    generateBundle(_options, bundle) {
      for (const [file, output] of Object.entries(bundle)) {
        if (output.type !== "chunk") continue;
        for (const [pattern, what] of inline ? [...FORBIDDEN, ...FORBIDDEN_INLINE] : FORBIDDEN) {
          if (pattern.test(output.code)) {
            this.error(`${file} contains ${what}, which a canvas frame's content policy refuses.`);
          }
        }
      }
    },
  };
}

export default defineConfig(({ mode }) => {
  const entry = ENTRIES[mode];
  if (!entry) throw new Error(`Build the runtime with --mode ${Object.keys(ENTRIES).join(" or --mode ")}, not "${mode}".`);
  return {
    // The app's `public/` folder is not the frames'.
    publicDir: false,
    // Library builds leave `process.env.NODE_ENV` for a bundler that will never come.
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    plugins: [frameSafe(mode === "bridge")],
    build: {
      outDir: "dist-dc",
      emptyOutDir: false,
      sourcemap: false,
      lib: {
        entry: path.resolve(__dirname, entry),
        formats: ["iife"],
        name: `__dc_${mode}`,
        fileName: () => `${mode}.js`,
      },
    },
  };
});
