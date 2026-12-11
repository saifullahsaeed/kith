import type { AttachmentAdapter, CompleteAttachment, PendingAttachment } from "@assistant-ui/react";

import type { WireAttachment } from "@/lib/backend/stream";

/**
 * Attaching anything, not just pictures.
 *
 * The composer used `SimpleImageAttachmentAdapter`, which accepts `image/*` and nothing else,
 * and even the images never arrived. Its `send()` puts the data URL on
 * `attachment.content` — while the code that built the request read `message.content` and then
 * skipped images in the attachments list, on the assumption the first pass had caught them.
 * Dropped twice. No conversation transcript on this machine has ever carried an attachment,
 * which is the whole feature: a paperclip that reads a file and throws it away.
 *
 * Two things this deliberately does not do:
 *
 * **It does not restrict by type.** A spreadsheet, a PDF, a zip, a log — he has a whole
 * computer and can open any of them; refusing the attachment is refusing the more capable
 * route, not the less. The server decides what to inline for the model and what to hand him
 * as a file on disk.
 *
 * **It does not check whether the model can see images.** That check belongs on the server,
 * next to the model config, and the answer is not "offer or don't offer" — it is *how* the
 * attachment reaches him. On a model with no vision an image should still arrive, as a file he
 * can open, rather than the button vanishing and the picture being unmentionable.
 */
export class AnyFileAttachmentAdapter implements AttachmentAdapter {
  accept = "*";

  /** How many have been added in this session, ever. Static rather than per-instance: there is one
   *  adapter per chat pane, and an id only has to be unique within the composer it is in — but a
   *  counter that resets when a pane remounts is exactly the one that collides. */
  private static added = 0;

  async add({ file }: { file: File }): Promise<PendingAttachment> {
    return {
      /* Unique per attachment, not per millisecond.
       *
       * This was `${Date.now()}-${file.name}`, and the library upserts by id: two attachments
       * that agree on it are one attachment, the second silently replacing the first. Same name
       * inside the same millisecond is not a corner — `paste.ts` names every oversized paste
       * `pasted-N.txt` from a counter that resets with the composer, and restoring a held draft
       * adds its files back in one tight loop, so two `pasted-1.txt`s went in together and one
       * came out. The counter is what makes the id actually identify something; the clock stays
       * because it is the only part anyone reading a log would find useful. */
      id: `${Date.now()}-${++AnyFileAttachmentAdapter.added}-${file.name}`,
      type: file.type.startsWith("image/") ? "image" : "file",
      name: file.name,
      contentType: file.type || "application/octet-stream",
      file,
      status: { type: "requires-action", reason: "composer-send" },
    } as PendingAttachment;
  }

  async send(attachment: PendingAttachment): Promise<CompleteAttachment> {
    // A data URL rather than a raw ArrayBuffer: it survives JSON, it is what an <img> and the
    // OpenAI-shaped image_url field both take, and the server can decode it once to write the
    // file. Large files pay for that in base64 overhead, which is the trade for one code path.
    const data = await asDataUrl(attachment.file!);
    return {
      ...attachment,
      status: { type: "complete" },
      content: [
        attachment.type === "image"
          ? { type: "image", image: data }
          : // A non-image gets a text part naming it, because that is what the composer
            // renders in the sent message. The bytes travel separately — see wireAttachments.
            { type: "text", text: `[attached ${attachment.name}]` },
      ],
      // Kept for the wire step. `content` cannot carry arbitrary bytes in a shape
      // assistant-ui will render, and inventing a part type it does not know breaks the
      // composer's own preview.
      ...({ kithData: data } as Record<string, unknown>),
    } as CompleteAttachment;
  }

  async remove(): Promise<void> {}
}

/**
 * Files straight from the composer, in the shape a message carries them to the server.
 *
 * For a steer, which never passes the runtime — so nothing calls `send` above, and the files are
 * still the raw `File`s the composer holds. Same fields, same data URL, so the server cannot tell a
 * picture that came with a steer from one that came with a message, and treats them the same.
 */
export async function wireFiles(files: readonly File[]): Promise<WireAttachment[]> {
  return Promise.all(
    files.map(async (file) => ({
      kind: file.type.startsWith("image/") ? ("image" as const) : ("file" as const),
      name: file.name,
      mediaType: file.type || "application/octet-stream",
      data: await asDataUrl(file),
    })),
  );
}

async function asDataUrl(file: File): Promise<string> {
  if (typeof FileReader === "undefined") {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 32768) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
    }
    return `data:${file.type || "application/octet-stream"};base64,${btoa(binary)}`;
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}
