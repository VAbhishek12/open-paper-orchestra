"""Which word in the LaTeX text belongs to which word in the PDF, in both directions.

LaTeX's own link (SyncTeX) only knows lines, and one line of text is often a whole paragraph. So the words themselves are
compared: a run of equal words ties a place in the PDF to a place in the text, and the gaps between two tied places are
filled in order. It also works after the text was changed, because the map is made from the text as it is now.
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from collections import Counter, defaultdict
from difflib import SequenceMatcher

WORD = re.compile(r"[^\W_]+(?:[.,]\d+)*")
# parts of the text that are never printed: comments, names of commands, labels, options, file names, sizes
SILENT = re.compile(
    r"(?<!\\)%.*"
    r"|\\(?:label|ref|eqref|[cC]ref|autoref|pageref|[cC]ite[a-z]*|nocite|includegraphics|input|include|bibliography|bibliographystyle|"
    r"usepackage|documentclass|begin|end|vspace|hspace|setlength|definecolor|color|url)\*?(?:\[[^\]]*\])*(?:\{[^{}]*\})?"
    r"|\\(?:textcolor|resizebox|href)\*?\{[^{}]*\}(?:\{!\})?|\\[a-zA-Z@]+\*?|^@\w+\{[^,]*,|^\s*\w+\s*=", re.M)


def norm(word: str) -> str:
    word = unicodedata.normalize("NFKD", word).lower()
    return "".join(c for c in word if not unicodedata.combining(c)).replace(",", "")


def text_words(files: dict[str, str]) -> list[tuple]:
    """(word, file, start, end) for every printed word, main.tex first."""
    out = []
    for name in sorted(files, key=lambda n: (n != "main.tex", n.endswith(".bib"), n)):
        if not name.endswith((".tex", ".bib")):
            continue
        shown = SILENT.sub(lambda m: " " * len(m.group()), files[name])
        out += [(norm(m.group()), name, m.start(), m.end()) for m in WORD.finditer(shown)]
    return out


def pdf_words(doc) -> list[tuple]:
    """(word, page, [boxes]) in reading order. A word cut at the end of a line is one word with two boxes."""
    out, cut = [], False
    for n, page in enumerate(doc):
        w, h = page.rect.width, page.rect.height
        block = None
        words = page.get_text("words", sort=False)
        ruler = Counter(round(v[0] / 4) for v in words if re.fullmatch(r"\d{3}", v[4]))  # line numbers of a review copy
        for x0, y0, x1, y1, raw, b, *_ in words:
            if re.fullmatch(r"\d{3}", raw) and max(ruler[round(x0 / 4) + d] for d in (-1, 0, 1)) > 25:
                continue
            box = (x0 / w, y0 / h, x1 / w, y1 / h)
            parts = list(WORD.finditer(unicodedata.normalize("NFKC", raw)))
            if not parts:
                continue
            size = max(len(raw), 1)
            for i, m in enumerate(parts):  # "low-rank" is two words: each gets its share of the box
                part = (box[0] + (box[2] - box[0]) * m.start() / size, box[1],
                        box[0] + (box[2] - box[0]) * min(m.end() / size, 1), box[3])
                if cut and i == 0 and b == block and out and out[-1][1] == n + 1:
                    first = out.pop()
                    out.append((first[0] + norm(m.group()), n + 1, [*first[2], part]))
                else:
                    out.append((norm(m.group()), n + 1, [part]))
            cut, block = raw.endswith(("-", "\u00ad", "\u2010")), b
    return out


def align(pdf: list[str], src: list[str], run: int = 3) -> list[int | None]:
    """For each PDF word the number of its word in the text, or None."""
    index = defaultdict(list)
    for j in range(len(src) - run + 1):
        index[tuple(src[j:j + run])].append(j)
    to: list[int | None] = [None] * len(pdf)
    i, last = 0, 0
    while i <= len(pdf) - run:
        best = None
        for j in index.get(tuple(pdf[i:i + run]), ()):
            n = run
            while i + n < len(pdf) and j + n < len(src) and pdf[i + n] == src[j + n]:
                n += 1
            rank = (min(n, 40), -abs(j - last))  # the longest equal run wins, then the one closest to where we are
            if best is None or rank > best[0]:
                best = (rank, j, n)
        if best:
            _, j, n = best
            for k in range(n):
                to[i + k] = j + k
            i, last = i + n, j + n
        else:
            i += 1
    # fill the gaps between tied places, where single words (after a formula or a citation) are enough
    tied = [i for i, j in enumerate(to) if j is not None]
    used = {to[i] for i in tied}
    for a, b in zip([-1, *tied], [*tied, len(pdf)], strict=True):
        if b - a < 2 or b - a > 60:
            continue
        lo = to[a] + 1 if a >= 0 else 0
        hi = to[b] if b < len(pdf) else min(lo + 60, len(src))
        if not 0 < hi - lo <= 80:
            if a >= 0:
                hi = min(lo + (b - a) + 8, len(src))
            else:
                continue
        for m in SequenceMatcher(None, pdf[a + 1:b], src[lo:hi], autojunk=False).get_matching_blocks():
            for k in range(m.size):
                if lo + m.b + k not in used:
                    to[a + 1 + m.a + k] = lo + m.b + k
                    used.add(lo + m.b + k)
    return to


class Map:
    def __init__(self, doc, files: dict[str, str]):
        self.files, self.src, self.pdf = files, text_words(files), pdf_words(doc)
        # equal words with a hyphen inside are cut the same way on both sides, so joined ones are looked up as they are
        self.to = align([w[0] for w in self._joined()], [w[0] for w in self.src])
        self.back: dict[int, int] = {}
        for i, j in enumerate(self.to):
            if j is not None:
                self.back.setdefault(j, i)
        self.known = sorted(self.back)
        self.pictures = [(n + 1, (b[0] / p.rect.width, b[1] / p.rect.height, b[2] / p.rect.width, b[3] / p.rect.height))
                         for n, p in enumerate(doc) for b in (i["bbox"] for i in p.get_image_info())]

    def _joined(self):
        """A cut "low-" + "rank" really is two words in the text. Split it again when the text has no "lowrank"."""
        have, out = {w[0] for w in self.src}, []
        for word, page, boxes in self.pdf:
            if len(boxes) == 2 and word not in have:
                for k in range(1, len(word)):
                    if word[:k] in have and word[k:] in have and k > 1 and len(word) - k > 1:
                        out += [(word[:k], page, boxes[:1]), (word[k:], page, boxes[1:])]
                        break
                else:
                    out.append((word, page, boxes))
            else:
                out.append((word, page, boxes))
        self.pdf = out
        return out

    def _place(self, name: str, a: int, b: int, exact: bool) -> dict:
        text = self.files[name]
        start = text.rfind("\n", 0, a) + 1

        def js(s):  # the browser counts in UTF-16
            return len(s.encode("utf-16-le")) // 2
        return {"file": name, "line": text.count("\n", 0, a) + 1, "column": js(text[start:a]), "length": js(text[a:b]),
                "exact": exact}

    def _tied(self, start: int, step: int, page: int) -> int | None:
        """The nearest word on this page, before or after, whose place in the text is known."""
        for k in range(start + step, start + 40 * step, step):
            if not 0 <= k < len(self.pdf) or self.pdf[k][1] != page:
                return None
            if self.to[k] is not None:
                return k
        return None

    def _in_entry(self, word: str, neighbours: list) -> dict | None:
        """Names in the reference list stand in another order in the .bib file: look inside the same entry."""
        for k in neighbours:
            _, name, a, _ = self.src[self.to[k]]
            if name.endswith(".bib"):
                text = self.files[name]
                start, end = text.rfind("\n@", 0, a) + 1, text.find("\n@", a)
                for w, n, b, e in self.src:
                    if n == name and start <= b < (end if end >= 0 else len(text)) and w == word:
                        return self._place(n, b, e, True)
        return None

    def to_text(self, page: int, x: float, y: float) -> dict | None:
        """The place in the text for a click in the PDF."""
        for n, (x0, y0, x1, y1) in self.pictures:
            if n == page and x0 <= x <= x1 and y0 <= y <= y1:
                spot = self._picture(page, x0, x1, y1)
                if spot:
                    return spot
        near = []
        for i, (_, n, boxes) in enumerate(self.pdf):
            if n == page:
                near.append((min(max(b[0] - x, 0, x - b[2]) + 2.5 * max(b[1] - y, 0, y - b[3]) for b in boxes), i))
        if not near:
            return None
        far, i = min(near)
        if self.to[i] is not None:
            _, name, a, b = self.src[self.to[i]]
            return self._place(name, a, b, far < 0.03)
        # a formula, a citation or a heading number: look at the known words on both sides
        left, right = self._tied(i, -1, page), self._tied(i, 1, page)
        sides = [k for k in (right, left) if k is not None]
        spot = self._in_entry(self.pdf[i][0], sides)
        if spot:
            return spot
        if right == i + 1 and re.fullmatch(r"\d(\.\d+)*", self.pdf[i][0]) and "\\" in self.files[self.src[self.to[right]][1]][
                max(self.src[self.to[right]][2] - 14, 0):self.src[self.to[right]][2]]:  # "2.4" in front of a heading
            _, name, a, b = self.src[self.to[right]]
            return self._place(name, a, b, True)
        if left is not None and right is not None:
            a, b = self.src[self.to[left]], self.src[self.to[right]]
            if a[1] == b[1] and 0 < b[2] - a[3] < 600:
                gap = self.files[a[1]][a[3]:b[2]]
                lead = len(gap) - len(gap.lstrip(" \t\n.,;:)}~"))
                return self._place(a[1], a[3] + lead, max(a[3] + len(gap.rstrip()), a[3] + lead), True)
        k = left if left is not None else right
        if k is None:
            k = min(((d, j) for d, j in near if self.to[j] is not None), default=(0, None))[1]
        if k is None:
            return None
        _, name, a, b = self.src[self.to[k]]
        return self._place(name, a, b, False)

    def _picture(self, page, x0, x1, bottom) -> dict | None:
        """A click on a figure goes to its \\includegraphics, found through the caption under it."""
        under = sorted((boxes[0][1], i) for i, (_, n, boxes) in enumerate(self.pdf) if n == page and self.to[i] is not None
                       and bottom - 0.01 <= boxes[0][1] < bottom + 0.12 and x0 - 0.1 <= boxes[0][0] <= x1 + 0.1)
        for _, i in under[:12]:
            _, name, a, _ = self.src[self.to[i]]
            text = self.files[name]
            start, end = text.rfind("\\begin{figure", 0, a), text.find("\\end{figure", a)
            if start >= 0 and end >= 0 and "\\end{figure" not in text[start:a]:
                m = re.search(r"\\includegraphics\*?(?:\[[^\]]*\])?\{[^}]*\}", text[start:end])
                if m:
                    return self._place(name, start + m.start(), start + m.end(), True)
        return None

    def to_pdf(self, name: str, line: int, column: int) -> dict | None:
        """The page and the boxes of the word at this place of the text."""
        text = self.files.get(name)
        if text is None or not self.known:
            return None
        lines = text.split("\n")
        line = max(1, min(line, len(lines)))
        row = lines[line - 1]
        at = sum(len(s) + 1 for s in lines[:line - 1]) + len(row.encode("utf-16-le")[:2 * column].decode("utf-16-le", "ignore"))
        of_file = [j for j in self.known if self.src[j][1] == name]
        if not of_file:
            return None
        starts = [self.src[j][2] for j in of_file]
        k = bisect_left(starts, at + 1)
        options = [of_file[m] for m in (k - 1, k) if 0 <= m < len(of_file)]

        def distance(j):
            _, _, a, b = self.src[j]
            return max(a - at, 0, at - b)
        j = min(options, key=distance)
        i = self.back[j]
        return {"page": self.pdf[i][1], "boxes": [[round(v, 5) for v in b] for b in self.pdf[i][2]], "exact": distance(j) == 0}
