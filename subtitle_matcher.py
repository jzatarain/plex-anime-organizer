"""Match subtitle files to their video files.

Renames subtitle files so they use the same name as the video file.
Plex then loads the subtitle automatically. It can also shift subtitle
timing with a fixed number of seconds.

Run with no arguments to preview and apply renames.
Run with --shift SECONDS to also shift timestamps.
Run with --undo to restore the last run.
"""

import argparse
import json
import os
import re
import shutil
import sys

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ==================== CONFIGURATION ====================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ANIME_DIR = os.path.dirname(APP_DIR)
PREVIEW_FILE = os.path.join(APP_DIR, "subtitle_preview.txt")
UNDO_FILE = os.path.join(APP_DIR, "undo_subtitles.json")
BACKUP_DIR = os.path.join(APP_DIR, "subtitle_backup")
VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".m4v"}
SUBTITLE_EXTS = {".srt", ".ass", ".ssa"}
# =======================================================

LANG_TAGS = {
    "en", "eng", "english", "es", "spa", "spanish", "latin", "latino",
    "fr", "fre", "fra", "french", "de", "ger", "deu", "german",
    "it", "ita", "italian", "pt", "por", "portuguese", "pt-br", "br",
    "ru", "rus", "russian", "ja", "jpn", "japanese", "ar", "ara", "arabic",
    "pl", "pol", "polish", "tr", "tur", "turkish", "nl", "dut", "nld", "dutch",
    "forced", "sdh", "default", "cc",
}
LANG_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z]{2,4})?$")


def split_lang_suffix(base):
    """Split 'Show - S01E01.en' into ('Show - S01E01', ['en'])."""
    parts = base.split(".")
    lang_parts = []
    while len(parts) > 1:
        token = parts[-1]
        low = token.lower()
        if low in LANG_TAGS or (LANG_RE.match(low) and low not in ("v2", "v3")):
            lang_parts.insert(0, token)
            parts.pop()
        else:
            break
    return ".".join(parts), lang_parts


def episode_key(name):
    """Return (season, episode) for a file name. Season can be None."""
    match = re.search(r"\bS(\d{1,2})E(\d{1,4})(?:-E(\d{1,4}))?\b", name, re.IGNORECASE)
    if match:
        return int(match.group(1)), int(match.group(2))

    cleaned = re.sub(r"\[.*?\]", " ", name)
    cleaned = re.sub(r"\((?:19|20)\d{2}\)", " ", cleaned)
    cleaned = cleaned.replace("_", " ")

    match = re.search(r"\b(?:E|Ep|Episode)\s*0*(\d{1,3})(?:v\d+)?\b", cleaned, re.IGNORECASE)
    if match:
        return None, int(match.group(1))

    match = re.search(r"\s-\s*0*(\d{1,3})(?:v\d+)?(?=\s|$|\[|\()", cleaned)
    if match:
        return None, int(match.group(1))

    match = re.match(r"^\s*0*(\d{1,3})(?:v\d+)?(?=[\s\-\[\]]|$)", cleaned)
    if match:
        return None, int(match.group(1))

    match = re.search(r"\b0*(\d{1,3})(?:v\d+)?\s*$", cleaned)
    if match:
        return None, int(match.group(1))

    return None


def keys_match(sub_key, video_key):
    if sub_key is None or video_key is None:
        return False
    sub_s, sub_e = sub_key
    vid_s, vid_e = video_key
    if sub_s is not None and vid_s is not None and sub_s != vid_s:
        return False
    return sub_e == vid_e


def iter_subtitle_files():
    for root, dirs, files in os.walk(ANIME_DIR):
        if root == ANIME_DIR:
            dirs[:] = [d for d in dirs if not d.startswith((".", "_"))]
        dirs.sort()
        for name in sorted(files):
            ext = os.path.splitext(name)[1].lower()
            if ext in SUBTITLE_EXTS:
                yield root, name, ext


