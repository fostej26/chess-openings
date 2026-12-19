# Opening Trainer

Learn and drill chess opening lines on a chess.com-style board. The lines come from the Lichess openings database.

```
pip install -r requirements.txt
python opening_trainer.py
```

The app opens to a menu of openings. Pick one to see its lines, then **Learn** or **Practice** a line, or **Practice all lines**. An opening that hasn't been downloaded yet downloads its lines from Lichess when you open it. **Update from Lichess** refreshes them.

Included: Scotch Gambit, Italian Game, Ruy Lopez, Queen's Gambit and London System (as White), and Sicilian Najdorf, Caro-Kann, French and King's Indian (as Black).

## Modes

- **Learn**: an arrow shows each move of the line. Some moves have notes explaining the idea.
- **Practice**: play the line from memory. A wrong move is shown in red and taken back. After two wrong tries the arrow appears (or press **Hint**).
- **Practice all lines**: the opponent picks a random line each time and favours lines you haven't mastered yet. A line counts as mastered after 3 perfect runs in a row. Progress is saved to `progress.json`.

Board controls: drag or click to move, right-click to mark squares, right-drag to draw arrows.
Keys: `H` hint, `R` restart, `F` flip board, `Esc` back, `Enter` next line once a line is finished.

## Lichess token

The Lichess rated-games database needs a free API token. Create one at <https://lichess.org/account/oauth/token> with **no scopes ticked**, and store it in the `LICHESS_KEY` environment variable (`LICHESS_TOKEN` also works). On Windows, a variable set after your terminal was opened is still found. Without a token, openings fall back to the Lichess masters database (over-the-board master games). That database has far fewer games, so it gives fewer and shorter lines.

## How lines are chosen

Starting from the opening's moves, your side always plays the move played most often in the database. On the opponent's side, each common reply becomes its own line, most popular first, until the line limit is reached. If a reply transposes into a position another line already covers, it isn't repeated. The line that reached it by a different move order is marked "(transposes)".

The settings are the `"database"` block of each opening file in `openings/`:

```json
"database": {
  "moves": "1. e4 e5 2. Nf3 Nc6 3. d4 exd4 4. Bc4",
  "source": "auto",
  "depth": 20,
  "max_lines": 16,
  "min_games": 15,
  "min_share": 0.15,
  "max_replies": 3
}
```

| setting | meaning |
|---|---|
| `moves` | where the opening starts |
| `source` | `auto` (rated games if you have a token, else masters), `lichess`, or `masters` |
| `depth` | stop after this many plies (20 = move 10) |
| `max_lines` | the most lines to produce |
| `min_games` | stop where fewer games reach the position |
| `min_share` / `max_replies` | an opponent reply must be played at least this often; keep at most this many per position |
| `speeds` / `ratings` | rated-games filter, default `"blitz,rapid,classical"` and `"2000,2200,2500"` |
| `extra` | more starting points, each `{"label", "moves"}` plus any setting above (`max_lines` defaults to 2). Use it for side lines too rare for the main search, like a gambit declined. Their lines are listed after the main ones. |

The first download of an opening takes a few minutes, because Lichess asks for one request at a time. Answers are cached in `.explorer_cache.json`, so later updates and setting changes are quick. You can also update from the command line:

```
python fetch_lines.py openings/caro_kann.json
python fetch_lines.py --all
```

Updating replaces the downloaded lines. `{comments}` carry over to any new line that passes through the same moves. Lines you wrote yourself are kept if they have `"custom": true`. Progress is tracked by line name, so a line whose name changes starts fresh.

## Adding an opening

Put a JSON file in `openings/`. It shows up in the menu, and downloads the first time you open it:

```json
{
  "name": "Vienna Game",
  "color": "white",
  "description": "1.e4 e5 2.Nc3: White prepares f4 while keeping d4 options.",
  "database": { "moves": "1. e4 e5 2. Nc3" },
  "lines": []
}
```

- `color` is the side you play (`white` or `black`).
- Any `database` setting left out uses the defaults above.
- You can also write lines by hand, with or without a `database` block. `moves` is standard PGN move text from the starting position, and comments in `{braces}` attach to the move before them: `{ "name": "Giuoco Pianissimo", "moves": "1. e4 e5 2. Nf3 Nc6 3. Bc4 {Shown in Learn mode.} Bc5 4. d3", "custom": true }`
