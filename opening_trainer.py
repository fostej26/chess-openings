#!/usr/bin/env python3
"""
Opening Trainer: learn and drill chess opening lines on a chess.com-style board.

    python opening_trainer.py

Openings live in the ./openings folder as JSON files (see README.md);
drop a new file there and it appears in the main menu.
"""
from __future__ import annotations

import array
import json
import math
import random
import re
import os
import sys
import threading
import warnings
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
warnings.filterwarnings("ignore", message="pkg_resources is deprecated")
try:
    import chess
    import pygame
except ImportError as exc:  # pragma: no cover
    sys.exit(f"Missing dependency '{exc.name}'. Install with:  pip install -r requirements.txt")

BASE_DIR = Path(__file__).resolve().parent
OPENINGS_DIR = BASE_DIR / "openings"
PROGRESS_FILE = BASE_DIR / "progress.json"

MASTERY_STREAK = 3          # perfect runs in a row to count a line as mastered
OPPONENT_DELAY = 0.45       # seconds before the opponent replies
WRONG_MOVE_TIME = 0.75      # seconds a wrong move stays on the board
AUTO_HINT_AFTER = 2         # wrong tries at one position before the arrow appears

PIECE_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
START_COUNT = {chess.PAWN: 8, chess.KNIGHT: 2, chess.BISHOP: 2, chess.ROOK: 2, chess.QUEEN: 1}


def captured_by(board: chess.Board, color: bool) -> list[int]:
    """Piece types `color` has taken from the other side, most valuable first.
    A promoted piece counts as the pawn it came from."""
    other = not color
    have = {t: len(board.pieces(t, other)) for t in START_COUNT}
    promoted = sum(max(0, have[t] - START_COUNT[t]) for t in START_COUNT if t != chess.PAWN)
    missing = {t: max(0, START_COUNT[t] - have[t]) for t in START_COUNT}
    missing[chess.PAWN] = max(0, missing[chess.PAWN] - promoted)
    return [t for t in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN)
            for _ in range(missing[t])]


def material(board: chess.Board, color: bool) -> int:
    return sum(PIECE_VALUES[t] * len(board.pieces(t, color)) for t in PIECE_VALUES)


# ---------------------------------------------------------------- colours ---
BG = (49, 46, 43)
PANEL = (38, 36, 33)
PANEL_DARK = (30, 28, 26)
PANEL_ROW = (37, 35, 32)
PANEL_HOVER = (60, 57, 53)
TEXT = (255, 255, 255)
TEXT_DIM = (190, 189, 186)
TEXT_MUTED = (135, 133, 130)
GREEN = (129, 182, 76)
GREEN_HOVER = (150, 200, 95)
GREEN_SHADOW = (69, 116, 61)
BTN = (63, 61, 58)
BTN_HOVER = (78, 76, 72)
BTN_SHADOW = (40, 38, 35)
BLUE = (66, 133, 196)
RED = (202, 52, 49)
LIGHT_SQ = (235, 236, 208)
DARK_SQ = (115, 149, 82)
HL_YELLOW = (255, 255, 51, 127)
HL_RED = (235, 97, 80, 200)
MARK_RED = (235, 97, 80, 204)
ARROW_USER = (255, 170, 0, 205)
ARROW_HINT = (72, 160, 230, 215)

UI_FONTS = "segoeui,helveticaneue,helvetica,arial,dejavusans"


def now() -> float:
    return pygame.time.get_ticks() / 1000.0


# ------------------------------------------------------------ opening data ---
class Line:
    def __init__(self, name: str, sans: list[str], comments: dict[int, str], games: int = 0):
        self.name = name
        self.games = games          # master/database games reaching the end of the line (0 = unknown)
        self.sans = sans            # normalised SAN moves from the start position
        self.comments = comments    # ply index -> comment shown after that move


class Opening:
    def __init__(self, key: str, name: str, description: str, color: bool, lines: list[Line],
                 path: Path | None = None, database: dict | None = None):
        self.key = key
        self.name = name
        self.description = description
        self.color = color          # side the student plays
        self.lines = lines
        self.path = path
        self.database = database    # settings for downloading lines from Lichess (None = hand-written only)

    def source_text(self) -> str:
        if not self.database or not self.lines:
            return ""
        used = self.database.get("used_source")
        src = {"lichess": "Lichess rated games", "masters": "Lichess masters games"}.get(used, "")
        when = self.database.get("updated")
        return f"{src}, updated {when}" if src and when else src


_TOKEN_RE = re.compile(r"\{[^}]*\}|[^\s{}]+")
_MOVE_NUMBER_RE = re.compile(r"^\d+\.(\.\.)?")
_RESULTS = {"*", "1-0", "0-1", "1/2-1/2"}


def parse_moves(text: str) -> tuple[list[str], dict[int, str]]:
    """Parse PGN-like movetext: '1. e4 e5 2. Nf3 {comment} Nc6'."""
    sans: list[str] = []
    comments: dict[int, str] = {}
    for tok in _TOKEN_RE.findall(text):
        if tok.startswith("{"):
            if sans:
                i = len(sans) - 1
                comments[i] = (comments.get(i, "") + " " + tok[1:-1].strip()).strip()
            continue
        tok = _MOVE_NUMBER_RE.sub("", tok).rstrip("!?")
        if tok and tok not in _RESULTS and not tok.startswith("$"):
            sans.append(tok)
    return sans, comments


