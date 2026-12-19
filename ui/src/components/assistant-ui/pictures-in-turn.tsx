/**
 * The pictures he showed you this turn, under his reply.
 *
 * His `show` puts a picture in the chat. Read from the call's result rather than from his prose,
 * for the reason `DesignsInTurn` gives: a tool call folds into the run strip, and a picture inside
 * a closed disclosure is a picture nobody sees. A click opens it full screen.
 */
import { useAuiState } from "@assistant-ui/react";

import { useConversationProject } from "@/components/design/designs-in-turn";
import { FilePicture } from "@/components/assistant-ui/inline-picture";
import { unwrap } from "@/lib/tool-envelope";

export function PicturesInTurn() {
  // One string out of the selector, so a streamed token does not make a new array every render.
  const packed = useAuiState((state) =>
    JSON.stringify(
      state.message.parts.flatMap((part): string[] => {
        if (part.type !== "tool-call" || part.toolName !== "show") return [];
        const { value, failed } = unwrap((part as { result?: unknown }).result);
        if (failed || !value || typeof value !== "object") return [];
        const shown = (value as { in_chat?: unknown }).in_chat;
        return Array.isArray(shown) ? shown.filter((one): one is string => typeof one === "string") : [];
      }),
    ),
  );
  const projectId = useConversationProject();

  let pictures: string[] = [];
  try {
    pictures = JSON.parse(packed) as string[];
  } catch {
    pictures = [];
  }
  pictures = pictures.filter((one, at) => pictures.indexOf(one) === at);
  if (!pictures.length) return null;

  const one = pictures.length === 1;
  return (
    <div data-slot="kith_pictures" className="flex flex-wrap items-start gap-2">
      {pictures.map((path) => (
        <FilePicture
          key={path}
          path={path}
          projectId={projectId}
          // One picture large; several smaller, because the point of a set is seeing them together.
          imgClassName={one ? "max-h-[28rem]" : "max-h-56"}
        />
      ))}
    </div>
  );
}
