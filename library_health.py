"""Check the anime library for problems.

Checks each show folder for:
- Video files that do not follow the Plex naming pattern.
- Files outside a Season folder, or folders with an unusual name.
- Duplicate episodes and gaps in episode numbers.
- Subtitle files that do not match a video file.
- Shows that have no AniList match in the cache.
- Season 01 episode count that differs from the AniList episode count.

The check only reads files. It writes health_report.txt in this folder.
"""

import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ==================== CONFIGURATION ====================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ANIME_DIR = os.path.dirname(APP_DIR)
CACHE_FILE = os.path.join(APP_DIR, "anilist_cache.json")
REPORT_FILE = os.path.join(APP_DIR, "health_report.txt")
CACHE_VERSION = 8
VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa"}
# =======================================================

SEASON_DIR_RE = re.compile(r"^Season (\d{2})$")
LANG_TAGS = {
    "en", "eng", "english", "es", "spa", "spanish", "latin", "latino",
    "fr", "fre", "fra", "french", "de", "ger", "deu", "german",
    "it", "ita", "italian", "pt", "por", "portuguese", "pt-br", "br",
    "ru", "rus", "russian", "ja", "jpn", "japanese", "ar", "ara", "arabic",
    "pl", "pol", "polish", "tr", "tur", "turkish", "nl", "dut", "nld", "dutch",
    "forced", "sdh", "default", "cc",
}
LANG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z]{2,4})?$")


