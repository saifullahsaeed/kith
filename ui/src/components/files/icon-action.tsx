/** One square icon button, as the viewer's header and its hand-off row both draw it. */
import { useState } from "react";
import type { ReactNode } from "react";
import { Check, Copy } from "lucide-react";

import { IconButton } from "@/components/ui/icon-button";

export function IconAction({
  label,
  onClick,
  icon,
  copyIcon,
}: {
  label: string;
  /** For `copyIcon`, a `false` return (or a rejected promise) means the copy didn't actually
   *  happen — the checkmark only shows when this resolves to anything else. */
  onClick: () => void | boolean | Promise<void | boolean>;
  icon?: ReactNode;
  copyIcon?: boolean;
}) {
  const [hit, setHit] = useState(false);
  return (
    <IconButton
      label={label}
      onClick={() => {
        const result = onClick();
        if (!copyIcon) return;
        Promise.resolve(result)
          .then((ok) => {
            if (ok === false) return;
            setHit(true);
            setTimeout(() => setHit(false), 1600);
          })
          .catch(() => {});
      }}
    >
      {copyIcon ? hit ? <Check className="text-kith" /> : <Copy /> : icon}
    </IconButton>
  );
}
