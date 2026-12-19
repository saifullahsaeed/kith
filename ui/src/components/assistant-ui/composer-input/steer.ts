import type { ComposerRuntime } from "@assistant-ui/react";

import { steerTurn, type When } from "@/lib/commands";
import { queryClient } from "@/lib/query";
import { keys } from "@/lib/query-keys";
import { expandCommand } from "@/lib/slash";

/**
 * What is attached in the box, as the files themselves.
 *
 * `file` is only on an attachment that has not been sent yet, which is all of these — a composer's
 * attachments are by definition unsent.
 */
export function composerFiles(composer: ComposerRuntime): File[] {
  return composer.getState().attachments.flatMap((one) => (one.file ? [one.file] : []));
}

/**
 * Hand what is in the box to the running turn — the words and whatever is attached to them —
 * or, with `when: "after"`, leave it to be sent once that turn has finished.
 *
 * ⏎, ⌘⏎ and the Steer button all come here, so they cannot disagree about what a steer is, and
 * the two keys differ by one word rather than by which process is holding the message. ⌘⏎ used
 * to keep it in this window and poll for the turn to end; see `lib/commands`' `Waiting`.
 *
 * They used to take the text alone: the picture stayed in the box after its words had gone, to be
 * sent with whatever was typed next, and a picture with no words was not a steer at all — the key
 * fell through to an ordinary send, which starts a second turn beside the one running.
 *
 * What does not land comes back. `false` from the server is a turn that ended a moment ago, or a
 * list already full; either way the box was emptied for something that went nowhere, and a
 * screenshot cleared from the composer is not one anyone can type again.
 */
export async function steerFromComposer(
  composer: ComposerRuntime,
  conversationId: string,
  said: string,
  when: When = "now",
): Promise<void> {
  const files = composerFiles(composer);
  composer.setText("");
  void composer.clearAttachments();
  // Spelled out as a send would be — a steer never passes the adapter. See `lib/slash`.
  if (await steerTurn(conversationId, expandCommand(said), files, when)) {
    // Asked for, not only waited for. The server's `steer` change does the same a moment later,
    // but the words have just left the box, and a dropped event must not be the difference
    // between a message you can see waiting and one that seems to have gone nowhere.
    void queryClient.invalidateQueries({ queryKey: keys.steers(conversationId) });
    return;
  }
  const now = composer.getState().text;
  composer.setText(now.trim() && said.trim() ? `${now}\n\n${said}` : now || said);
  for (const file of files) await composer.addAttachment(file);
}