def load_cache():
    if not os.path.isfile(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if data.get("_cache_version") != CACHE_VERSION:
        return {}
    data.pop("_cache_version", None)
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def clean_anime_name(folder_name):
    name = re.sub(r"^\[([A-Za-z0-9])\]", r"\1", folder_name.strip())
    name = re.sub(r"\[.*?\]", "", name)
    name = re.sub(r"\(.*?\)", "", name)
    name = re.sub(r"\{.*?\}", "", name)
    name = name.replace("*", " ")
    name = re.sub(
        r"\b(BD|1080p|720p|480p|HEVC|x265|x264|10bit|Dual-Audio|Dual Audio|Multi-Subs|Batch|Complete|The Complete Series|Season \d+|S\d+)\b",
        "",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(r"\b\d+\s*-\s*\d+\b", "", name)
    return " ".join(name.split()).strip(" -*")


def strip_lang_suffix(stem):
    parts = stem.split(".")
    while len(parts) > 1:
        low = parts[-1].lower()
        if low in LANG_TAGS or (LANG_RE.match(low) and low not in ("v2", "v3")):
            parts.pop()
        else:
            break
    return ".".join(parts)


def main():
    cache = load_cache()
    issues = []  # (severity, category, show, message)

    def add(severity, category, show, message):
        issues.append((severity, category, show, message))

    show_dirs = []
    if os.path.isdir(ANIME_DIR):
        for name in sorted(os.listdir(ANIME_DIR)):
            if name.startswith((".", "_")):
                continue
            path = os.path.join(ANIME_DIR, name)
            if os.path.isdir(path):
                show_dirs.append((name, path))

    total_videos = 0
    total_subtitles = 0

    for show, show_path in show_dirs:
        try:
            entries = sorted(os.listdir(show_path))
        except OSError as exc:
            add("ERROR", "Folder", show, "Could not read folder: %s" % exc)
            continue

        season_dirs = []
        for entry in entries:
            entry_path = os.path.join(show_path, entry)
            if os.path.isdir(entry_path):
                if SEASON_DIR_RE.match(entry):
                    season_dirs.append((entry, entry_path))
                else:
                    add("ERROR", "Folder", show, "Folder '%s' is not named 'Season NN'." % entry)
            else:
                ext = os.path.splitext(entry)[1].lower()
                if ext in VIDEO_EXTS or ext in SUBTITLE_EXTS:
                    add("ERROR", "Folder", show, "File '%s' is directly in the show folder, not in a Season folder." % entry)

        if not season_dirs:
            add("ERROR", "Folder", show, "No 'Season NN' folder found.")

        cache_key = clean_anime_name(show).lower().strip("!?. ")
        meta = cache.get(cache_key)
        if not isinstance(meta, dict) or meta.get("year") is None:
            add("WARNING", "AniList", show, "No AniList match in the cache. Run the organizer once to look it up.")

        show_videos = 0
        for season_name, season_path in season_dirs:
            season_num = int(SEASON_DIR_RE.match(season_name).group(1))
            try:
                files = sorted(os.listdir(season_path))
            except OSError:
                continue

            videos = []
            subtitles = []
            for name in files:
                full = os.path.join(season_path, name)
                if not os.path.isfile(full):
                    continue
                ext = os.path.splitext(name)[1].lower()
                if ext in VIDEO_EXTS:
                    videos.append(name)
                elif ext in SUBTITLE_EXTS:
                    subtitles.append(name)

            total_videos += len(videos)
            total_subtitles += len(subtitles)
            show_videos += len(videos)

            canonical_re = re.compile(
                r"^" + re.escape(show) + r" - S(\d{2})E(\d{2,3})(?:-E(\d{2,3}))?(?=$|[ .])",
                re.IGNORECASE,
            )

            episode_map = {}
            video_bases = set()
            for name in videos:
                stem = os.path.splitext(name)[0]
                video_bases.add(stem.lower())
                match = canonical_re.match(name)
                rel = season_name + "/" + name
                if not match:
                    add("ERROR", "Naming", show, "%s does not follow Plex naming (expected '%s - %sE01...')." % (rel, show, season_name.replace("Season ", "S")))
                    continue
                tag_season = int(match.group(1))
                start_ep = int(match.group(2))
                end_ep = int(match.group(3)) if match.group(3) else start_ep
                if tag_season != season_num:
                    add("ERROR", "Naming", show, "%s has season tag S%02d but is inside %s." % (rel, tag_season, season_name))
                if " - ALT (" in name:
                    continue
                episode_map.setdefault(start_ep, []).append((end_ep, name))

            for ep, items in sorted(episode_map.items()):
                if len(items) > 1:
                    names = ", ".join(n for _, n in items)
                    add("ERROR", "Duplicate", show, "%s has %d files for episode %d: %s" % (season_name, len(items), ep, names))

            if episode_map:
                covered = set()
                for start_ep, items in episode_map.items():
                    end_ep = max(e for e, _ in items)
                    covered.update(range(start_ep, end_ep + 1))
                max_ep = max(covered)
                missing = sorted(set(range(1, max_ep + 1)) - covered)
                if missing:
                    add("WARNING", "Gap", show, "%s is missing episode numbers: %s" % (season_name, format_ranges(missing)))

            for sub in subtitles:
                stem = strip_lang_suffix(os.path.splitext(sub)[0])
                if stem.lower() not in video_bases:
                    add("ERROR", "Subtitle", show, "%s/%s has no video file with the same name." % (season_name, sub))

            if season_num == 1 and season_name == "Season 01" and isinstance(meta, dict):
                expected = meta.get("episodes")
                if meta.get("type") == "TV" and isinstance(expected, int) and expected > 0 and episode_map:
                    present = max(max(e for e, _ in items) for items in episode_map.values())
                    if present < expected:
                        add("INFO", "AniList", show, "AniList lists %d episodes, but Season 01 has %d." % (expected, present))

    counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for severity, _, _, _ in issues:
        counts[severity] = counts.get(severity, 0) + 1

    lines = []
    lines.append("=" * 72)
    lines.append("                    PLEX ANIME LIBRARY HEALTH CHECK")
    lines.append("=" * 72)
    lines.append("Folder: %s" % ANIME_DIR)
    lines.append("Checked: %d shows, %d video files, %d subtitle files" % (len(show_dirs), total_videos, total_subtitles))
    lines.append("")
    lines.append("Summary")
    lines.append("  ERROR:   %d" % counts["ERROR"])
    lines.append("  WARNING: %d" % counts["WARNING"])
    lines.append("  INFO:    %d" % counts["INFO"])
    lines.append("")

    if not issues:
        lines.append("[OK] No problems found.")
    else:
        for severity in ("ERROR", "WARNING", "INFO"):
            group = [i for i in issues if i[0] == severity]
            if not group:
                continue
            lines.append("-" * 72)
            lines.append("%s (%d)" % (severity + "S" if severity != "INFO" else "INFO", len(group)))
            lines.append("-" * 72)
            for _, category, show, message in group:
                lines.append("[%s] %s | %s | %s" % (severity, category, show, message))
            lines.append("")

    report = "\n".join(lines) + "\n"
    print(report)
    try:
        with open(REPORT_FILE, "w", encoding="utf-8") as f:
            f.write(report)
        print("Report saved to: %s" % REPORT_FILE)
    except OSError as exc:
        print("[WARN] Could not save report file: %s" % exc)


def format_ranges(numbers):
    ranges = []
    start = prev = numbers[0]
    for num in numbers[1:]:
        if num == prev + 1:
            prev = num
            continue
        ranges.append((start, prev))
        start = prev = num
    ranges.append((start, prev))
    parts = []
    for start, end in ranges:
        if start == end:
            parts.append(str(start))
        elif end == start + 1:
            parts.append("%d, %d" % (start, end))
        else:
            parts.append("%d-%d" % (start, end))
    return ", ".join(parts)


if __name__ == "__main__":
    main()
