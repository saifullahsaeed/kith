/**
 * `support.js`: the runtime a `.dc.html` artboard loads with `<script src="./support.js">`.
 *
 * Built on its own (`npm run build:runtime`, `vite.runtime.config.ts`) and served to frames by the
 * server under each canvas ticket. The only module here with a side effect: it installs
 * `window.__dc` and draws the document's `<x-dc>` once the document has been parsed.
 *
 * A second copy of the script in the same page (a file may carry the tag twice, once inside
 * `<x-dc>`) finds `__dc` already there and does nothing.
 */
import { install, start } from "./runtime";

if (!(window as { __dc?: unknown }).__dc) boot();

function boot() {
  install(window);
  // Until it is drawn, the template is raw HTML with `{{holes}}` in it: keep it out of sight. The
  // bridge reads this marker too, and reports no size while it is there (`bridge.ts`).
  const cloak = document.createElement("style");
  cloak.setAttribute("data-dc-cloak", "");
  cloak.textContent = "x-dc{display:none!important}";
  (document.head ?? document.documentElement).appendChild(cloak);
  const go = () => {
    try {
      start(window);
    } finally {
      cloak.remove();
    }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", go, { once: true });
  else go();
}
