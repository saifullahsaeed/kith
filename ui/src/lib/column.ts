/**
 * Asking a chat's column to take the whole tab.
 *
 * The column's expand button is local state in `Companions`, which is right for a click. But he
 * can ask for it too — `design` show or `show` with `full: true` — from a turn, far from any
 * component. So a request is a counter per chat tab, the way `asked` is for the Files tab: the
 * column widens when its counter moves, even when it is already wide.
 */
import { create } from "zustand";

export const useColumnWiden = create<{
  asks: Record<string, number>;
  /** Open `host`'s column across the whole tab. */
  widen: (host: string) => void;
}>((set) => ({
  asks: {},
  widen: (host) => set((state) => ({ asks: { ...state.asks, [host]: (state.asks[host] ?? 0) + 1 } })),
}));
