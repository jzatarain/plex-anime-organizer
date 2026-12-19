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

## Check library health

```
python library_health.py
```

This reads your library and looks for problems. It does not move or change any file. It checks for:

- Video files that do not follow the Plex naming pattern.
- Files outside a `Season NN` folder, and folders with another name.
- Duplicate episodes and gaps in episode numbers.
- Subtitle files with no matching video file.
- Shows with no AniList match in the cache.
- A Season 01 episode count that differs from the AniList count.

It prints the result and saves it to `health_report.txt`. Each line has a level: `ERROR`, `WARNING` or `INFO`.

## Match subtitles

```
python subtitle_matcher.py
```

This renames subtitle files (`.srt`, `.ass`, `.ssa`) so they have the same name as their video file. Plex then loads them automatically. A language tag like `.en` stays in the name. Files are matched by episode number, so `Show - 03.srt` becomes `Show - S01E03 - Title.srt`.

It shows a preview first and asks before it changes any file. To also move subtitle timing by a number of seconds (positive or negative), run:

```
python subtitle_matcher.py --shift 1.5
```

To undo the last subtitle run:

```
python subtitle_matcher.py --undo
```

## Local files

These files are created on your computer and are ignored by git:

- `anilist_cache.json` - cached AniList data
- `plex_preview.txt`, `subtitle_preview.txt` - the last previews
- `undo_log.json`, `undo_subtitles.json` - the last runs' undo records
- `subtitle_backup/` - original subtitle files saved for undo
- `health_report.txt` - the last health report
