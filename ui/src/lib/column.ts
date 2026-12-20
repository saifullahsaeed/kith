/**
 * Whether a chat's column takes the whole tab.
 *
 * The column's own expand button toggles it, and so can things far from that button: he can ask
 * for it from a turn (`design` show or `show` with `full: true`), and the canvas has a full-width
 * toggle in its own toolbar. So the state lives here, per chat tab, rather than inside
 * `Companions`, and every one of them reads and sets the same answer.
 *
 * In memory only: it is a fact about what you are doing right now. A tab that came back from a
 * relaunch already filled by a panel would read as a tab that had lost its conversation.
 */
import { create } from "zustand";

export const useColumnWiden = create<{
  wide: Record<string, boolean>;
  /** Open `host`'s column across the whole tab. */
  widen: (host: string) => void;
  setWide: (host: string, on: boolean) => void;
}>((set) => ({
  wide: {},
  widen: (host) => set((state) => ({ wide: { ...state.wide, [host]: true } })),
  setWide: (host, on) =>
    set((state) => (Boolean(state.wide[host]) === on ? state : { wide: { ...state.wide, [host]: on } })),
}));