def build_plan(shift_seconds):
    renames = []
    shifts = []
    notes = []

    for root, name, ext in iter_subtitle_files():
        folder_files = os.listdir(root)
        videos = [
            f for f in folder_files
            if os.path.splitext(f)[1].lower() in VIDEO_EXTS
            and os.path.isfile(os.path.join(root, f))
        ]
        video_bases = {os.path.splitext(v)[0]: v for v in videos}

        sub_base, lang_parts = split_lang_suffix(os.path.splitext(name)[0])
        rel_sub = os.path.relpath(os.path.join(root, name), ANIME_DIR)

        matched_video = None
        if sub_base in video_bases:
            matched_video = video_bases[sub_base]
        else:
            sub_key = episode_key(sub_base)
            candidates = [v for v in videos if keys_match(sub_key, episode_key(os.path.splitext(v)[0]))]
            if len(candidates) == 1:
                matched_video = candidates[0]
            elif len(candidates) > 1:
                notes.append("[SKIP] %s: more than one video matches this episode." % rel_sub)
            elif sub_key is None:
                notes.append("[SKIP] %s: no episode number in the name." % rel_sub)
            else:
                notes.append("[SKIP] %s: no video file matches this episode." % rel_sub)

        final_path = os.path.join(root, name)
        if matched_video:
            video_base = os.path.splitext(matched_video)[0]
            suffix = ("." + ".".join(lang_parts)) if lang_parts else ""
            target_name = video_base + suffix + ext
            target_path = os.path.join(root, target_name)
            if target_name != name:
                if os.path.exists(target_path):
                    notes.append("[SKIP] %s: target already exists (%s)." % (rel_sub, target_name))
                else:
                    renames.append({
                        "original": final_path,
                        "target": target_path,
                        "display_from": rel_sub,
                        "display_to": os.path.relpath(target_path, ANIME_DIR),
                    })
                    final_path = target_path

            if shift_seconds:
                shifts.append({
                    "path": final_path,
                    "display": os.path.relpath(final_path, ANIME_DIR),
                })

        # Note: pre-existing correctly named subtitles get shifts too
        # only when they matched a video above.

    # Shift entries already carry the final path (after rename).
    return renames, shifts, notes


# ==================== TIMING SHIFT ====================

SRT_TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")


def shift_srt(text, delta_ms):
    def repl(match):
        total = (
            int(match.group(1)) * 3600000
            + int(match.group(2)) * 60000
            + int(match.group(3)) * 1000
            + int(match.group(4))
        )
        total = max(0, total + delta_ms)
        hours, rem = divmod(total, 3600000)
        minutes, rem = divmod(rem, 60000)
        seconds, millis = divmod(rem, 1000)
        return "%02d:%02d:%02d,%03d" % (hours, minutes, seconds, millis)

    return SRT_TIME_RE.sub(repl, text)


ASS_TIME_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})[.:](\d{2})$")


