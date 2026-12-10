"""Unified page layout model shared by every input format.

PDF text layers, Tesseract OCR output and spreadsheet grids are all normalised
into the same structure — pages of visual *lines*, each split into *segments*
(column cells) made of *words* with bounding boxes. Downstream extraction is
therefore format-agnostic, and every extracted value can point back to the
exact region of the page it came from (evidence highlighting in the UI).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import Any

COLUMN_SEPARATOR = "    "


@dataclass(slots=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 100.0  # 0..100; digital text is 100

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 1e-6)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass(slots=True)
class Segment:
    """A run of words on one visual line separated by normal word spacing."""

    words: list[Word]
    cell_ref: str | None = None  # spreadsheet cell reference, e.g. "Invoice!B4"

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @property
    def conf(self) -> float:
        return sum(w.conf for w in self.words) / len(self.words)


@dataclass(slots=True)
class Line:
    segments: list[Segment]
    page: int = 1
    index: int = 0

    @property
    def text(self) -> str:
        return COLUMN_SEPARATOR.join(s.text for s in self.segments)

    @property
    def words(self) -> list[Word]:
        return [w for s in self.segments for w in s.words]

    @property
    def x0(self) -> float:
        return min(s.x0 for s in self.segments)

    @property
    def x1(self) -> float:
        return max(s.x1 for s in self.segments)

    @property
    def y0(self) -> float:
        return min(s.y0 for s in self.segments)

    @property
    def y1(self) -> float:
        return max(s.y1 for s in self.segments)

    @property
    def conf(self) -> float:
        ws = self.words
        return sum(w.conf for w in ws) / len(ws) if ws else 0.0


@dataclass
class PageContent:
    number: int
    width: float
    height: float
    source: str  # text | ocr | sheet | failed
    lines: list[Line] = field(default_factory=list)
    ocr_confidence: float | None = None
    label: str | None = None
    error: str | None = None
    duration_ms: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def word_count(self) -> int:
        return sum(len(line.words) for line in self.lines)

    def norm_bbox(self, x0: float, y0: float, x1: float, y1: float) -> list[float]:
        """Bounding box normalised to 0..1 page coordinates (for UI overlays)."""
        w, h = self.width or 1.0, self.height or 1.0
        return [
            round(max(0.0, x0 / w), 4),
            round(max(0.0, y0 / h), 4),
            round(min(1.0, x1 / w), 4),
            round(min(1.0, y1 / h), 4),
        ]


def _cluster_rows(words: list[Word]) -> list[list[Word]]:
    """Greedy row clustering on vertical overlap (used when the source engine
    provides no line structure)."""
    rows: list[list[Word]] = []
    row_y0 = row_y1 = 0.0
    for w in sorted(words, key=lambda w: (w.yc, w.x0)):
        if rows:
            overlap = min(w.y1, row_y1) - max(w.y0, row_y0)
            if overlap >= 0.45 * min(w.height, row_y1 - row_y0):
                rows[-1].append(w)
                row_y0 = median(x.y0 for x in rows[-1])
                row_y1 = median(x.y1 for x in rows[-1])
                continue
        rows.append([w])
        row_y0, row_y1 = w.y0, w.y1
    return rows


def _split_segments(words: list[Word], gap_factor: float) -> list[Segment]:
    words = sorted(words, key=lambda w: w.x0)
    threshold = gap_factor * median(w.height for w in words)
    segments: list[Segment] = [Segment([words[0]])]
    for prev, cur in zip(words, words[1:], strict=False):
        if cur.x0 - prev.x1 > threshold:
            segments.append(Segment([cur]))
        else:
            segments[-1].words.append(cur)
    return segments


def group_words_into_lines(
    words: list[Word],
    page_number: int,
    *,
    gap_factor: float = 1.1,
    line_keys: list[object] | None = None,
) -> list[Line]:
    """Build visual rows of column segments from positioned words.

    Stage 1 - text lines: words are grouped by the engine's own line ids when
    available (MuPDF block/line, Tesseract block/par/line), otherwise by
    vertical-overlap clustering. This keeps the word order inside a line intact
    even when neighbouring columns use different line spacing.

    Stage 2 - visual rows: text lines whose vertical centres align (and which
    do not overlap horizontally) are merged into one row, so a label in one
    column and its value in another end up on the same :class:`Line`.

    Segments: within a text line, a horizontal gap wider than ``gap_factor`` x
    the median word height starts a new segment (table cell / layout column).
    """
    pairs = [(w, (line_keys[i] if line_keys else None)) for i, w in enumerate(words)
             if w.text and w.text.strip()]
    if not pairs:
        return []

    if line_keys:
        grouped: dict[object, list[Word]] = {}
        for w, key in pairs:
            grouped.setdefault(key, []).append(w)
        text_lines = list(grouped.values())
        # a single engine "line" can still span far-apart baselines; re-split those
        refined: list[list[Word]] = []
        for tl in text_lines:
            ys = [w.yc for w in tl]
            if max(ys) - min(ys) > 1.2 * median(w.height for w in tl):
                refined.extend(_cluster_rows(tl))
            else:
                refined.append(tl)
        text_lines = refined
    else:
        text_lines = _cluster_rows([w for w, _ in pairs])

    # stage 2: merge aligned text lines into visual rows
    infos = []
    for tl in text_lines:
        segs = _split_segments(tl, gap_factor)
        y0 = median(w.y0 for w in tl)
        y1 = median(w.y1 for w in tl)
        infos.append((segs, y0, y1, min(w.x0 for w in tl), max(w.x1 for w in tl)))
    infos.sort(key=lambda t: ((t[1] + t[2]) / 2, t[3]))

    rows: list[dict] = []
    for segs, y0, y1, x0, x1 in infos:
        yc, h = (y0 + y1) / 2, max(y1 - y0, 1e-6)
        target = None
        for row in rows[-6:]:
            if abs(row["yc"] - yc) <= 0.4 * min(h, row["h"]) and all(
                x1 <= ox0 or x0 >= ox1 for ox0, ox1 in row["spans"]
            ):
                target = row
                break
        if target is None:
            rows.append({"yc": yc, "h": h, "segs": list(segs), "spans": [(x0, x1)]})
        else:
            target["segs"].extend(segs)
            target["spans"].append((x0, x1))

    lines: list[Line] = []
    for row in rows:
        segs = sorted(row["segs"], key=lambda s: s.x0)
        lines.append(Line(segments=segs, page=page_number))
    lines.sort(key=lambda ln: (ln.y0, ln.x0))
    for i, ln in enumerate(lines):
        ln.index = i
    return lines


def lines_from_text(text: str, page_number: int = 1) -> list[Line]:
    """Build a synthetic layout from plain text (used for tests and text-only
    inputs). Columns are detected from runs of 2+ spaces or tabs."""
    import re

    lines: list[Line] = []
    y = 0.0
    for raw in text.splitlines():
        if not raw.strip():
            y += 12
            continue
        segments: list[Segment] = []
        for m in re.finditer(r"\S+(?: \S+)*", raw.replace("\t", "    ")):
            x = float(m.start()) * 6
            words = []
            for wm in re.finditer(r"\S+", m.group(0)):
                wx = x + wm.start() * 6
                words.append(Word(wm.group(0), wx, y, wx + len(wm.group(0)) * 6, y + 10))
            segments.append(Segment(words))
        lines.append(Line(segments=segments, page=page_number, index=len(lines)))
        y += 12
    return lines
