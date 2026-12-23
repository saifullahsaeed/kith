/**
 * Several pictures as one: moments of a page that moves, or a picture beside the one it is held to.
 *
 * **Why one picture.** Motion was looked at by pausing and looking, over and over — in two days of
 * testing two games, 131 waits and 129 looks, each look a picture of its own to pay for. Six moments
 * side by side is one, and shows the thing a single picture cannot: whether it moves, and how.
 *
 * The captions are drawn here, in a small alphabet of dots, because the main process has no
 * canvas to write on — and a caption *in* the picture stays with its frame when he describes it.
 *
 * Pure: BGRA bytes in, BGRA bytes out, as Electron's `NativeImage` holds them.
 */

export interface Cell {
  bitmap: Buffer;
  width: number;
  height: number;
  label: string;
}

/** The caption's height above each picture, and the gap between pictures. */
export const CAPTION = 20;
const GAP = 4;
const DARK = 0x1c;
const SCALE = 2;

/** 5×7 dots, a row a number: only the letters the captions use. */
const DOTS: Record<string, number[]> = {
  "0": [14, 17, 19, 21, 25, 17, 14], "1": [4, 12, 4, 4, 4, 4, 14], "2": [14, 17, 1, 2, 4, 8, 31], "3": [31, 2, 4, 2, 1, 17, 14],
  "4": [2, 6, 10, 18, 31, 2, 2], "5": [31, 16, 30, 1, 1, 17, 14], "6": [6, 8, 16, 30, 17, 17, 14], "7": [31, 1, 2, 4, 8, 8, 8],
  "8": [14, 17, 17, 14, 17, 17, 14], "9": [14, 17, 17, 15, 1, 2, 12], ".": [0, 0, 0, 0, 0, 12, 12], " ": [0, 0, 0, 0, 0, 0, 0],
  s: [0, 0, 15, 16, 14, 1, 30], b: [16, 16, 30, 17, 17, 17, 30], e: [0, 0, 14, 17, 31, 16, 14], f: [6, 9, 8, 28, 8, 8, 8],
  o: [0, 0, 14, 17, 17, 17, 14], r: [0, 0, 22, 25, 16, 16, 16], n: [0, 0, 22, 25, 17, 17, 17], w: [0, 0, 17, 17, 21, 21, 10],
};

/** One caption strip, `width` × `CAPTION`, white on dark. */
export function caption(text: string, width: number): Buffer {
  const out = Buffer.alloc(width * CAPTION * 4, DARK);
  for (let i = 3; i < out.length; i += 4) out[i] = 255;
  let left = 5;
  for (const letter of text.toLowerCase()) {
    const rows = DOTS[letter];
    if (!rows) continue;
    if (left + 5 * SCALE > width) break;
    rows.forEach((row, y) => {
      for (let x = 0; x < 5; x += 1) {
        if (!(row & (1 << (4 - x)))) continue;
        for (let dy = 0; dy < SCALE; dy += 1) {
          for (let dx = 0; dx < SCALE; dx += 1) {
            const i = ((3 + y * SCALE + dy) * width + left + x * SCALE + dx) * 4;
            out.fill(255, i, i + 3);
          }
        }
      }
    });
    left += 6 * SCALE;
  }
  return out;
}

/** The pictures in rows of `columns`, left to right, each under its caption. */
export function sheet(cells: readonly Cell[], columns: number): { bitmap: Buffer; width: number; height: number } {
  const across = Math.max(1, Math.min(columns, cells.length));
  const down = Math.ceil(cells.length / across);
  const w = Math.max(...cells.map((one) => one.width));
  const h = Math.max(...cells.map((one) => one.height)) + CAPTION;
  const width = across * w + (across - 1) * GAP;
  const height = down * h + (down - 1) * GAP;
  const bitmap = Buffer.alloc(width * height * 4, 0x60);
  for (let i = 3; i < bitmap.length; i += 4) bitmap[i] = 255;
  cells.forEach((cell, n) => {
    const x = (n % across) * (w + GAP);
    const y = Math.floor(n / across) * (h + GAP);
    const said = caption(cell.label, cell.width);
    for (let row = 0; row < CAPTION; row += 1) said.copy(bitmap, ((y + row) * width + x) * 4, row * cell.width * 4, (row + 1) * cell.width * 4);
    for (let row = 0; row < cell.height; row += 1) {
      cell.bitmap.copy(bitmap, ((y + CAPTION + row) * width + x) * 4, row * cell.width * 4, (row + 1) * cell.width * 4);
    }
  });
  return { bitmap, width, height };
}

/** How many to a row: wide pages three across, tall ones as many as six. */
export function columnsFor(count: number, width: number, height: number): number {
  if (count <= 3) return count;
  return height > width ? Math.min(6, count) : 3;
}
