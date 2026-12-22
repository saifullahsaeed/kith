import { createContext, useContext } from "react";

/**
 * Whether the pane you are rendering in is the one on screen.
 *
 * A tab you leave stays mounted, hidden, so it is as you left it when you come back. Most things
 * can ignore that. One that holds a request open for as long as it is mounted cannot: the window
 * has six connections to the server, and a terminal in each of four chats you are not looking at
 * would leave the one you are typing in waiting for a turn.
 *
 * True outside any pane.
 */
export const PaneShowing = createContext(true);

export const usePaneShowing = (): boolean => useContext(PaneShowing);
