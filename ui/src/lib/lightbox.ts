/**
 * The one picture shown over the whole window, if any.
 *
 * Every picture in the thread opens here when clicked: one in a reply, a screenshot the browser
 * took, a picture he read, one you attached. A store because the picture is drawn deep inside a
 * message and the viewer has to sit above everything, including the native browser view.
 */
import { create } from "zustand";

export type Picture = {
  /** What an `<img>` can load: a blob or `data:` URL, already in hand. */
  url: string;
  /** What to call it. */
  name: string;
  /** Open it in the chat's Files column, when it is one of his files and there is a chat. */
  reveal?: () => void;
};

export const useLightbox = create<{
  picture: Picture | null;
  show: (picture: Picture) => void;
  hide: () => void;
}>((set) => ({
  picture: null,
  show: (picture) => set({ picture }),
  hide: () => set({ picture: null }),
}));