def ass_to_cs(value):
    match = ASS_TIME_RE.match(value.strip())
    if not match:
        return None
    hours, minutes, seconds, centis = (int(g) for g in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 100 + centis


def cs_to_ass(cs):
    cs = max(0, cs)
    hours, rem = divmod(cs, 360000)
    minutes, rem = divmod(rem, 6000)
    seconds, centis = divmod(rem, 100)
    return "%d:%02d:%02d.%02d" % (hours, minutes, seconds, centis)


def shift_ass(text, delta_ms):
    delta_cs = int(round(delta_ms / 10.0))
    lines = text.splitlines(keepends=True)
    in_events = False
    start_idx, end_idx = 1, 2
    out = []
    for line in lines:
        stripped = line.strip()
        ending = line[len(line.rstrip("\r\n")):]
        body = line[:len(line) - len(ending)] if ending else line
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.lower() == "[events]"
            out.append(line)
            continue
        if in_events and stripped.lower().startswith("format:"):
            fields = [f.strip().lower() for f in stripped.split(":", 1)[1].split(",")]
            if "start" in fields and "end" in fields:
                start_idx = fields.index("start")
                end_idx = fields.index("end")
            out.append(line)
            continue
        if in_events and stripped.lower().startswith(("dialogue:", "comment:")):
            prefix, rest = body.split(":", 1)
            parts = rest.split(",", max(1, max(start_idx, end_idx) + 1))
            if max(start_idx, end_idx) < len(parts):
                for idx in (start_idx, end_idx):
                    cs = ass_to_cs(parts[idx])
                    if cs is not None:
                        parts[idx] = cs_to_ass(cs + delta_cs)
                body = prefix + ":" + ",".join(parts)
            out.append(body + ending)
            continue
        out.append(line)
    return "".join(out)


def read_subtitle(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def write_shifted(path, ext, delta_ms):
    text, encoding = read_subtitle(path)
    if ext in (".ass", ".ssa"):
        shifted = shift_ass(text, delta_ms)
    else:
        shifted = shift_srt(text, delta_ms)
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(shifted)


# ==================== APPLY / UNDO ====================

def run_undo():
    if not os.path.isfile(UNDO_FILE):
        print("[OK] No subtitle undo record found. Nothing to undo.")
        return
    with open(UNDO_FILE, "r", encoding="utf-8") as f:
        records = json.load(f)

    restored = 0
    for record in reversed(records):
        try:
            if record.get("action") == "shift":
                backup = record.get("backup")
                target = record.get("path")
                if backup and os.path.isfile(backup):
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.copy2(backup, target)
                    restored += 1
            elif record.get("action") == "rename":
                src = record.get("moved_to")
                dst = record.get("original")
                if src and os.path.isfile(src) and not os.path.exists(dst):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    os.rename(src, dst)
                    restored += 1
        except Exception as exc:
            print("[ERROR] Could not undo %s: %s" % (record.get("path") or record.get("moved_to"), exc))

    try:
        os.remove(UNDO_FILE)
    except Exception:
        pass
    if os.path.isdir(BACKUP_DIR) and not os.listdir(BACKUP_DIR):
        try:
            os.rmdir(BACKUP_DIR)
        except Exception:
            pass
    print("[DONE] Restored %d subtitle files." % restored)


def apply_plan(renames, shifts, shift_seconds):
    records = []

    print("[RUN] Renaming subtitle files...")
    for item in renames:
        try:
            os.rename(item["original"], item["target"])
            records.append({
                "action": "rename",
                "original": item["original"],
                "moved_to": item["target"],
            })
            print("  %s -> %s" % (item["display_from"], item["display_to"]))
        except Exception as exc:
            print("[ERROR] Could not rename %s: %s" % (item["display_from"], exc))

    if shifts:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        delta_ms = int(round(shift_seconds * 1000))
        print("[SHIFT] Moving subtitle timing by %+.3f seconds..." % shift_seconds)
        for idx, item in enumerate(shifts):
            path = item["path"]
            if not os.path.isfile(path):
                continue
            backup = os.path.join(BACKUP_DIR, "%03d_%s" % (idx, os.path.basename(path)))
            try:
                shutil.copy2(path, backup)
                ext = os.path.splitext(path)[1].lower()
                write_shifted(path, ext, delta_ms)
                records.append({"action": "shift", "path": path, "backup": backup})
            except Exception as exc:
                print("[ERROR] Could not shift %s: %s" % (item["display"], exc))

    with open(UNDO_FILE, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=4, ensure_ascii=False)
    print("[SAFE] Undo record saved at: %s" % UNDO_FILE)
    print("[DONE] Updated %d subtitle files." % len(records))


def main():
    parser = argparse.ArgumentParser(description="Match subtitle files to their video files.")
    parser.add_argument("--shift", type=float, default=0.0,
                        help="Shift subtitle timing by this many seconds. Can be negative.")
    parser.add_argument("--undo", action="store_true",
                        help="Undo the last subtitle match run.")
    args = parser.parse_args()

    if args.undo:
        run_undo()
        return

    if not os.path.isdir(ANIME_DIR):
        print("[ERROR] Folder does not exist: %s" % ANIME_DIR)
        sys.exit(1)

    shift_seconds = args.shift or 0.0
    print("[SCAN] Looking for subtitle files in: %s" % ANIME_DIR)
    renames, shifts, notes = build_plan(shift_seconds)

    for note in notes:
        print(note)

    if not renames and not shifts:
        print("\n[OK] All subtitle files already match their videos. Nothing to change.")
        return

    print("\n[WRITE] Writing plan to: %s" % PREVIEW_FILE)
    with open(PREVIEW_FILE, "w", encoding="utf-8") as f:
        f.write("=" * 72 + "\n")
        f.write("                    SUBTITLE RENAMING PREVIEW\n")
        f.write("=" * 72 + "\n\n")
        for item in renames:
            f.write("FROM: %s\n" % item["display_from"])
            f.write("TO:   %s\n" % item["display_to"])
            f.write("-" * 72 + "\n")
        if shifts:
            f.write("\nTiming shift: %+.3f seconds for %d subtitle files.\n" % (shift_seconds, len(shifts)))
            f.write("-" * 72 + "\n")
            for item in shifts:
                f.write("SHIFT: %s\n" % item["display"])
        if not renames:
            f.write("\nNo files need a new name.\n")

    print("\n[RENAMES] %d subtitle files will get a new name." % len(renames))
    if shifts:
        print("[SHIFTS] %d subtitle files will move in time by %+.3f seconds." % (len(shifts), shift_seconds))
    choice = input("\nAre you satisfied with this plan? Type 'yes' to apply changes: ").strip().lower()
    if choice != "yes":
        print("[STOP] No files were changed.")
        return

    apply_plan(renames, shifts, shift_seconds)
    try:
        os.remove(PREVIEW_FILE)
    except Exception:
        pass
    print("\n[OK] All operations completed successfully!")


if __name__ == "__main__":
    main()
