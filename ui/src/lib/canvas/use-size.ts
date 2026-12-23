import { useLayoutEffect, useState, type RefObject } from "react";

import type { Size } from "@/lib/canvas/geometry";

/** An element's size, kept current as the column is resized. */
export function useSize(ref: RefObject<HTMLElement | null>): Size {
  const [size, setSize] = useState<Size>({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => {
      const box = node.getBoundingClientRect();
      setSize((was) => (was.width === box.width && was.height === box.height ? was : { width: box.width, height: box.height }));
    };
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(node);
    return () => watch.disconnect();
  }, [ref]);
  return size;
}
