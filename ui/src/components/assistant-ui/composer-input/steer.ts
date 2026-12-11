import type { ComposerRuntime } from "@assistant-ui/react";

import { steerTurn } from "@/lib/commands";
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
 * Hand what is in the box to the running turn — the words and whatever is attached to them.
 *
 * Both the ⏎ key and the Steer button come here, so they cannot disagree about what a steer is.
 * They used to take the text alone: the picture stayed in the box after its words had gone, to be
 * sent with whatever was typed next, and a picture with no words was not a steer at all — the key
 * fell through to an ordinary send, which starts a second turn beside the one running.
 *
 * What does not land comes back. `false` from the server is a turn that ended a moment ago, or a
 * queue already five deep; either way the box was emptied for something that went nowhere, and a
 * screenshot cleared from the composer is not one anyone can type again.
 */
export async function steerFromComposer(
  composer: ComposerRuntime,
  conversationId: string,
  said: string,
): Promise<void> {
  const files = composerFiles(composer);
  composer.setText("");
  void composer.clearAttachments();
  // Spelled out as a send would be — a steer never passes the adapter. See `lib/slash`.
  if (await steerTurn(conversationId, expandCommand(said), files)) return;
  const now = composer.getState().text;
  composer.setText(now.trim() && said.trim() ? `${now}\n\n${said}` : now || said);
  for (const file of files) await composer.addAttachment(file);
}
