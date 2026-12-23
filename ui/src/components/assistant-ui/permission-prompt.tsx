import { useState } from "react";
import { ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/use-permissions";
import { type PermissionRequest } from "@/lib/backend";

export const VERB: Record<PermissionRequest["kind"], string> = {
  read: "read",
  write: "write to",
  delete: "delete",
  command: "run",
  plugin: "use",
  site: "script and read",
};

/** What the thing being asked about *is*, which used to be a single hardcoded phrase.
 *
 * It read "something outside his folder" for everything that was not a command — true of a
 * path and flatly wrong of a program, where the whole question is whether a process that is
 * not Kith may act on your behalf. A prompt that misdescribes what it is asking about is a
 * prompt people answer wrongly. */
export const SUBJECT: Record<PermissionRequest["kind"], string> = {
  read: "something outside his folder",
  write: "something outside his folder",
  delete: "something outside his folder",
  command: "a command",
  plugin: "a program on your machine that is not Kith",
  site: "a website in the Browser tab, where you may be signed in",
};

/** What will be deleted, in words, and the command behind it for whoever wants to read that too.
 *
 * The list scrolls rather than stopping at a few lines with "and 6 more": the one not shown is the
 * one that mattered. */
function WhatWillGo({ request }: { request: PermissionRequest }) {
  return (
    <>
      <ul className="mt-1.5 max-h-60 space-y-1 overflow-y-auto text-ui">
        {request.items?.map((item) => (
          <li key={item} className="break-words">
            {/* Names are written between backticks, so every second piece is one. */}
            {item.split("`").map((piece, index) =>
              index % 2 ? (
                <code key={index} className="font-mono text-ui-sm break-all">
                  {piece}
                </code>
              ) : (
                piece
              ),
            )}
          </li>
        ))}
      </ul>
      {request.note ? <p className="text-muted-foreground mt-1.5 text-ui-xs">{request.note}</p> : null}
      <details className="text-muted-foreground mt-1.5 text-ui-xs">
        <summary className="hover:text-foreground w-fit cursor-pointer select-none">The command</summary>
        <pre className="mt-1 max-h-60 overflow-auto font-mono break-all whitespace-pre-wrap">{request.what}</pre>
      </details>
    </>
  );
}

/**
 * He is asking for something, directly above where you would reply to him.
 *
 * This lived in a menu in the title bar for one build, and that was wrong twice over. It is
 * a question in a conversation, so it belongs in the conversation — next to the thing you
 * are reading, not behind a chevron you have to know to click. And a question you have not
 * noticed is a question that reads as him being stuck.
 *
 * Answering does not resume the turn. The turn already ended when the tool was refused; he
 * was told to ask and did. So allowing it grants the permission and stops there, and you
 * send the next message when you are ready — which also means "Allow" never silently sets
 * something running that you have not read yet.
 */
export function PermissionPrompt() {
  // Shared with the badge in the title bar: one request, two readers. It used to be two requests
  // on two timers, 2.5 and 4 seconds apart, which is also how the two could disagree.
  const { pending, answer: decide } = usePermissions();
  const [remember, setRemember] = useState(false);

  if (pending.length === 0) return null;
  const request = pending[0] as PermissionRequest;
  const deleting = Boolean(request.items?.length);

  const answer = (allow: boolean) => {
    decide(request.id, allow, remember ? "always" : "session");
    setRemember(false);
  };

  return (
    <div className="mx-auto mb-2 w-full max-w-(--thread-max-width) px-4">
      <div className="border-border/70 bg-card/80 rounded-xl border p-3 shadow-sm backdrop-blur">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="text-roam mt-0.5 size-4 shrink-0" />
          <div className="min-w-0 flex-1">
            <p className="text-sm">
              {deleting ? (
                "He wants to delete this for good."
              ) : (
                <>
                  He wants to {VERB[request.kind]} {SUBJECT[request.kind]}.
                </>
              )}
            </p>
            {deleting ? (
              <WhatWillGo request={request} />
            ) : (
              <code className="text-muted-foreground mt-0.5 block font-mono text-ui-xs break-all">
                {request.what}
              </code>
            )}
            {pending.length > 1 ? (
              <p className="text-muted-foreground/70 mt-1 text-ui-xs">
                {pending.length - 1} more after this one.
              </p>
            ) : null}
          </div>
        </div>

        <div className="mt-2.5 flex items-center gap-3">
          {/* No "next time" for a deletion: a yes is to the list above it, and the next one is a
              different list. */}
          {deleting ? null : (
            <label className="text-muted-foreground flex cursor-pointer items-center gap-1.5 text-ui-xs select-none">
              <input
                type="checkbox"
                checked={remember}
                onChange={(event) => setRemember(event.target.checked)}
                className="accent-kith size-3.5"
              />
              Don&apos;t ask again for this
            </label>
          )}
          <div className="flex-1" />
          <Button variant="ghost" size="sm" onClick={() => answer(false)}>
            {deleting ? "Don't" : "Don't allow"}
          </Button>
          <Button variant={deleting ? "destructive" : "default"} size="sm" onClick={() => answer(true)}>
            {deleting ? "Delete" : "Allow"}
          </Button>
        </div>
      </div>
    </div>
  );
}
