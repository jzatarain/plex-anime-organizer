# Plex Anime Organizer

A Python tool that sorts anime files and folders into Plex TV naming.

It renames files to `Show - S01E01 - Title.mkv`, puts seasons in `Season 01`, `Season 02`, ... folders, and sends movies, OVAs, openings and endings to `Season 00` as specials. It gets show titles and season data from AniList.

## Requirements

- Python 3.8 or newer
- The `requests` library (`pip install requests`)
- Internet access on the first run (AniList lookups are cached after that)

## Setup

1. Put the `_plex_organizer` folder inside your anime library folder. Example:
   ```
   Anime\
     _plex_organizer\
     Bungo Stray Dogs\
     Gintama\
     ...
   ```
   The scripts find your library as the parent folder of `_plex_organizer`.
2. Open a terminal in the `_plex_organizer` folder.
3. Install the one dependency:
   ```
   pip install requests
   ```

The script skips folders that start with `_` or `.`, so it does not treat `_plex_organizer` as an anime show.

## Run the organizer (console)

```
python plex_organizer.py
```

The script scans your library and writes a preview to `plex_preview.txt` in the same folder. It then asks:
`Are you satisfied with this layout? Type 'yes' to apply changes:`

- Type `yes` to move the files.
- Type anything else to stop. No files move.

When it applies changes, it saves an undo record to `undo_log.json`. To undo the last run, run:
```
python undo_plex.py
```

## Run the web panel

```
python plex_web.py
```

The panel starts on `http://127.0.0.1:8765/` and opens in your browser. It uses only the Python standard library.

- **Run preview** makes the same plan as the console version and shows every move as FROM -> TO. It moves nothing.
- **Apply changes** asks you to confirm, then moves the files and writes `undo_log.json`.

Use `python plex_web.py --no-browser` if you do not want the browser to open. Press Ctrl+C in the terminal to stop the panel.

## Local files

These files are created on your computer and are ignored by git:

- `anilist_cache.json` - cached AniList data
- `plex_preview.txt` - the last preview
- `undo_log.json` - the last run's undo record
