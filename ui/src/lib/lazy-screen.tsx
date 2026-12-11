import { type ComponentType, lazy, useState } from "react";

/** A screen whose code is fetched on first use, or earlier by `preload`.
 *
 * Plain `lazy` suspends on its first render even when the module is already in memory, and
 * React 19 then keeps the fallback up for its ~300 ms reveal throttle, so a preloaded Settings
 * still opened behind a blank `ScreenLoading` (measured 316 ms on 2026-12-06). Once loaded, this
 * renders the component directly. The choice is made once per mount, so a screen that mounted
 * through `lazy` is never swapped for the direct one mid-use, which would remount it.
 *
 * Moved out of `workspace.tsx` so the board and onboarding can be split the same way. */
export function lazyScreen<P extends object>(load: () => Promise<ComponentType<P>>) {
  let loaded: ComponentType<P> | null = null;
  const preload = () =>
    load().then((component) => {
      loaded = component;
      return component;
    });
  const Lazy = lazy(() => preload().then((component) => ({ default: component })));
  function Screen(props: P) {
    const [Ready] = useState(() => loaded);
    return Ready ? <Ready {...props} /> : <Lazy {...props} />;
  }
  return Object.assign(Screen, { preload });
}
