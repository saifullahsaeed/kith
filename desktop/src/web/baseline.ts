/**
 * Holding a page to a picture kept of it — the arithmetic, with no Electron in it.
 *
 * `look` already compares a page with the last picture *this turn*. A kept one is for tomorrow: the
 * layout that was right last week, after this week's edit to a shared stylesheet. The server keeps
 * the files and sends them; `lookAgainst` in `web-views.ts` takes the new picture and asks here.
 */

type Box = { x: number; y: number; width: number; height: number };

/** Past this share of the page both are shown whole: a crop of most of a page is the page. */
const MOST = 0.4;
/** What is shown around a change: a margin, and never less than this in all, so that one digit is
 *  seen with the line it is in. */
const PAD = 40;
const LEAST = { width: 360, height: 200 };
const GAP = 4;
/** What a size and a display are kept under: "1280x800@2x". The same page on a display of another
 *  sharpness has every letter's edge drawn differently, so one is never held to the other. */
export function keptAs(width: number, height: number, sharpness: number): string {
  return `${width}x${height}@${Math.max(1, Math.round(sharpness * 100) / 100)}x`;
}

/** Two side by side are as wide as one look. */
const SHOWN_AT = 1_280;

/** Make these parts of a BGRA picture the same in any picture: what was asked to be left out. */
export function blankOut(bitmap: Buffer, width: number, height: number, boxes: readonly Box[]): void {
  for (const box of boxes) {
    const left = Math.max(0, Math.floor(box.x));
    const right = Math.min(width, Math.ceil(box.x + box.width));
    const bottom = Math.min(height, Math.ceil(box.y + box.height));
    if (right <= left) continue;
    for (let y = Math.max(0, Math.floor(box.y)); y < bottom; y += 1) bitmap.fill(0, (y * width + left) * 4, (y * width + right) * 4);
  }
}

/** The height two pictures of one viewport share — rounding can leave them a row apart — or 0 when
 *  they are not pictures of the same size at all. */
export function sameHeight(a: number, b: number): number {
  return Math.abs(a - b) <= 2 ? Math.min(a, b) : 0;
}

/** Which part to show of each, in the page's own pixels, and how wide each is then drawn. */
export function sideBySide(box: Box, width: number, height: number): { crop: Box; width: number } {
  const most = (box.width * box.height) / (width * height) > MOST;
  const across = Math.max(PAD, (LEAST.width - box.width) / 2);
  const down = Math.max(PAD, (LEAST.height - box.height) / 2);
  const x = most ? 0 : Math.max(0, Math.floor(box.x - across));
  const y = most ? 0 : Math.max(0, Math.floor(box.y - down));
  const crop = {
    x,
    y,
    width: most ? width : Math.min(width - x, Math.ceil(box.x + box.width + across) - x),
    height: most ? height : Math.min(height - y, Math.ceil(box.y + box.height + down) - y),
  };
  return { crop, width: Math.min(crop.width, Math.floor((SHOWN_AT - GAP) / 2)) };
}

/** "0.4%" of a page, never "0%" of one that differs. */
export function shareOf(pixels: number, width: number, height: number): string {
  const share = (pixels / (width * height)) * 100;
  return share >= 10 ? `${Math.round(share)}%` : `${Math.max(0.1, share).toFixed(1).replace(/\.0$/, "")}%`;
}

