"""What a terminal's output says, as text.

A terminal's bytes are instructions for drawing, not lines: a shell with syntax colouring writes
each letter, steps back and writes it again; a progress bar rewrites one line a hundred times.
Stripping the colour codes leaves all of that in — ``e\\bexit`` for "exit" — so this plays the
bytes onto a small screen and returns what was left standing, which is what a person would read.

Only what a shell session uses is understood: moving the cursor, clearing, wrapping. A full-screen
program (an editor, ``top``) draws with the same moves and reads as its last picture.
"""

from __future__ import annotations

import re

_TOKEN = re.compile(
    r"\x1b\[(?P<args>[0-9;:?<=>]*)[ -/]*(?P<final>[@-~])"  # a control sequence
    r"|\x1b[\]PX^_].*?(?:\x07|\x1b\\)"  # a string: window title, colours, links
    r"|\x1b[()*+#%][0-9A-Za-z]"  # a character set
    r"|\x1b."  # any other two-character escape
    r"|(?P<control>[\x00-\x1f\x7f])"
    r"|(?P<text>[^\x00-\x1f\x7f]+)",
    re.DOTALL,
)


class _Screen:
    def __init__(self, cols: int) -> None:
        self.cols = max(20, cols)
        self.rows: list[list[str]] = [[]]
        #: Rows that continue the one above because the line ran past the edge.
        self.wrapped: set[int] = set()
        self.row = 0
        self.col = 0

    def _reach(self, row: int) -> list[str]:
        while len(self.rows) <= row:
            self.rows.append([])
        return self.rows[row]

    def write(self, text: str) -> None:
        while text:
            if self.col >= self.cols:
                self.row += 1
                self.col = 0
                self.wrapped.add(self.row)
            line = self._reach(self.row)
            part, text = text[: self.cols - self.col], text[self.cols - self.col :]
            if len(line) < self.col:
                line.extend(" " * (self.col - len(line)))
            line[self.col : self.col + len(part)] = part
            self.col += len(part)

    def control(self, char: str) -> None:
        if char == "\n":
            self.row += 1
            self._reach(self.row)
        elif char == "\r":
            self.col = 0
        elif char == "\b":
            self.col = max(0, min(self.col, self.cols) - 1)
        elif char == "\t":
            self.col = min(self.cols - 1, (self.col // 8 + 1) * 8)

    def sequence(self, args: str, final: str) -> None:
        numbers = [int(one) if one.isdigit() else 0 for one in args.split(";")]
        count = max(1, numbers[0])
        line = self._reach(self.row)
        if final == "A":
            self.row = max(0, self.row - count)
        elif final in "Be":
            self.row = min(self.row + count, len(self.rows) - 1)
        elif final in "Ca":
            self.col = min(self.cols - 1, self.col + count)
        elif final == "D":
            self.col = max(0, min(self.col, self.cols) - count)
        elif final in "G`":
            self.col = min(self.cols, count) - 1
        elif final == "K":
            if numbers[0] == 0:
                del line[self.col :]
            elif numbers[0] == 1:
                line[: self.col + 1] = " " * min(len(line), self.col + 1)
            else:
                line.clear()
        elif final == "J":
            if numbers[0] == 0:
                del line[self.col :]
                self._forget_below(self.row)
            elif numbers[0] in (2, 3):
                self.rows, self.wrapped = [[]], set()
                self.row = 0
        elif final in "Hf":
            # The picture has no scrollback to be relative to, so the top is the top of what is
            # here. Right for a program that cleared the screen first, which is who sends this.
            self.row = count - 1
            self.col = max(1, numbers[1] if len(numbers) > 1 else 1) - 1
            self._reach(self.row)
        elif final == "P":
            del line[self.col : self.col + count]
        elif final == "@":
            line[self.col : self.col] = " " * count

    def _forget_below(self, row: int) -> None:
        del self.rows[row + 1 :]
        self.wrapped = {one for one in self.wrapped if one <= row}

    def text(self) -> str:
        lines: list[str] = []
        for index, row in enumerate(self.rows):
            if index in self.wrapped and lines:
                lines[-1] += "".join(row)
            else:
                lines.append("".join(row))
        return "\n".join(line.rstrip() for line in lines).strip("\n")


def plain(output: bytes | str, cols: int = 80) -> str:
    """The text `output` leaves on a terminal `cols` wide."""
    text = output.decode(errors="replace") if isinstance(output, bytes) else output
    screen = _Screen(cols)
    for token in _TOKEN.finditer(text):
        if token["text"]:
            screen.write(token["text"])
        elif token["control"]:
            screen.control(token["control"])
        elif token["final"]:
            screen.sequence(token["args"], token["final"])
    return screen.text()