def load_openings() -> list[Opening]:
    openings: list[Opening] = []
    if not OPENINGS_DIR.is_dir():
        return openings
    for path in sorted(OPENINGS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Skipping {path.name}: {exc}")
            continue
        color = chess.BLACK if str(data.get("color", "white")).lower().startswith("b") else chess.WHITE
        lines: list[Line] = []
        for i, raw in enumerate(data.get("lines", [])):
            name = raw.get("name") or f"Line {i + 1}"
            sans, comments = parse_moves(raw.get("moves", ""))
            board = chess.Board()
            clean: list[str] = []
            try:
                for san in sans:
                    move = board.parse_san(san)
                    clean.append(board.san(move))
                    board.push(move)
            except ValueError as exc:
                print(f"{path.name}: line '{name}' has an illegal move '{san}' ({exc}); skipped")
                continue
            if clean:
                lines.append(Line(name, clean, comments, int(raw.get("games") or 0)))
        database = data.get("database") if isinstance(data.get("database"), dict) else None
        if lines or database:
            openings.append(Opening(path.stem, data.get("name", path.stem), data.get("description", ""),
                                    color, lines, path, database))
    return openings


class Download:
    """Fetches an opening's lines from the Lichess explorer on a background thread."""

    def __init__(self, opening: Opening):
        self.key = opening.key
        self.path = opening.path
        self.lookups = 0
        self.lines = 0
        self.error: str | None = None
        self.finished = False
        self.handled = False
        threading.Thread(target=self._run, daemon=True).start()

    def _tick(self, lookups: int) -> None:
        self.lookups = lookups

    def _run(self) -> None:
        try:
            import fetch_lines
            self.lines = len(fetch_lines.update_file(self.path, on_request=self._tick, log=lambda s: None))
        except Exception as exc:  # shown in the app; the thread must not die silently
            self.error = str(exc) or exc.__class__.__name__
        finally:
            self.finished = True


class Node:
    """A position in the repertoire tree; children are keyed by UCI move."""
    __slots__ = ("children", "lines", "comment")

    def __init__(self):
        self.children: dict[str, Node] = {}
        self.lines: list[Line] = []
        self.comment = ""


def build_tree(lines: list[Line]) -> Node:
    root = Node()
    for line in lines:
        board = chess.Board()
        node = root
        root.lines.append(line)
        for i, san in enumerate(line.sans):
            move = board.parse_san(san)
            child = node.children.get(move.uci())
            if child is None:
                child = node.children[move.uci()] = Node()
            child.lines.append(line)
            if not child.comment and i in line.comments:
                child.comment = line.comments[i]
            board.push(move)
            node = child
    return root


def move_label(ply: int, san: str) -> str:
    n = ply // 2 + 1
    return f"{n}.{san}" if ply % 2 == 0 else f"{n}...{san}"


def format_moves(sans: list[str], start: int = 0) -> str:
    parts = []
    for i in range(start, len(sans)):
        if i % 2 == 0:
            parts.append(f"{i // 2 + 1}.{sans[i]}")
        elif i == start:
            parts.append(move_label(i, sans[i]))
        else:
            parts.append(sans[i])
    return " ".join(parts)


def common_prefix(lines: list[Line]) -> int:
    if len(lines) < 2:
        return 0
    n = 0
    for moves in zip(*(l.sans for l in lines)):
        if len(set(moves)) != 1:
            break
        n += 1
    return n


# ---------------------------------------------------------------- progress ---
class Progress:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def stats(self, opening: Opening, line: Line) -> dict:
        return self.data.get(opening.key, {}).get(line.name, {"completed": 0, "perfect": 0, "streak": 0})

    def mastered(self, opening: Opening, line: Line) -> bool:
        return self.stats(opening, line).get("streak", 0) >= MASTERY_STREAK

    def record(self, opening: Opening, line: Line, perfect: bool) -> None:
        s = self.data.setdefault(opening.key, {}).setdefault(
            line.name, {"completed": 0, "perfect": 0, "streak": 0})
        s["completed"] += 1
        if perfect:
            s["perfect"] += 1
            s["streak"] = s.get("streak", 0) + 1
        else:
            s["streak"] = 0
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError as exc:
            print(f"Could not save progress: {exc}")


# ------------------------------------------------------------------ pieces ---
class PieceSet:
    """Flat, simple pieces drawn from basic shapes: one solid colour with an
    even dark outline. Shapes are laid out on a 100x100 grid, drawn 4x larger
    and scaled down for smooth edges."""
    SS = 4                  # supersampling factor
    FILL = {chess.WHITE: (250, 250, 248), chess.BLACK: (70, 68, 66)}
    EDGE = {chess.WHITE: (45, 45, 45), chess.BLACK: (20, 20, 20)}

    def __init__(self):
        self.cache: dict = {}

    def get(self, piece: chess.Piece, size: int) -> pygame.Surface:
        key = (piece.piece_type, piece.color, size)
        if key not in self.cache:
            if len(self.cache) > 200:
                self.cache.clear()
            self.cache[key] = self._render(piece, size)
        return self.cache[key]

    @staticmethod
    def _shapes(kind: int) -> tuple[list, list]:
        """(body, details) for one piece type. Each item is ("poly", points),
        ("circle", (x, y, r)), ("rect", (x, y, w, h)) or ("line", (x1, y1, x2, y2, w))."""
        base = [("rect", (22, 82, 56, 10)), ("rect", (28, 74, 44, 10))]
        if kind == chess.PAWN:
            return [("rect", (26, 82, 48, 10)), ("poly", [(42, 46), (58, 46), (66, 84), (34, 84)]),
                    ("rect", (36, 44, 28, 7)), ("circle", (50, 33, 13))], []
        if kind == chess.ROOK:
            return base + [("poly", [(32, 42), (68, 42), (70, 76), (30, 76)]), ("rect", (26, 34, 48, 10)),
                           ("rect", (26, 18, 12, 18)), ("rect", (44, 18, 12, 18)), ("rect", (62, 18, 12, 18))],                    [("line", (30, 44, 70, 44, 3))]
        if kind == chess.KNIGHT:
            return base + [("poly", [(34, 76), (38, 62), (50, 50), (40, 52), (30, 58), (22, 54), (20, 46),
                                     (38, 28), (42, 16), (50, 22), (60, 22), (70, 34), (74, 52), (72, 76)])],                    [("circle", (44, 34, 3.5))]
        if kind == chess.BISHOP:
            return base + [("poly", [(42, 56), (58, 56), (64, 76), (36, 76)]), ("rect", (36, 54, 28, 7)),
                           ("poly", [(50, 18), (64, 34), (66, 44), (60, 56), (40, 56), (34, 44), (36, 34)]),
                           ("circle", (50, 15, 5.5))],                    [("line", (57, 30, 49, 41, 3.5))]
        if kind == chess.QUEEN:
            return base + [("poly", [(22, 28), (34, 54), (37, 20), (45, 50), (50, 15), (55, 50), (63, 20),
                                     (66, 54), (78, 28), (68, 76), (32, 76)]),
                           ("circle", (22, 26, 5)), ("circle", (37, 18, 5)), ("circle", (50, 13, 5)),
                           ("circle", (63, 18, 5)), ("circle", (78, 26, 5))],                    [("line", (33, 66, 67, 66, 3))]
        # king
        return base + [("poly", [(26, 46), (36, 34), (64, 34), (74, 46), (64, 76), (36, 76)]),
                       ("rect", (46, 8, 8, 28)), ("rect", (38, 15, 24, 8))],                [("line", (33, 66, 67, 66, 3))]

    def _render(self, piece: chess.Piece, size: int) -> pygame.Surface:
        big = max(8, size) * self.SS
        k = big / 100
        body, details = self._shapes(piece.piece_type)
        fill, edge = self.FILL[piece.color], self.EDGE[piece.color]

        def draw(surf, items, color):
            for kind, v in items:
                if kind == "poly":
                    pygame.draw.polygon(surf, color, [(x * k, y * k) for x, y in v])
                elif kind == "circle":
                    pygame.draw.circle(surf, color, (v[0] * k, v[1] * k), v[2] * k)
                elif kind == "rect":
                    pygame.draw.rect(surf, color, pygame.Rect(*(round(c * k) for c in v)),
                                     border_radius=round(2 * k))
                elif kind == "line":
                    pygame.draw.line(surf, color, (v[0] * k, v[1] * k), (v[2] * k, v[3] * k), round(v[4] * k))

        shape = pygame.Surface((big, big), pygame.SRCALPHA)
        draw(shape, body, fill)
        mask = pygame.mask.from_surface(shape)
        outline = mask.to_surface(setcolor=(*edge, 255), unsetcolor=(0, 0, 0, 0))
        t = max(self.SS, round(3.2 * k))          # outline thickness
        comp = pygame.Surface((big, big), pygame.SRCALPHA)
        for dx in range(-t, t + 1, max(1, t // 4)):
            for dy in range(-t, t + 1, max(1, t // 4)):
                if dx * dx + dy * dy <= t * t:
                    comp.blit(outline, (dx, dy))
        comp.blit(shape, (0, 0))
        draw(comp, details, edge)
        small = pygame.transform.smoothscale(comp, (size, size))
        return small.subsurface(small.get_bounding_rect()).copy()


# ------------------------------------------------------------------ sounds ---
class Sounds:
    """Small synthesised move sounds, so no audio files are needed."""

    def __init__(self):
        self.sounds: dict[str, pygame.mixer.Sound] = {}
        try:
            init = pygame.mixer.get_init()
            if not init:
                pygame.mixer.init()
                init = pygame.mixer.get_init()
            if not init or abs(init[1]) != 16:
                return
            self.rate, self.channels = init[0], init[2]
            self.sounds = {
                "move": self._synth(0.10, [(0, 420, 0.5, 45), (0, 840, 0.12, 70)], noise=0.35),
                "capture": self._synth(0.14, [(0, 280, 0.7, 32), (0, 560, 0.2, 50)], noise=0.55),
                "wrong": self._synth(0.30, [(0, 196, 0.35, 7), (0, 185, 0.35, 7)]),
                "done": self._synth(0.75, [(0.00, 523.3, 0.28, 5), (0.09, 659.3, 0.28, 5),
                                           (0.18, 784.0, 0.28, 4), (0.27, 1046.5, 0.24, 4)]),
            }
        except (pygame.error, ValueError, TypeError):
            self.sounds = {}

    def _synth(self, dur, partials, noise=0.0) -> pygame.mixer.Sound:
        n = int(self.rate * dur)
        fade = max(1, int(self.rate * 0.01))
        rng = random.Random(7)
        buf = array.array("h")
        for i in range(n):
            t = i / self.rate
            v = 0.0
            for start, freq, amp, decay in partials:
                if t >= start:
                    tt = t - start
                    v += amp * math.exp(-tt * decay) * math.sin(2 * math.pi * freq * tt)
            if noise:
                v += noise * math.exp(-t * 90) * rng.uniform(-1, 1)
            if i > n - fade:
                v *= (n - i) / fade
            s = int(max(-1.0, min(1.0, v)) * 20000)
            buf.extend([s] * self.channels)
        return pygame.mixer.Sound(buffer=buf.tobytes())

    def play(self, name: str) -> None:
        if name in self.sounds:
            self.sounds[name].play()


# --------------------------------------------------------------- UI basics ---
class UI:
    def __init__(self):
        self.scale = 1.0
        self._fonts: dict = {}

    def px(self, v: float) -> int:
        return int(round(v * self.scale))

    def font(self, size: int, bold: bool = False) -> pygame.font.Font:
        key = (max(8, self.px(size)), bold)
        if key not in self._fonts:
            self._fonts[key] = pygame.font.SysFont(UI_FONTS, key[0], bold=bold)
        return self._fonts[key]

    def text(self, surf, text, pos, size=16, color=TEXT, bold=False, anchor="topleft", max_width=None):
        font = self.font(size, bold)
        if max_width is not None:
            text = ellipsize(font, text, max_width)
        img = font.render(text, True, color)
        rect = img.get_rect(**{anchor: pos})
        surf.blit(img, rect)
        return rect


def ellipsize(font, text: str, max_w: int) -> str:
    if font.size(text)[0] <= max_w:
        return text
    while text and font.size(text + "…")[0] > max_w:
        text = text[:-1]
    return text + "…"


def wrap(font, text: str, max_w: int) -> list[str]:
    out: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            test = f"{cur} {word}".strip()
            if not cur or font.size(test)[0] <= max_w:
                cur = test
            else:
                out.append(cur)
                cur = word
        out.append(cur)
    return out


def draw_check(surf, center, size, color, width):
    cx, cy = center
    pts = [(cx - size * 0.42, cy + size * 0.02), (cx - size * 0.12, cy + size * 0.32),
           (cx + size * 0.45, cy - size * 0.30)]
    pygame.draw.lines(surf, color, False, pts, width)


def draw_cross(surf, center, size, color, width):
    cx, cy = center
    d = size * 0.32
    pygame.draw.line(surf, color, (cx - d, cy - d), (cx + d, cy + d), width)
    pygame.draw.line(surf, color, (cx - d, cy + d), (cx + d, cy - d), width)


def draw_chevron(surf, center, size, color, width):
    cx, cy = center
    pygame.draw.lines(surf, color, False, [(cx - size * 0.2, cy - size * 0.4), (cx + size * 0.2, cy),
                                           (cx - size * 0.2, cy + size * 0.4)], width)


class Button:
    def __init__(self, rect, label, action, kind="secondary", size=16, enabled=True, clip=None):
        self.rect = pygame.Rect(rect)
        self.label = label
        self.action = action
        self.kind = kind
        self.size = size
        self.enabled = enabled
        self.clip = clip

    def hovered(self) -> bool:
        pos = pygame.mouse.get_pos()
        return (self.enabled and self.rect.collidepoint(pos)
                and (self.clip is None or self.clip.collidepoint(pos)))

    def draw(self, surf, ui: UI):
        if self.clip is not None:
            surf.set_clip(self.clip)
        if self.kind == "primary" and self.enabled:
            base, hover, shadow = GREEN, GREEN_HOVER, GREEN_SHADOW
        else:
            base, hover, shadow = BTN, BTN_HOVER, BTN_SHADOW
        radius = ui.px(6)
        drop = max(2, ui.px(3))
        pygame.draw.rect(surf, shadow, self.rect, border_radius=radius)
        top = pygame.Rect(self.rect.x, self.rect.y, self.rect.width, self.rect.height - drop)
        pygame.draw.rect(surf, hover if self.hovered() else base, top, border_radius=radius)
        ui.text(surf, self.label, top.center, self.size, TEXT if self.enabled else TEXT_MUTED, True,
                anchor="center", max_width=top.width - ui.px(8))
        if self.clip is not None:
            surf.set_clip(None)

    def handle(self, event) -> bool:
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.hovered():
            self.action()
            return True
        return False


class Scene:
    def __init__(self, app: "App"):
        self.app = app
        self.ui = app.ui
        self.buttons: list[Button] = []

    def layout(self, w: int, h: int) -> None:
        pass

    def handle(self, event) -> bool:
        for b in list(self.buttons):
            if b.handle(event):
                return True
        return False

    def update(self) -> None:
        pass

    def refresh(self) -> None:
        """Called after the openings were reloaded from disk."""

    def draw(self, surf) -> None:
        for b in self.buttons:
            b.draw(surf, self.ui)


# --------------------------------------------------------------- main menu ---
class MenuScene(Scene):
    def __init__(self, app):
        super().__init__(app)
        self.scroll = 0
        self.cards: list[tuple[pygame.Rect, Opening]] = []

    def layout(self, w, h):
        ui = self.ui
        self.w, self.h = w, h
        cw = min(ui.px(780), w - ui.px(60))
        x = (w - cw) // 2
        self.list_rect = pygame.Rect(0, ui.px(175), w, h - ui.px(175) - ui.px(40))
        ch, gap = ui.px(108), ui.px(14)
        total = len(self.app.openings) * (ch + gap)
        self.scroll = max(0, min(self.scroll, total - self.list_rect.height))
        self.cards = [(pygame.Rect(x, self.list_rect.y + i * (ch + gap) - self.scroll, cw, ch), op)
                      for i, op in enumerate(self.app.openings)]

    def handle(self, event):
        if event.type == pygame.MOUSEWHEEL:
            self.scroll -= event.y * self.ui.px(50)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if self.list_rect.collidepoint(event.pos):
                for rect, op in self.cards:
                    if rect.collidepoint(event.pos):
                        self.app.goto(OpeningScene(self.app, op))
                        return True
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.app.running = False
        return False

    def draw(self, surf):
        ui = self.ui
        surf.fill(BG)
        tile, gap, ty = ui.px(48), ui.px(14), ui.px(46)
        title_w = ui.font(40, True).size("Opening Trainer")[0]
        tx = (self.w - tile - gap - title_w) // 2
        icon = pygame.Rect(tx, ty, tile, tile)
        pygame.draw.rect(surf, GREEN, icon, border_radius=ui.px(8))
        knight = self.app.pieces.get(chess.Piece(chess.KNIGHT, chess.WHITE), int(tile * 0.95))
        surf.blit(knight, knight.get_rect(center=icon.center))
        ui.text(surf, "Opening Trainer", (icon.right + gap, icon.centery), 40, TEXT, True, anchor="midleft")
        ui.text(surf, "Choose an opening to learn and practise", (self.w // 2, ty + tile + ui.px(18)), 18,
                TEXT_DIM, anchor="midtop")

        if not self.app.openings:
            ui.text(surf, f"No openings found. Add JSON files to {OPENINGS_DIR}", (self.w // 2, self.h // 2), 17,
                    TEXT_MUTED, anchor="center")
            return

        mouse = pygame.mouse.get_pos()
        surf.set_clip(self.list_rect)
        for rect, op in self.cards:
            if rect.bottom < self.list_rect.top or rect.top > self.list_rect.bottom:
                continue
            hover = rect.collidepoint(mouse) and self.list_rect.collidepoint(mouse)
            pygame.draw.rect(surf, PANEL_HOVER if hover else PANEL, rect, border_radius=ui.px(10))
            pad = ui.px(18)
            icon = pygame.Rect(rect.x + pad, rect.y + pad, rect.height - 2 * pad, rect.height - 2 * pad)
            pygame.draw.rect(surf, DARK_SQ if op.color == chess.WHITE else LIGHT_SQ, icon, border_radius=ui.px(8))
            king = self.app.pieces.get(chess.Piece(chess.KING, op.color), int(icon.height * 0.95))
            surf.blit(king, king.get_rect(center=icon.center))

            mastered = sum(self.app.progress.mastered(op, l) for l in op.lines)
            right = rect.right - pad
            draw_chevron(surf, (right - ui.px(6), rect.centery), ui.px(22), TEXT_DIM, max(2, ui.px(3)))
            stat_font = ui.font(14, True)
            dl = self.app.downloads.get(op.key)
            if dl and not dl.finished:
                stat, scol = "Downloading\u2026", BLUE
            elif not op.lines:
                stat, scol = "Not downloaded yet", TEXT_MUTED
            else:
                stat = f"{mastered}/{len(op.lines)} mastered"
                scol = GREEN if mastered == len(op.lines) else TEXT_DIM
            sw = stat_font.size(stat)[0]
            ui.text(surf, stat, (right - ui.px(28), rect.centery - ui.px(2)), 14, scol, True, anchor="bottomright")
            ui.text(surf, f"Play as {'White' if op.color == chess.WHITE else 'Black'}",
                    (right - ui.px(28), rect.centery + ui.px(2)), 13, TEXT_MUTED, anchor="topright")

            tx = icon.right + ui.px(18)
            tw = right - ui.px(40) - sw - tx
            ui.text(surf, op.name, (tx, rect.y + ui.px(16)), 22, TEXT, True, max_width=tw)
            dfont = ui.font(14)
            for i, ln in enumerate(wrap(dfont, op.description, tw)[:2]):
                ui.text(surf, ln, (tx, rect.y + ui.px(50) + i * dfont.get_linesize()), 14, TEXT_DIM, max_width=tw)
        surf.set_clip(None)
        ui.text(surf, f"A line counts as mastered after {MASTERY_STREAK} perfect practice runs in a row.",
                (self.w // 2, self.h - ui.px(14)), 13, TEXT_MUTED, anchor="midbottom")


# ------------------------------------------------------------ opening page ---
class OpeningScene(Scene):
    def __init__(self, app, opening: Opening):
        super().__init__(app)
        self.opening = opening
        self.scroll = 0
        self.prefix = common_prefix(opening.lines)
        if not opening.lines and opening.database and opening.key not in app.downloads:
            app.start_download(opening)

    def refresh(self):
        fresh = self.app.find_opening(self.opening.key)
        if fresh:
            self.opening = fresh
            self.prefix = common_prefix(fresh.lines)

    def download(self) -> Download | None:
        return self.app.downloads.get(self.opening.key)

    def busy(self) -> bool:
        d = self.download()
        return bool(d and not d.finished)

    def start(self, mode: str, index: int = 0, all_mode: bool = False):
        if self.opening.lines:
            self.app.goto(TrainerScene(self.app, self.opening, mode, index, all_mode))

    def layout(self, w, h):
        ui = self.ui
        op = self.opening
        self.w, self.h = w, h
        cw = min(ui.px(900), w - ui.px(48))
        x = (w - cw) // 2
        self.x, self.cw = x, cw
        y = ui.px(22)
        self.buttons = [Button((x, y, ui.px(96), ui.px(38)), "\u2190 Back", lambda: self.app.goto(MenuScene(self.app)),
                               size=15)]
        if op.database:
            uw = ui.px(210)
            self.buttons.append(Button((x + cw - uw, y, uw, ui.px(38)), "Update from Lichess",
                                       lambda: self.app.start_download(self.opening), size=15,
                                       enabled=not self.busy()))
        y += ui.px(38) + ui.px(18)
        self.title_y = y
        y += ui.font(32, True).get_linesize() + ui.px(4)
        dfont = ui.font(16)
        self.desc_lines = wrap(dfont, op.description, cw)[:4]
        self.desc_y = y
        y += len(self.desc_lines) * dfont.get_linesize() + ui.px(8)
        self.info_y = y
        y += ui.font(14).get_linesize() + ui.px(18)
        bw, bh = ui.px(230), ui.px(50)
        ready = bool(op.lines) and not self.busy()
        self.buttons += [
            Button((x, y, bw, bh), "Practice all lines", lambda: self.start("practice", 0, True), "primary", 17,
                   enabled=ready),
            Button((x + bw + ui.px(12), y, bw, bh), "Learn line by line", lambda: self.start("learn", 0),
                   "secondary", 17, enabled=ready),
        ]
        y += bh + ui.px(24)
        self.list_rect = pygame.Rect(x, y, cw, max(ui.px(80), h - y - ui.px(16)))
        self.rows = []
        d = self.download()
        if not ready:   # the list area shows the download status instead
            if d and d.finished and d.error:
                self.buttons.append(Button((x + cw // 2 - ui.px(80), self.list_rect.y + ui.px(170), ui.px(160),
                                            ui.px(44)), "Try again", lambda: self.app.start_download(self.opening),
                                           "primary", 16))
            return
        rh, gap = ui.px(78), ui.px(10)
        total = len(op.lines) * (rh + gap) - gap
        self.scroll = max(0, min(self.scroll, total - self.list_rect.height))
        bw2, bh2 = ui.px(108), ui.px(40)
        for i, line in enumerate(op.lines):
            r = pygame.Rect(x, y + i * (rh + gap) - self.scroll, cw, rh)
            self.rows.append((r, i, line))
            if r.bottom < self.list_rect.top or r.top > self.list_rect.bottom:
                continue
            by = r.centery - bh2 // 2
            prac = Button((r.right - ui.px(16) - bw2, by, bw2, bh2), "Practice",
                          lambda i=i: self.start("practice", i), "primary", 15, clip=self.list_rect)
            learn = Button((prac.rect.x - ui.px(10) - bw2, by, bw2, bh2), "Learn",
                           lambda i=i: self.start("learn", i), "secondary", 15, clip=self.list_rect)
            self.buttons += [learn, prac]

    def handle(self, event):
        if super().handle(event):
            return True
        if event.type == pygame.MOUSEWHEEL:
            self.scroll -= event.y * self.ui.px(50)
        elif event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
            self.app.goto(MenuScene(self.app))
        return False

    def draw_status(self, surf):
        """Download progress, or the error, in place of the line list."""
        ui = self.ui
        box = pygame.Rect(self.list_rect.x, self.list_rect.y, self.list_rect.width,
                          min(self.list_rect.height, ui.px(240)))
        pygame.draw.rect(surf, PANEL, box, border_radius=ui.px(8))
        d = self.download()
        cx = box.centerx
        if d and d.finished and d.error:
            pygame.draw.circle(surf, RED, (cx, box.y + ui.px(44)), ui.px(20))
            draw_cross(surf, (cx, box.y + ui.px(44)), ui.px(22), TEXT, max(2, ui.px(3)))
            ui.text(surf, "Download failed", (cx, box.y + ui.px(76)), 19, TEXT, True, anchor="midtop")
            f = ui.font(15)
            for i, ln in enumerate(wrap(f, d.error, box.width - ui.px(80))[:3]):
                ui.text(surf, ln, (cx, box.y + ui.px(106) + i * f.get_linesize()), 15, TEXT_DIM, anchor="midtop")
            return
        if not self.busy() and not self.opening.database:
            ui.text(surf, "This opening has no lines.", box.center, 16, TEXT_DIM, anchor="center")
            return
        r = ui.px(22)
        c = (cx, box.y + ui.px(50))
        spin = now() * 5
        arc = pygame.Rect(c[0] - r, c[1] - r, 2 * r, 2 * r)
        pygame.draw.circle(surf, PANEL_HOVER, c, r, max(3, ui.px(4)))
        pygame.draw.arc(surf, GREEN, arc, spin, spin + 1.8, max(3, ui.px(4)))
        ui.text(surf, "Downloading lines from Lichess\u2026", (cx, box.y + ui.px(88)), 19, TEXT, True,
                anchor="midtop")
        looked = d.lookups if d else 0
        ui.text(surf, f"{looked} positions looked up", (cx, box.y + ui.px(120)), 15, TEXT_DIM, anchor="midtop")
        ui.text(surf, "The first download can take several minutes. Later updates are much faster.",
                (cx, box.y + ui.px(150)), 14, TEXT_MUTED, anchor="midtop", max_width=box.width - ui.px(40))

    def draw(self, surf):
        ui = self.ui
        op = self.opening
        surf.fill(BG)
        ui.text(surf, op.name, (self.x, self.title_y), 32, TEXT, True, max_width=self.cw)
        dfont = ui.font(16)
        for i, ln in enumerate(self.desc_lines):
            ui.text(surf, ln, (self.x, self.desc_y + i * dfont.get_linesize()), 16, TEXT_DIM)
        mastered = sum(self.app.progress.mastered(op, l) for l in op.lines)
        side = "White" if op.color == chess.WHITE else "Black"
        info = f"You play {side}  \u00b7  {len(op.lines)} lines  \u00b7  {mastered} mastered"
        if op.source_text():
            info += f"  \u00b7  {op.source_text()}"
        ui.text(surf, info, (self.x, self.info_y), 14, TEXT_MUTED, True, max_width=self.cw)

        if not self.rows:
            self.draw_status(surf)
            super().draw(surf)
            return

        surf.set_clip(self.list_rect)
        for r, i, line in self.rows:
            if r.bottom < self.list_rect.top or r.top > self.list_rect.bottom:
                continue
            pygame.draw.rect(surf, PANEL, r, border_radius=ui.px(8))
            stats = self.app.progress.stats(op, line)
            is_mastered = stats.get("streak", 0) >= MASTERY_STREAK
            cr = ui.px(17)
            c = (r.x + ui.px(16) + cr, r.centery)
            pygame.draw.circle(surf, GREEN if is_mastered else PANEL_HOVER, c, cr)
            if is_mastered:
                draw_check(surf, c, cr * 1.1, TEXT, max(2, ui.px(3)))
            else:
                ui.text(surf, str(i + 1), c, 15, TEXT_DIM, True, anchor="center")

            tx = c[0] + cr + ui.px(14)
            tw = r.right - ui.px(16) - 2 * ui.px(108) - ui.px(24) - tx
            if stats["completed"] == 0:
                status, scol = "New", TEXT_MUTED
            elif is_mastered:
                status, scol = "Mastered", GREEN
            else:
                status, scol = f"Streak {stats.get('streak', 0)}/{MASTERY_STREAK}", TEXT_DIM
            sw = ui.font(13, True).size(status)[0]
            name_rect = ui.text(surf, line.name, (tx, r.y + ui.px(14)), 17, TEXT, True,
                                max_width=tw - sw - ui.px(12))
            ui.text(surf, status, (name_rect.right + ui.px(12), name_rect.centery), 13, scol, True, anchor="midleft")
            start = self.prefix if self.prefix < len(line.sans) else 0
            preview = format_moves(line.sans, start)
            if line.games:
                preview = f"{line.games:,} games  \u00b7  {preview}"
            ui.text(surf, preview, (tx, r.y + ui.px(44)), 14, TEXT_DIM, max_width=tw)
        surf.set_clip(None)
        super().draw(surf)


# ---------------------------------------------------------------- trainer ---
class TrainerScene(Scene):
    def __init__(self, app, opening: Opening, mode: str, index: int = 0, all_mode: bool = False):
        super().__init__(app)
        self.opening = opening
        self.lines = opening.lines
        self.mode = mode                # "learn" or "practice"
        self.index = index
        self.all_mode = all_mode and mode == "practice"
        self.player = opening.color
        self.flipped = self.player == chess.BLACK
        self.sq = 80
        self.start_line()

    # ---- state ------------------------------------------------------------
    def start_line(self, retry_path: list[str] | None = None):
        pool = self.lines if self.all_mode else [self.lines[self.index]]
        self.tree = build_tree(pool)
        self.node = self.tree
        self.board = chess.Board()
        self.history: list[str] = []      # SAN of moves played in the line
        self.played: list[str] = []       # UCI of the same moves
        self.retry_path = retry_path
        self.selected: int | None = None
        self.dragging = False
        self.reselect = False
        self.drag_pos = (0, 0)
        self.last_move: chess.Move | None = None
        self.prev_last_move: chess.Move | None = None
        self.wrong_move: chess.Move | None = None
        self.feedback: tuple[int, bool] | None = None
        self.revert_at = 0.0
        self.opp_at = 0.0
        self.anim: dict | None = None
        self.mistakes = 0
        self.pos_mistakes = 0
        self.hint = False
        self.used_hint = False
        self.done = False
        self.result_lines: list[Line] = []
        self.summary = ""
        self.note = ""
        self.note_label = ""
        self.marks: set[int] = set()
        self.arrows: set[tuple[int, int]] = set()
        self.rc_from: int | None = None
        if self.board.turn != self.player:
            self.say("Watch the opponent's move…", "info")
            self.opp_at = now() + OPPONENT_DELAY * 1.5
        else:
            self.prompt()

    def say(self, message: str, kind: str = "info"):
        self.message, self.kind = message, kind

    def prompt(self):
        if self.mode == "learn":
            self.say("Your turn: play the move shown by the arrow.", "info")
        else:
            self.say("Your turn: what's the next move?", "info")

    def can_move(self) -> bool:
        return (not self.done and self.board.turn == self.player and not self.anim
                and not self.revert_at and not self.opp_at)

    def expected_moves(self) -> list[chess.Move]:
        return [chess.Move.from_uci(k) for k in self.node.children]

    def show_arrows(self) -> bool:
        return self.can_move() and (self.mode == "learn" or self.hint)

    def targets(self, square: int) -> set[int]:
        return {m.to_square for m in self.board.legal_moves if m.from_square == square}

    def line_total(self) -> int:
        return len(self.lines[self.index].sans)

    def streak(self, line: Line) -> int:
        return self.app.progress.stats(self.opening, line).get("streak", 0)

    # ---- moves ------------------------------------------------------------
    def push(self, move: chess.Move, animate: bool, duration: float = 0.18):
        piece = self.board.piece_at(move.from_square)
        capture = self.board.is_capture(move)
        self.board.push(move)
        self.last_move = move
        self.selected = None
        self.marks.clear()
        self.arrows.clear()
        if animate and piece:
            self.anim = {"piece": piece, "from": move.from_square, "to": move.to_square,
                         "t0": now(), "dur": duration}
        self.app.sounds.play("capture" if capture else "move")

    def attempt(self, move: chess.Move, animate: bool):
        piece = self.board.piece_at(move.from_square)
        if piece and piece.piece_type == chess.PAWN and chess.square_rank(move.to_square) in (0, 7):
            wanted = [k for k in self.node.children if k.startswith(move.uci())]
            move = chess.Move.from_uci(wanted[0]) if wanted else chess.Move(move.from_square, move.to_square,
                                                                             chess.QUEEN)
        if move not in self.board.legal_moves:
            self.selected = None
            return
        san = self.board.san(move)
        key = move.uci()
        self.feedback = None
        if key in self.node.children:
            ply = len(self.history)
            self.push(move, animate, 0.12)
            self.history.append(san)
            self.played.append(key)
            self.node = self.node.children[key]
            self.feedback = (move.to_square, True)
            self.pos_mistakes = 0
            self.hint = False
            if self.node.comment:
                self.note, self.note_label = self.node.comment, move_label(ply, san)
            if not self.node.children:
                self.complete()
            else:
                self.say("Correct!", "good")
                self.opp_at = now() + OPPONENT_DELAY
        else:
            self.prev_last_move = self.last_move
            self.push(move, animate, 0.12)
            self.app.sounds.play("wrong")
            self.wrong_move = move
            self.feedback = (move.to_square, False)
            self.revert_at = now() + WRONG_MOVE_TIME
            self.mistakes += 1
            self.pos_mistakes += 1
            self.say(f"{san} isn't the move in this line.", "bad")

    def revert_wrong(self):
        self.revert_at = 0.0
        self.anim = None
        self.board.pop()
        self.last_move = self.prev_last_move
        self.wrong_move = None
        self.feedback = None
        if self.mode == "practice" and self.pos_mistakes >= AUTO_HINT_AFTER:
            self.hint = True
            self.say("Try again. The arrow shows the right move.", "hint")
        else:
            self.say("Try again.", "info")

    def opponent_move(self):
        keys = list(self.node.children)
        if not keys:
            return
        ply = len(self.played)
        if self.retry_path and ply < len(self.retry_path) and self.retry_path[ply] in self.node.children:
            key = self.retry_path[ply]
        else:  # prefer branches whose lines are not yet mastered
            weights = [sum(1.0 / (1 + self.streak(l)) for l in self.node.children[k].lines) for k in keys]
            key = random.choices(keys, weights)[0]
        move = chess.Move.from_uci(key)
        san = self.board.san(move)
        self.feedback = None
        self.push(move, animate=True)
        self.history.append(san)
        self.played.append(key)
        self.node = self.node.children[key]
        if self.node.comment:
            self.note, self.note_label = self.node.comment, move_label(ply, san)
        if not self.node.children:
            self.complete()
        else:
            self.prompt()

    def complete(self):
        self.done = True
        self.selected = None
        self.opp_at = 0.0
        ended = [l for l in self.node.lines if len(l.sans) == len(self.history)]
        self.result_lines = ended or list(self.node.lines)
        perfect = self.mistakes == 0 and not self.used_hint
        if self.mode == "practice":
            for line in self.result_lines:
                self.app.progress.record(self.opening, line, perfect)
            if perfect:
                text = "Perfect: no mistakes!"
            else:
                text = f"{self.mistakes} mistake{'s' if self.mistakes != 1 else ''}"
                if self.used_hint:
                    text += ", hint used"
                text += "."
            s = self.streak(self.result_lines[0])
            if s >= MASTERY_STREAK:
                text += f" Line mastered ({s} perfect runs in a row)."
            else:
                text += f" Mastery streak: {s}/{MASTERY_STREAK}."
            self.summary = text
            self.say("Line complete!", "done")
        else:
            self.summary = "You've played through the whole line. Now try it from memory with Practice."
            self.say("End of the line!", "done")
        self.app.sounds.play("done")

    # ---- actions ------------------------------------------------------------
    def back(self):
        self.app.goto(OpeningScene(self.app, self.opening))

    def restart(self):
        self.start_line(self.retry_path)

    def retry(self):
        self.start_line(list(self.played))

    def flip(self):
        self.flipped = not self.flipped

    def give_hint(self):
        if self.can_move() and self.mode == "practice" and not self.hint:
            self.hint = True
            self.used_hint = True
            self.say("Hint: follow the arrow.", "hint")

    def next_line(self):
        if not self.all_mode:
            self.index = (self.index + 1) % len(self.lines)
        self.start_line()

    def practice_this(self):
        self.mode = "practice"
        self.all_mode = False
        self.start_line()

    def button_specs(self):
        if self.done:
            if self.mode == "learn":
                specs = [("Practice it", self.practice_this, "primary", True)]
                if self.index < len(self.lines) - 1:
                    specs.append(("Next line", self.next_line, "secondary", True))
                specs += [("Again", self.retry, "secondary", True), ("Back", self.back, "secondary", True)]
                return specs
            nxt = "New line" if self.all_mode else ("Next line" if len(self.lines) > 1 else "Again")
            return [(nxt, self.next_line, "primary", True), ("Retry", self.retry, "secondary", True),
                    ("Back", self.back, "secondary", True)]
        return [("Hint", self.give_hint, "secondary", self.mode == "practice" and self.can_move() and not self.hint),
                ("Restart", self.restart, "secondary", True), ("Flip", self.flip, "secondary", True),
                ("Back", self.back, "secondary", True)]

    # ---- geometry -----------------------------------------------------------
    def layout(self, w, h):
        ui = self.ui
        m = ui.px(24)
        self.bar_h = ui.px(38)       # material strips above and below the board
        size = min(h - 2 * m - 2 * self.bar_h, w - 3 * m - ui.px(330))
        self.sq = max(24, size // 8)
        size = self.sq * 8
        self.board_rect = pygame.Rect(m, max(m + self.bar_h, (h - size) // 2), size, size)
        px0 = self.board_rect.right + m
        self.panel = pygame.Rect(px0, self.board_rect.y, max(ui.px(220), w - px0 - m), size)
        specs = self.button_specs()
        pad, gap, bh = ui.px(16), ui.px(8), ui.px(46)
        inner_w = self.panel.width - 2 * pad
        bw = (inner_w - gap * (len(specs) - 1)) // len(specs)
        y = self.panel.bottom - pad - bh
        self.buttons_top = y
        self.buttons = [Button((self.panel.x + pad + i * (bw + gap), y, bw, bh), label, action, kind, 15, enabled)
                        for i, (label, action, kind, enabled) in enumerate(specs)]

    def sq_rect(self, square: int) -> pygame.Rect:
        f, r = chess.square_file(square), chess.square_rank(square)
        col, row = (7 - f, r) if self.flipped else (f, 7 - r)
        return pygame.Rect(self.board_rect.x + col * self.sq, self.board_rect.y + row * self.sq, self.sq, self.sq)

    def square_at(self, pos) -> int | None:
        if not self.board_rect.collidepoint(pos):
            return None
        col = (pos[0] - self.board_rect.x) // self.sq
        row = (pos[1] - self.board_rect.y) // self.sq
        f, r = (7 - col, row) if self.flipped else (col, 7 - row)
        return chess.square(f, r)

    # ---- input --------------------------------------------------------------
    def handle(self, event):
        if super().handle(event):
            return True
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                self.back()
            elif event.key == pygame.K_h:
                self.give_hint()
            elif event.key == pygame.K_r:
                self.restart()
            elif event.key == pygame.K_f:
                self.flip()
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_RIGHT) and self.done:
                self.button_specs()[0][1]()
        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                self.left_down(event.pos)
            elif event.button == 3:
                self.rc_from = self.square_at(event.pos)
                self.selected, self.dragging = None, False
        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1:
                self.left_up(event.pos)
            elif event.button == 3:
                s = self.square_at(event.pos)
                if self.rc_from is not None and s is not None:
                    if s == self.rc_from:
                        self.marks ^= {s}
                    else:
                        self.arrows ^= {(self.rc_from, s)}
                self.rc_from = None
        elif event.type == pygame.MOUSEMOTION and self.dragging:
            self.drag_pos = event.pos
        return False

    def left_down(self, pos):
        s = self.square_at(pos)
        if s is None:
            return
        self.marks.clear()
        self.arrows.clear()
        if not self.can_move():
            return
        if self.selected is not None and s != self.selected and s in self.targets(self.selected):
            self.attempt(chess.Move(self.selected, s), animate=True)
            return
        piece = self.board.piece_at(s)
        if piece and piece.color == self.player:
            self.reselect = s == self.selected
            self.selected = s
            self.dragging = True
            self.drag_pos = pos
        else:
            self.selected = None

    def left_up(self, pos):
        if not self.dragging:
            return
        self.dragging = False
        if self.selected is None or not self.can_move():
            return
        s = self.square_at(pos)
        if s == self.selected:
            if self.reselect:
                self.selected = None
        elif s is not None and s in self.targets(self.selected):
            self.attempt(chess.Move(self.selected, s), animate=False)
        else:
            self.selected = None

    def update(self):
        t = now()
        if self.anim and t - self.anim["t0"] >= self.anim["dur"]:
            self.anim = None
        if self.revert_at and t >= self.revert_at:
            self.revert_wrong()
        if self.opp_at and t >= self.opp_at:
            self.opp_at = 0.0
            self.opponent_move()

    # ---- drawing: board -----------------------------------------------------
    def draw(self, surf):
        surf.fill(BG)
        self.draw_board(surf)
        self.draw_material(surf)
        self.draw_panel(surf)
        super().draw(surf)

    def draw_material(self, surf):
        """chess.com-style strips: each side's name, the pieces it has
        captured, and its material lead."""
        ui, br, board = self.ui, self.board_rect, self.board
        top_color = chess.WHITE if self.flipped else chess.BLACK
        for color, y in ((top_color, br.y - self.bar_h), (not top_color, br.bottom)):
            rect = pygame.Rect(br.x, y, br.width, self.bar_h)
            name = ("You" if color == self.player else "Opponent") + (" (White)" if color else " (Black)")
            x = rect.x + ui.px(2)
            label = ui.font(15, True).render(name, True, TEXT if color == self.player else TEXT_DIM)
            surf.blit(label, label.get_rect(midleft=(x, rect.centery)))
            x += label.get_width() + ui.px(14)
            icon = int(self.bar_h * 0.78)
            step, prev = int(icon * 0.5), None
            for t in captured_by(board, color):
                if prev is not None:
                    x += step if t == prev else int(icon * 0.95)
                img = self.app.pieces.get(chess.Piece(t, not color), icon)
                surf.blit(img, img.get_rect(midleft=(x, rect.centery)))
                prev = t
            if prev is not None:
                x += int(icon * 0.95) + ui.px(4)
            lead = material(board, color) - material(board, not color)
            if lead > 0:
                txt = ui.font(14, True).render(f"+{lead}", True, TEXT_DIM)
                surf.blit(txt, txt.get_rect(midleft=(x, rect.centery)))

    def draw_board(self, surf):
        ui, sq, br = self.ui, self.sq, self.board_rect
        for s in chess.SQUARES:
            light = (chess.square_file(s) + chess.square_rank(s)) % 2 == 1
            pygame.draw.rect(surf, LIGHT_SQ if light else DARK_SQ, self.sq_rect(s))

        overlay = pygame.Surface(br.size, pygame.SRCALPHA)

        def shade(square, color):
            overlay.fill(color, self.sq_rect(square).move(-br.x, -br.y))

        if self.last_move:
            color = HL_RED if self.wrong_move else HL_YELLOW
            shade(self.last_move.from_square, color)
            shade(self.last_move.to_square, color)
        if self.selected is not None:
            shade(self.selected, HL_YELLOW)
        for s in self.marks:
            shade(s, MARK_RED)
        surf.blit(overlay, br)

        # coordinates, chess.com style: ranks on the left edge, files along the bottom
        font = ui.font(max(9, int(sq * 0.19 / ui.scale)), True)
        for i in range(8):
            rank_sq = chess.square(7 if self.flipped else 0, i)
            rr = self.sq_rect(rank_sq)
            light = (chess.square_file(rank_sq) + i) % 2 == 1
            img = font.render(str(i + 1), True, DARK_SQ if light else LIGHT_SQ)
            surf.blit(img, (rr.x + max(2, sq // 22), rr.y + max(1, sq // 40)))
            file_sq = chess.square(i, 7 if self.flipped else 0)
            fr = self.sq_rect(file_sq)
            light = (i + chess.square_rank(file_sq)) % 2 == 1
            img = font.render("abcdefgh"[i], True, DARK_SQ if light else LIGHT_SQ)
            surf.blit(img, img.get_rect(bottomright=(fr.right - max(2, sq // 22), fr.bottom)))

        # hover outline while dragging
        if self.dragging and self.selected is not None:
            hs = self.square_at(self.drag_pos)
            if hs is not None:
                hov = pygame.Surface((sq, sq), pygame.SRCALPHA)
                pygame.draw.rect(hov, (255, 255, 255, 170), hov.get_rect(), max(2, sq // 20))
                surf.blit(hov, self.sq_rect(hs))

        # pieces
        anim_t = None
        if self.anim:
            p = min(1.0, (now() - self.anim["t0"]) / self.anim["dur"])
            anim_t = 1 - (1 - p) ** 3
        for s, piece in self.board.piece_map().items():
            if self.dragging and s == self.selected:
                continue
            if self.anim and s == self.anim["to"]:
                continue
            img = self.app.pieces.get(piece, sq)
            surf.blit(img, img.get_rect(center=self.sq_rect(s).center))
        if self.anim:
            a, b = self.sq_rect(self.anim["from"]).center, self.sq_rect(self.anim["to"]).center
            pos = (a[0] + (b[0] - a[0]) * anim_t, a[1] + (b[1] - a[1]) * anim_t)
            img = self.app.pieces.get(self.anim["piece"], sq)
            surf.blit(img, img.get_rect(center=(int(pos[0]), int(pos[1]))))

        # legal-move dots for the selected piece
        if self.selected is not None and self.can_move():
            dots = pygame.Surface(br.size, pygame.SRCALPHA)
            for t in self.targets(self.selected):
                c = self.sq_rect(t).move(-br.x, -br.y).center
                if self.board.piece_at(t) or self.board.is_en_passant(chess.Move(self.selected, t)):
                    pygame.draw.circle(dots, (0, 0, 0, 36), c, int(sq * 0.47), max(3, int(sq * 0.09)))
                else:
                    pygame.draw.circle(dots, (0, 0, 0, 36), c, int(sq * 0.16))
            surf.blit(dots, br)

        # arrows: hints and right-click annotations
        arrows = pygame.Surface(br.size, pygame.SRCALPHA)
        drew = False
        if self.show_arrows():
            for m in self.expected_moves():
                self.draw_arrow(arrows, m.from_square, m.to_square, ARROW_HINT)
                drew = True
        for a, b in self.arrows:
            self.draw_arrow(arrows, a, b, ARROW_USER)
            drew = True
        if drew:
            surf.blit(arrows, br)

        # correct / incorrect badge on the destination square
        if self.feedback:
            s, good = self.feedback
            rr = self.sq_rect(s)
            r = max(8, int(sq * 0.17))
            c = (min(rr.right - r // 3, br.right - r - 1), max(rr.top + r // 3, br.top + r + 1))
            pygame.draw.circle(surf, (255, 255, 255), c, r + max(1, sq // 50))
            pygame.draw.circle(surf, GREEN if good else RED, c, r)
            if good:
                draw_check(surf, c, r * 1.2, TEXT, max(2, r // 4))
            else:
                draw_cross(surf, c, r * 1.2, TEXT, max(2, r // 4))

        # dragged piece follows the mouse
        if self.dragging and self.selected is not None:
            piece = self.board.piece_at(self.selected)
            if piece:
                img = self.app.pieces.get(piece, sq)
                surf.blit(img, img.get_rect(center=self.drag_pos))

    def draw_arrow(self, overlay, a: int, b: int, color):
        sq = self.sq
        off = (-self.board_rect.x, -self.board_rect.y)
        start = pygame.Vector2(self.sq_rect(a).move(off).center)
        end = pygame.Vector2(self.sq_rect(b).move(off).center)
        half = sq * 0.11
        df = abs(chess.square_file(a) - chess.square_file(b))
        dr = abs(chess.square_rank(a) - chess.square_rank(b))
        if {df, dr} == {1, 2}:  # knight moves get an L-shaped arrow
            corner = pygame.Vector2(end.x, start.y) if abs(end.x - start.x) > abs(end.y - start.y) \
                else pygame.Vector2(start.x, end.y)
            d = (corner - start).normalize()
            n = pygame.Vector2(-d.y, d.x)
            leg_end = corner + d * half
            pygame.draw.polygon(overlay, color, [start + n * half, leg_end + n * half,
                                                 leg_end - n * half, start - n * half])
            start = corner
        v = end - start
        if v.length() < 1:
            return
        d = v.normalize()
        n = pygame.Vector2(-d.y, d.x)
        head_len, head_half = sq * 0.42, sq * 0.25
        base = end - d * head_len
        pts = [start + n * half, base + n * half, base + n * head_half, end,
               base - n * head_half, base - n * half, start - n * half]
        pygame.draw.polygon(overlay, color, pts)

    # ---- drawing: side panel ------------------------------------------------
    def line_title(self) -> str:
        if self.all_mode:
            if self.done:
                return " / ".join(l.name for l in self.result_lines)
            return f"Random line ({len(self.lines)} in rotation)"
        return f"Line {self.index + 1}/{len(self.lines)}: {self.lines[self.index].name}"

    def draw_panel(self, surf):
        ui, p = self.ui, self.panel
        pygame.draw.rect(surf, PANEL, p, border_radius=ui.px(8))
        pad = ui.px(16)
        x, w = p.x + pad, p.width - 2 * pad
        y = p.y + pad

        label = "LEARN" if self.mode == "learn" else "PRACTICE"
        f = ui.font(12, True)
        tw, th = f.size(label)
        pill = pygame.Rect(x, y, tw + ui.px(18), th + ui.px(6))
        pygame.draw.rect(surf, BLUE if self.mode == "learn" else GREEN, pill, border_radius=pill.height // 2)
        ui.text(surf, label, pill.center, 12, TEXT, True, anchor="center")
        side = "White" if self.player == chess.WHITE else "Black"
        ui.text(surf, f"You play {side}", (pill.right + ui.px(10), pill.centery), 13, TEXT_MUTED, True,
                anchor="midleft")
        y = pill.bottom + ui.px(10)
        ui.text(surf, self.opening.name, (x, y), 24, TEXT, True, max_width=w)
        y += ui.font(24, True).get_linesize()
        ui.text(surf, self.line_title(), (x, y), 15, TEXT_DIM, max_width=w)
        y += ui.font(15).get_linesize() + ui.px(12)

        y = self.draw_coach(surf, x, y, w) + ui.px(12)
        moves = pygame.Rect(x, y, w, self.buttons_top - ui.px(14) - y)
        if moves.height > ui.px(40):
            self.draw_moves(surf, moves)

    def coach_body(self) -> str:
        if self.done:
            if self.mode == "learn" and self.note:
                return f"{self.summary}\n{self.note_label}: {self.note}"
            return self.summary
        if self.mode == "learn" and self.note:
            return f"{self.note_label}: {self.note}"
        return ""

    def draw_coach(self, surf, x, y, w) -> int:
        ui = self.ui
        pad = ui.px(14)
        r = ui.px(18)
        tfont, bfont = ui.font(17, True), ui.font(15)
        text_x = x + pad + 2 * r + ui.px(12)
        title_lines = wrap(tfont, self.message, x + w - pad - text_x)[:2]
        body = self.coach_body()
        body_lines = wrap(bfont, body, w - 2 * pad)[:9] if body else []
        show_bar = not self.all_mode
        title_h = max(2 * r, len(title_lines) * tfont.get_linesize())
        h = pad + title_h + pad
        if body_lines:
            h += len(body_lines) * bfont.get_linesize() + ui.px(4)
        if show_bar:
            h += ui.px(22)
        box = pygame.Rect(x, y, w, h)
        pygame.draw.rect(surf, PANEL_DARK, box, border_radius=ui.px(8))

        c = (x + pad + r, y + pad + r)
        color = {"good": GREEN, "done": GREEN, "bad": RED, "hint": BLUE}.get(self.kind, PANEL_HOVER)
        pygame.draw.circle(surf, color, c, r)
        if self.kind in ("good", "done"):
            draw_check(surf, c, r * 1.1, TEXT, max(2, ui.px(3)))
        elif self.kind == "bad":
            draw_cross(surf, c, r * 1.1, TEXT, max(2, ui.px(3)))
        elif self.kind == "hint":
            ui.text(surf, "!", c, 20, TEXT, True, anchor="center")
        else:
            knight = self.app.pieces.get(chess.Piece(chess.KNIGHT, chess.WHITE), int(r * 1.7))
            surf.blit(knight, knight.get_rect(center=c))

        ty = y + pad + (title_h - len(title_lines) * tfont.get_linesize()) // 2
        for ln in title_lines:
            ui.text(surf, ln, (text_x, ty), 17, TEXT, True)
            ty += tfont.get_linesize()
        by = y + pad + title_h + ui.px(8)
        for ln in body_lines:
            ui.text(surf, ln, (x + pad, by), 15, TEXT_DIM)
            by += bfont.get_linesize()

        if show_bar:
            total = self.line_total()
            done = min(len(self.history), total)
            label = f"{done}/{total}"
            lw = ui.font(13, True).size(label)[0]
            bar = pygame.Rect(x + pad, box.bottom - pad - ui.px(6), w - 2 * pad - lw - ui.px(10), ui.px(6))
            pygame.draw.rect(surf, PANEL_HOVER, bar, border_radius=bar.height // 2)
            if done:
                fill = bar.copy()
                fill.width = max(bar.height, int(bar.width * done / total))
                pygame.draw.rect(surf, GREEN, fill, border_radius=bar.height // 2)
            ui.text(surf, label, (box.right - pad, bar.centery), 13, TEXT_MUTED, True, anchor="midright")
        return box.bottom

    def draw_moves(self, surf, rect):
        ui = self.ui
        pygame.draw.rect(surf, PANEL_DARK, rect, border_radius=ui.px(8))
        if not self.history:
            ui.text(surf, "Moves will appear here", rect.center, 14, TEXT_MUTED, anchor="center")
            return
        surf.set_clip(rect)
        rh = ui.px(30)
        rows = (len(self.history) + 1) // 2
        visible = max(1, (rect.height - ui.px(8)) // rh)
        first = max(0, rows - visible)
        num_w = ui.px(52)
        col_w = (rect.width - num_w) // 2
        for i in range(first, rows):
            ry = rect.y + ui.px(4) + (i - first) * rh
            if i % 2 == 1:
                pygame.draw.rect(surf, PANEL_ROW, (rect.x, ry, rect.width, rh))
            ui.text(surf, f"{i + 1}.", (rect.x + ui.px(14), ry + rh // 2), 14, TEXT_MUTED, True, anchor="midleft")
            for j in (0, 1):
                idx = 2 * i + j
                if idx >= len(self.history):
                    break
                cx = rect.x + num_w + j * col_w
                last = idx == len(self.history) - 1
                font = ui.font(15, True)
                if last:
                    tw = font.size(self.history[idx])[0]
                    pygame.draw.rect(surf, PANEL_HOVER, (cx - ui.px(6), ry + ui.px(3), tw + ui.px(12), rh - ui.px(6)),
                                     border_radius=ui.px(4))
                ui.text(surf, self.history[idx], (cx, ry + rh // 2), 15, TEXT if last else TEXT_DIM, True,
                        anchor="midleft")
        surf.set_clip(None)


# -------------------------------------------------------------------- app ---
def enable_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError, ImportError):
        pass


class App:
    def __init__(self):
        enable_dpi_awareness()
        pygame.mixer.pre_init(44100, -16, 1, 512)
        pygame.init()
        info = pygame.display.Info()
        h = 820
        if info.current_h and info.current_h > 0:
            h = max(560, min(1100, int(info.current_h * 0.82)))
        w = int(h * 1.5)
        if info.current_w and info.current_w > 0:
            w = min(w, int(info.current_w * 0.94))
        self.screen = pygame.display.set_mode((w, h), pygame.RESIZABLE)
        pygame.display.set_caption("Opening Trainer")
        self.clock = pygame.time.Clock()
        self.ui = UI()
        self.pieces = PieceSet()
        self.sounds = Sounds()
        self.progress = Progress(PROGRESS_FILE)
        self.openings = load_openings()
        self.downloads: dict[str, Download] = {}
        self.running = True
        self.scene: Scene = MenuScene(self)
        self._layout()

    def _layout(self):
        self.screen = pygame.display.get_surface()
        w, h = self.screen.get_size()
        self.ui.scale = max(0.7, min(2.4, min(h / 820, w / 1150)))
        self.scene.layout(w, h)

    def goto(self, scene: Scene):
        self.scene = scene
        self._layout()

    def find_opening(self, key: str) -> Opening | None:
        return next((o for o in self.openings if o.key == key), None)

    def start_download(self, opening: Opening) -> None:
        current = self.downloads.get(opening.key)
        if opening.path and opening.database and not (current and not current.finished):
            self.downloads[opening.key] = Download(opening)

    def poll_downloads(self) -> None:
        done = [d for d in self.downloads.values() if d.finished and not d.handled]
        for d in done:
            d.handled = True
        if any(not d.error for d in done):
            self.openings = load_openings()
            self.scene.refresh()
        if done:
            self.sounds.play("wrong" if any(d.error for d in done) else "done")

    def frame(self):
        self._layout()
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False
            else:
                self.scene.handle(event)
        self.scene.update()
        self.poll_downloads()
        self._layout()
        self.scene.draw(self.screen)
        pygame.display.flip()

    def run(self):
        while self.running:
            self.frame()
            self.clock.tick(60)
        pygame.quit()


if __name__ == "__main__":
    App().run()
