/**
 * A picture in the thread, drawn where it is mentioned, opening full screen on a click.
 *
 * `![a caption](shots/home.png)` in a reply was a bare `<img src="shots/home.png">`: the app
 * resolved that against its own origin and got its own index page back, so every picture he
 * embedded was a broken-image icon. A path is one of his files now — fetched with the token,
 * relative to the chat's project — and a `data:` picture is drawn as it is.
 *
 * A web address is a link and not a picture: the page's policy loads images only from the app
 * itself, and loosening that would let any reply ping any server just by being read.
 *
 * Inline elements only (`span`, `button`), because markdown puts an image inside a `<p>`.
 */
import { ImageIcon, ImageOff } from "lucide-react";

import { useConversationProject } from "@/components/design/designs-in-turn";
import { useOpenFile } from "@/lib/file-panel";
import { linkTarget } from "@/lib/files";
import { useLightbox } from "@/lib/lightbox";
import { isFilePicture, usePicture } from "@/lib/picture";
import { cn } from "@/lib/utils";

/** The file's name, for a picture with no caption. */
function nameOf(path: string): string {
  return path.split(/[\\/]/).pop() || path;
}

/** A picture, small, that opens over the window when clicked. */
export function PictureButton({
  url,
  name,
  reveal,
  className,
  imgClassName,
}: {
  url: string;
  name: string;
  reveal?: () => void;
  className?: string;
  imgClassName?: string;
}) {
  const show = useLightbox((state) => state.show);
  return (
    <button
      type="button"
      onClick={() => show({ url, name, reveal })}
      title={`${name} — click to see it full screen`}
      className={cn(
        "group/picture relative inline-block max-w-full cursor-zoom-in overflow-hidden rounded-lg align-top",
        "ring-1 ring-border/60 transition-shadow hover:ring-kith/50",
        "focus-visible:ring-ring focus-visible:ring-2 focus-visible:outline-none",
        className,
      )}
    >
      <img src={url} alt={name} draggable={false} className={cn("block h-auto max-w-full object-contain", imgClassName)} />
    </button>
  );
}

/** One of his files, as a picture. */
export function FilePicture({
  path,
  name,
  projectId,
  imgClassName = "max-h-80",
  className,
}: {
  path: string;
  name?: string;
  projectId?: number | null;
  imgClassName?: string;
  className?: string;
}) {
  const open = useOpenFile();
  const { url, error, loading } = usePicture(path, projectId);
  const label = name || nameOf(path);

  if (loading) {
    // A box the size of a picture, so the thread does not jump twice: once for the box, once for
    // the picture.
    return (
      <span
        aria-label={`Loading ${label}`}
        className={cn("bg-muted/40 inline-block h-40 w-64 max-w-full animate-pulse rounded-lg align-top", className)}
      />
    );
  }
  if (error || !url) {
    return (
      <button
        type="button"
        onClick={() => open(path)}
        title={error ? `${label}: ${error}` : label}
        className="text-muted-foreground hover:text-foreground border-border/60 bg-muted/20 inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 align-middle text-ui-xs"
      >
        <ImageOff className="size-3.5 shrink-0" aria-hidden />
        <span className="truncate font-mono">{label}</span>
      </button>
    );
  }
  return <PictureButton url={url} name={label} reveal={() => open(path)} className={className} imgClassName={imgClassName} />;
}

/** The markdown `img`: a picture from his files or inline bytes, or a link for the web. */
export function MarkdownPicture({ src, alt }: { src?: string; alt?: string }) {
  const projectId = useConversationProject();
  const raw = typeof src === "string" ? src.trim() : "";
  if (!raw) return null;

  if (/^data:image\//i.test(raw)) {
    return <PictureButton url={raw} name={alt || "Picture"} className="my-2" imgClassName="max-h-80" />;
  }
  if (isFilePicture(raw) || /^file:/i.test(raw)) {
    const target = linkTarget(raw);
    const path = target.kind === "file" ? target.path : raw;
    return <FilePicture path={path} name={alt || undefined} projectId={projectId} className="my-2" />;
  }
  return (
    <a
      href={raw}
      target="_blank"
      rel="noreferrer"
      className="text-primary hover:text-primary/80 inline-flex items-center gap-1 underline underline-offset-2"
    >
      <ImageIcon className="size-3.5 shrink-0" aria-hidden />
      {alt || raw}
    </a>
  );
}
