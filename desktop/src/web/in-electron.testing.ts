import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import ts from "typescript";

/**
 * Runs cases against the real `web-views.ts` in one hidden Electron, through
 * `scripts/views-harness.js` — what each case is given is said there. For the `*.dom.test.ts`
 * files; nothing in the app imports it.
 */

const root = join(__dirname, "../..");

/** The Electron binary, or "" where there is none to launch and the tests are skipped. */
export const electron = (() => {
  try {
    const found = join(root, "node_modules/electron/dist", readFileSync(join(root, "node_modules/electron/path.txt"), "utf8"));
    return existsSync(found) ? found : "";
  } catch {
    return "";
  }
})();

/** `src/` as CommonJS where the harness can load it, with a placeholder where the app's window is:
 *  the harness answers for that one, but its path has to resolve. */
function build(into: string): void {
  for (const from of readdirSync(join(root, "src"), { recursive: true, encoding: "utf8" })) {
    if (!from.endsWith(".ts") || /\.(test|testing)\.ts$/.test(from)) continue;
    const out = ts.transpileModule(readFileSync(join(root, "src", from), "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
    });
    const to = join(into, from.replace(/\.ts$/, ".js"));
    mkdirSync(join(to, ".."), { recursive: true });
    writeFileSync(to, out.outputText);
  }
  writeFileSync(join(into, "window", "window.js"), "exports.getMainWindow = () => null; exports.showMainWindow = () => undefined;");
}

export function runInElectron(cases: Record<string, string>): Record<string, unknown> {
  const scratch = mkdtempSync(join(tmpdir(), "kith-views-"));
  try {
    const built = join(scratch, "src");
    build(built);
    writeFileSync(join(scratch, "job.json"), JSON.stringify({ dir: built, cases }));
    const env = { ...process.env };
    delete env.ELECTRON_RUN_AS_NODE;
    execFileSync(
      electron,
      [join(root, "scripts/views-harness.js"), join(scratch, "job.json"), join(scratch, "results.json")],
      { env, timeout: 240_000, stdio: "ignore" },
    );
    return JSON.parse(readFileSync(join(scratch, "results.json"), "utf8")) as Record<string, unknown>;
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}
