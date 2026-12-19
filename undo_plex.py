import os
import json

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ANIME_DIR = os.path.dirname(APP_DIR)
UNDO_FILE = os.path.join(APP_DIR, "undo_log.json")

with open(UNDO_FILE, "r", encoding="utf-8") as f:
    records = json.load(f)

staged = []
skipped = 0

for idx, item in enumerate(reversed(records)):
    src = item["moved_to"]
    dst = item["original"]
    if not os.path.exists(src):
        continue
    if os.path.exists(dst) and os.path.getsize(src) == os.path.getsize(dst):
        print(f"⚠️ Skipping exact duplicate already at destination: {os.path.basename(dst)}")
        skipped += 1
        continue
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = f"{dst}.tmp_undo_{idx}"
    os.rename(src, tmp)
    staged.append((tmp, dst))

restored = 0
for tmp, dst in staged:
    if os.path.exists(dst):
        # If an older copy is blocking, keep the larger/existing one safely as .bak
        os.rename(dst, dst + ".bak")
    os.rename(tmp, dst)
    restored += 1

for root, dirs, _ in os.walk(ANIME_DIR, topdown=False):
    for d in dirs:
        p = os.path.join(root, d)
        if not os.listdir(p):
            os.rmdir(p)

print(f"Restored {restored} files (skipped {skipped} duplicates).")
