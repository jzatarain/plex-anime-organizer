import os
import re
import sys
import json
import time
import unicodedata
import requests

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ==================== CONFIGURATION ====================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ANIME_DIR = os.path.dirname(APP_DIR)
PREVIEW_FILE = os.path.join(APP_DIR, "plex_preview.txt")
CACHE_FILE = os.path.join(APP_DIR, "anilist_cache.json")
MOVIES_AS_TV_SPECIALS = True
CACHE_VERSION = 8
# =======================================================

API_URL = "https://graphql.anilist.co"
HEADERS = {
    "User-Agent": "PlexAnimeOrganizer/10.1",
    "Content-Type": "application/json",
    "Accept": "application/json"
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)

VALID_EXTS = {".mkv", ".mp4", ".avi", ".srt"}
SUBTITLE_EXTS = {".srt"}
STOP_WORDS = {"the", "and", "for", "with", "from", "into", "of", "to", "in", "on", "a", "an"}

STRUCTURAL_SUBFOLDERS = re.compile(
    r'^(season\s*[\d.]+(?:\s*-\s*.*)?|s\d+(?:\s*-\s*.*)?|specials?|extras?|ovas?|oads?|movies?|'
    r'featurettes?|shorts?|other|sp|part\s*\d+|'
    r'(?:nc)?ops?\s*[-&/]\s*(?:nc)?eds?|openings?(?:\s*[-&/]\s*endings?)?|endings?|ncops?|nceds?|'
    r'.*\b(2nd|3rd|4th)\s*season\b.*|.*\b(ni|san)\s*gakki\b.*|.*\bichi\s*gakki\b.*|'
    r'.*\b(specials?|ovas?|oads?)\b.*|\d+\.\s*(series|movies|extra)|animepahe_.*)$',
    re.IGNORECASE
)

GRAPHQL_QUERY = """
query ($search: String) {
  Page(perPage: 5) {
    media(search: $search, type: ANIME, sort: [POPULARITY_DESC]) {
      id
      title {
        english
        romaji
        native
      }
      synonyms
      format
      episodes
      seasonYear
      relations {
        edges {
          relationType
          node {
            id
            title {
              english
              romaji
            }
            synonyms
            format
            episodes
            seasonYear
          }
        }
      }
    }
  }
}
"""


def strip_accents(text):
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def normalize_text(text):
    ascii_text = strip_accents(text.lower())
    return " ".join(re.findall(r'[a-z0-9]+', ascii_text))



def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if data.get("_cache_version") != CACHE_VERSION:
                print(f"[CACHE] Upgrading stale cache to v{CACHE_VERSION}...")
                return {"_cache_version": CACHE_VERSION}
            return data
        except Exception as e:
            print(f"[WARN] Could not read cache file, starting fresh: {e}")
    return {"_cache_version": CACHE_VERSION}


def save_cache(cache_data):
    try:
        cache_data["_cache_version"] = CACHE_VERSION
        with open(CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(cache_data, f, indent=4, ensure_ascii=False)
    except Exception as e:
        print(f"[WARN] Could not save cache file: {e}")


def unwrap_legacy_name(base_name):
    current = base_name.strip()
    for _ in range(10):
        changed = False
        alt_match = re.search(r'\s-\sALT\s*\((.+)\)$', current)
        if alt_match:
            current = alt_match.group(1).strip()
            changed = True
            continue

        stacked_match = re.match(r'^(.+?)\s-\sS\d{2}(?:E\d{2}(?:-E\d{2})?(?:v\d+)?)?\s-\s(.+)$', current, re.IGNORECASE)
        if stacked_match:
            prefix_norm = normalize_text(stacked_match.group(1).replace("_", " "))
            rem_clean = re.sub(r'\[.*?\]', '', stacked_match.group(2)).replace("_", " ").strip()
            rem_norm = normalize_text(rem_clean)
            if rem_norm.startswith(prefix_norm):
                current = stacked_match.group(2).replace("_", " ").strip()
                changed = True
                continue

        if not changed:
            break
    return current

def clean_anime_name(folder_name):
    name = re.sub(r'^\[([A-Za-z0-9])\]', r'\1', folder_name.strip())
    name = re.sub(r'\[.*?\]', '', name)
    name = re.sub(r'\(.*?\)', '', name)
    name = re.sub(r'\{.*?\}', '', name)
    name = name.replace('*', ' ')
    name = re.sub(
        r'\b(BD|1080p|720p|480p|HEVC|x265|x264|10bit|Dual-Audio|Dual Audio|Multi-Subs|Batch|Complete|The Complete Series|Season \d+|S\d+)\b',
        '',
        name,
        flags=re.IGNORECASE
    )
    name = re.sub(r'\b\d+\s*-\s*\d+\b', '', name)
    return " ".join(name.split()).strip(" -*")


def extract_title_from_files(folder_path):
    if not os.path.isdir(folder_path):
        return None
    for root, _, files in os.walk(folder_path):
        for fn in sorted(files):
            stem, ext = os.path.splitext(fn)
            if ext.lower() not in VALID_EXTS or ext.lower() in SUBTITLE_EXTS:
                continue
            unwrapped = unwrap_legacy_name(stem)
            cleaned = re.sub(r'^\[([A-Za-z0-9])\]', r'\1', unwrapped.strip())
            cleaned = re.sub(r'\[.*?\]', '', cleaned)
            cleaned = re.sub(r'\((?:19|20)\d{2}\)', '', cleaned).replace('*', ' ').strip()
            m = re.match(
                r'^(.+?)\s*(?:-\s*(?:S\d+|E\d+|Ep\s*\d+|OVA|OAD|SP|\d{2,3}\b)|S\d+E\d+)',
                cleaned,
                re.IGNORECASE
            )
            if m:
                candidate = clean_anime_name(m.group(1))
                if len(candidate) >= 3:
                    return candidate
    return None


def is_good_match(query_str, media_obj):
    titles = media_obj.get("title", {})
    candidates = [
        titles.get("english") or "",
        titles.get("romaji") or "",
        titles.get("native") or ""
    ]
    synonyms = media_obj.get("synonyms") or list()
    raw_names = strip_accents(" ".join(candidates + synonyms).lower())
    collapsed_names = re.sub(r'[^a-z0-9\s]', '', raw_names)
    spaced_names = re.sub(r'[^a-z0-9]+', ' ', raw_names)
    all_names = f"{raw_names} {collapsed_names} {spaced_names}"

    def score(text):
        ascii_text = strip_accents(text.lower())
        words = [
            w for w in re.findall(r'\w+', ascii_text)
            if len(w) >= 2 and w not in STOP_WORDS
        ]
        if not words:
            return 1.0 if ascii_text.strip() in all_names else 0.0
        hits = sum(1 for w in words if re.search(r'\b' + re.escape(w) + r'\b', all_names))
        return hits / len(words)

    expanded_query = re.sub(r'([a-z])([A-Z])', r'\1 \2', query_str)
    return max(score(query_str), score(expanded_query)) >= 0.75


def extract_relations(media_obj):
    related_items = list()
    edges = media_obj.get("relations", {}).get("edges", list())
    for edge in edges:
        rel_type = edge.get("relationType")
        node = edge.get("node", {})
        if rel_type not in (
            "SEQUEL", "PREQUEL", "PARENT", "SIDE_STORY", "SPECIAL", "OVA", "SUMMARY", "ALTERNATIVE", "SPIN_OFF"
        ):
            continue
        titles = node.get("title", {})
        primary_names = [
            titles.get("english") or "",
            titles.get("romaji") or ""
        ]
        all_names = primary_names + (node.get("synonyms") or list())
        clean_names = [normalize_text(n) for n in all_names if n]
        raw_names = [n for n in primary_names if n]
        related_items.append({
            "id": node.get("id"),
            "relationType": rel_type,
            "format": node.get("format"),
            "episodes": node.get("episodes"),
            "year": node.get("seasonYear") or 9999,
            "names": clean_names,
            "raw_names": raw_names
        })
    return related_items


def query_anilist(search_term, retries=3):
    for attempt in range(1, retries + 1):
        try:
            response = SESSION.post(
                API_URL,
                json={"query": GRAPHQL_QUERY, "variables": {"search": search_term}},
                timeout=(10, 30)
            )
            if response.status_code == 200:
                media_list = response.json().get("data", {}).get("Page", {}).get("media", list())
                for media in media_list:
                    if is_good_match(search_term, media):
                        titles = media.get("title", {})
                        title = titles.get("english") or titles.get("romaji") or search_term
                        fmt = media.get("format")
                        year = media.get("seasonYear")
                        anime_type = "Movie" if fmt == "MOVIE" else "TV"
                        relations = extract_relations(media)
                        return {
                            "id": media.get("id"),
                            "title": title,
                            "type": anime_type,
                            "format": fmt,
                            "episodes": media.get("episodes"),
                            "year": year,
                            "relations": relations
                        }, True
                return None, True
            elif response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", 15))
                print(f"[WAIT] Rate limited by AniList. Sleeping for {retry_after}s...")
                time.sleep(retry_after)
            elif response.status_code >= 500:
                print(f"[WARN] AniList server error ({response.status_code}). Retry {attempt}/{retries}...")
                time.sleep(3 * attempt)
            else:
                print(f"[ERROR] Unexpected HTTP {response.status_code} for '{search_term}'")
                return None, False
        except requests.exceptions.Timeout:
            print(f"[WARN] Timeout searching '{search_term}' (attempt {attempt}/{retries}). Retrying...")
            time.sleep(3 * attempt)
        except requests.exceptions.RequestException as e:
            print(f"[ERROR] Network error: {e} (attempt {attempt}/{retries})")
            time.sleep(3 * attempt)
    return None, False


def fetch_anime_info(anime_name, cache, need_relations=False, folder_path=None):
    cache_key = anime_name.lower().strip("!?. ")

    if cache_key in cache and isinstance(cache.get(cache_key), dict):
        cached_item = cache.get(cache_key)
        has_raw_names = all("raw_names" in r for r in cached_item.get("relations", list()))
        is_valid_hit = cached_item.get("year") is not None and "episodes" in cached_item
        if is_valid_hit and (not need_relations or ("relations" in cached_item and "format" in cached_item and has_raw_names)):
            print(f"[CACHE] Loaded from cache: '{anime_name}' -> '{cached_item.get('title')}'")
            return dict(cached_item), False

    print(f"[SEARCH] Searching AniList for: '{anime_name}'...")
    had_network_error = False

    search_candidates = [anime_name]
    ascii_name = strip_accents(anime_name)
    if ascii_name.lower() != anime_name.lower():
        search_candidates.append(ascii_name)

    if " - " in anime_name:
        prefix = anime_name.split(" - ", 1)[0].strip()
        if len(prefix) >= 3 and prefix.lower() not in {c.lower() for c in search_candidates}:
            search_candidates.append(prefix)

    if folder_path:
        inferred_title = extract_title_from_files(folder_path)
        if inferred_title and inferred_title.lower() not in {c.lower() for c in search_candidates}:
            search_candidates.append(inferred_title)

    words = ascii_name.split()
    while len(words) > 1:
        words.pop()
        if words[-1].lower() in STOP_WORDS and len(words) > 1:
            continue
        shorter = " ".join(words).strip(" -_")
        if len(shorter) < 3:
            break
        if shorter.lower() not in {c.lower() for c in search_candidates}:
            search_candidates.append(shorter)

    for idx, candidate in enumerate(search_candidates):
        if idx > 0:
            print(f"   -> Retrying with fallback query: '{candidate}'...")
            time.sleep(0.5)
        result, ok = query_anilist(candidate)
        if not ok:
            had_network_error = True
        if result:
            cache.update({cache_key: result})
            return dict(result), True

    fallback = {"title": anime_name, "type": "TV", "format": "TV", "episodes": None, "year": None, "relations": list()}
    if had_network_error:
        print(f"[WARN] Network/API timeout prevented lookup for '{anime_name}'. Skipping cache write so next run retries.")
        return fallback, False

    print(f"[WARN] No match found for '{anime_name}'. Keeping cleaned folder name.")
    cache.update({cache_key: fallback})
    return fallback, True


def shares_title_prefix(title_a, title_b):
    """
    True when two series share their core franchise title (e.g. 'Rage of Bahamut Genesis' and
    'Rage of Bahamut Virgin Soul', or 'PSYCHO-PASS' and 'PSYCHO-PASS 2', or 'FLCL' and 'FLCL Progressive').
    False for completely different series titles (e.g. 'Bakemonogatari' vs 'Nekomonogatari Black',
    'Fate/Zero' vs 'Fate/stay night [Unlimited Blade Works]', 'Code Geass Lelouch' vs 'Code Geass Rozé').
    """
    words_a = [w for w in normalize_text(title_a).split() if len(w) >= 2 and w not in STOP_WORDS]
    words_b = [w for w in normalize_text(title_b).split() if len(w) >= 2 and w not in STOP_WORDS]
    if not words_a or not words_b:
        return False
    if len(words_a) <= 2:
        return words_b[:len(words_a)] == words_a
    return words_a[:2] == words_b[:2]


def shares_franchise_title(title_a, title_b):
    """True when two titles share most of their core words, regardless of word order
    (e.g. 'Sayonara Zetsubou Sensei' vs 'Zoku Sayonara Zetsubou Sensei' or
    'Goku Sayonara Zetsubou Sensei' vs 'Zan Sayonara Zetsubou Sensei')."""
    if shares_title_prefix(title_a, title_b):
        return True
    words_a = set(w for w in normalize_text(title_a).split() if len(w) >= 2 and w not in STOP_WORDS)
    words_b = set(w for w in normalize_text(title_b).split() if len(w) >= 2 and w not in STOP_WORDS)
    if not words_a or not words_b:
        return False
    common = words_a & words_b
    return len(common) >= 2 and len(common) * 2 >= min(len(words_a), len(words_b))


# Season 00 episode numbers that must match TMDB/TVDB specials order.
# AniList has no special numbering, so some franchises need an explicit map.
# show title (normalized) -> {special name (normalized): (first S00 number, label)}
SPECIAL_NUMBER_OVERRIDES = {
    "sayonara zetsubou sensei": {
        "sayonara zetsubou sensei jo zetsubou shoujo senshuu": (1, "Jo - Zetsubou Shoujo Senshuu"),
        "sayonara zetsubou sensei jo zoku zetsubou shoujo senshuu": (2, "Jo - Zoku Zetsubou Shoujo Senshuu"),
        "goku sayonara zetsubou sensei": (3, "Goku Sayonara Zetsubou Sensei - {n:02d}"),
        "zan sayonara zetsubou sensei bangaichi": (6, "Zan Sayonara Zetsubou Sensei Bangaichi - {n:02d}"),
        "sayonara zetsubou sensei special": (8, "Sayonara Zetsubou Sensei Special"),
    },
}


def canonical_special_number(safe_title, text_parts, ordinal):
    """Return (S00 episode number, label) from SPECIAL_NUMBER_OVERRIDES, or (None, None)."""
    mapping = SPECIAL_NUMBER_OVERRIDES.get(normalize_text(safe_title))
    if not mapping:
        return None, None
    text = normalize_text(" ".join(p for p in text_parts if p))
    step = ordinal if ordinal and ordinal >= 1 else 1
    for name in sorted(mapping, key=len, reverse=True):
        if name in text:
            first, label = mapping[name]
            number = first + step - 1
            try:
                label = label.format(n=step)
            except (IndexError, KeyError, ValueError):
                pass
            return number, label
    return None, None


def is_direct_sequel(parent_meta, child_meta):
    if not shares_title_prefix(parent_meta.get("title", ""), child_meta.get("title", "")):
        return False
    child_id = child_meta.get("id")
    child_norm = normalize_text(child_meta.get("title", ""))
    for rel in parent_meta.get("relations", list()):
        if rel.get("relationType") == "SEQUEL":
            if child_id and rel.get("id") == child_id:
                return True
            if child_norm and child_norm in rel.get("names", list()):
                return True
    return False


def has_direct_same_series_prequel(media_meta):
    """True only if media_meta has an explicit TV PREQUEL with the same core franchise title."""
    my_title = media_meta.get("title", "")
    for rel in media_meta.get("relations", list()):
        if rel.get("relationType") == "PREQUEL" and rel.get("format") in ("TV", "TV_SHORT"):
            if any(shares_title_prefix(n, my_title) for n in rel.get("raw_names", list())):
                return True
    return False


def resolve_series_hierarchy(anime_meta, original_clean_name, cache):
    """
    Resolves series hierarchy cleanly:
    - TV sequels sharing the same series prefix are grouped under the root TV series.
    - Distinct standalone TV series with different titles remain separate TV shows.
    - OVAs/Specials/ONAs/Movies attached to a TV series (e.g. 'Great Pretender - Razbliuto') are placed in
      that TV series' Season 00.
    """
    if not anime_meta or anime_meta.get("year") is None:
        return anime_meta

    current_fmt = anime_meta.get("format")

    if current_fmt == "MOVIE":
        has_tv_anchor = any(
            r.get("relationType") in ("PARENT", "PREQUEL", "SEQUEL") and r.get("format") in ("TV", "TV_SHORT")
            for r in anime_meta.get("relations", list())
        )
        if not has_tv_anchor:
            return anime_meta

    ep_count = anime_meta.get("episodes") or 0
    is_standalone_ona_series = (current_fmt == "ONA" and ep_count >= 6)

    if (current_fmt in ("TV", "TV_SHORT") or is_standalone_ona_series) and not has_direct_same_series_prequel(anime_meta):
        res = dict(anime_meta)
        res["keep_existing_seasons"] = True
        return res

    visited = set()
    if anime_meta.get("id"):
        visited.add(anime_meta["id"])
    visited.add(anime_meta.get("title", "").lower())

    chain = [anime_meta]
    current = anime_meta

    for _ in range(12):
        next_rel = None
        if current.get("format") in ("TV", "TV_SHORT") or is_standalone_ona_series:
            priority_rules = [
                (("PREQUEL",), ("TV", "TV_SHORT", "ONA")),
                (("PREQUEL",), ("OVA", "SPECIAL", "MOVIE")),
            ]
        else:
            priority_rules = [
                (("PARENT",), ("TV", "TV_SHORT", "ONA")),
                (("PREQUEL",), ("TV", "TV_SHORT", "ONA")),
                (("SIDE_STORY", "SPIN_OFF", "ALTERNATIVE"), ("TV", "TV_SHORT", "ONA")),
                (("PARENT", "PREQUEL"), ("OVA", "SPECIAL", "MOVIE")),
            ]

        for rel_types, formats in priority_rules:
            for rel in current.get("relations", list()):
                if rel.get("relationType") in rel_types and rel.get("format") in formats:
                    raw_names = rel.get("raw_names", list())
                    if not raw_names:
                        continue
                    cand_title = raw_names[0]
                    if current.get("format") in ("TV", "TV_SHORT") and not shares_franchise_title(cand_title, current.get("title", "")):
                        continue
                    rel_id = rel.get("id")
                    if (rel_id and rel_id in visited) or cand_title.lower() in visited:
                        continue
                    next_rel = rel
                    break
            if next_rel:
                break

        if not next_rel:
            break

        cand_title = next_rel["raw_names"][0]
        if next_rel.get("id"):
            visited.add(next_rel["id"])
        visited.add(cand_title.lower())

        parent_meta, made_api_call = fetch_anime_info(cand_title, cache, need_relations=True)
        if made_api_call:
            save_cache(cache)
            time.sleep(0.7)

        if not parent_meta or parent_meta.get("year") is None:
            break

        chain.append(parent_meta)
        current = parent_meta

    ancestors_top_down = list(reversed(chain))
    root_tv = next(
        (m for m in ancestors_top_down if m.get("format") in ("TV", "TV_SHORT") or (m.get("format") == "ONA" and (m.get("episodes") or 0) >= 6)),
        None
    )

    if not root_tv:
        return anime_meta

    if current_fmt in ("TV", "TV_SHORT"):
        if root_tv.get("title") == anime_meta.get("title"):
            res = dict(anime_meta)
            res["keep_existing_seasons"] = True
            return res

        tv_chain = [m for m in ancestors_top_down if m.get("format") in ("TV", "TV_SHORT")]
        season_num = len(tv_chain)
        prior_episodes = sum((m.get("episodes") or 0) for m in tv_chain[:-1])

        return {
            "id": root_tv.get("id"),
            "title": root_tv.get("title"),
            "type": "TV",
            "format": "TV",
            "episodes": root_tv.get("episodes"),
            "year": root_tv.get("year"),
            "force_season": season_num,
            "abs_offset": prior_episodes,
            "relations": anime_meta.get("relations", list()),
        }

    if current_fmt in ("OVA", "SPECIAL", "MOVIE", "ONA"):
        return {
            "id": root_tv.get("id"),
            "title": root_tv.get("title"),
            "type": "TV",
            "format": "TV",
            "episodes": root_tv.get("episodes"),
            "year": root_tv.get("year"),
            "force_season": 0,
            "special_subtitle": sanitize_filename(original_clean_name),
            "relations": anime_meta.get("relations", list()),
        }

    return anime_meta


def is_same_series_sequel(parent_title, sequel_title):
    """True when a sequel title contains all core words of the parent title (e.g. 'Zoku Sayonara Zetsubou Sensei')."""
    parent_words = [w for w in normalize_text(parent_title).split() if len(w) >= 2 and w not in STOP_WORDS]
    sequel_words = set(normalize_text(sequel_title).split())
    return bool(parent_words) and all(w in sequel_words for w in parent_words)


def detect_standalone_spinoff_from_file(unwrapped_base, parent_meta, cache):
    norm_file = normalize_text(unwrapped_base)
    if not norm_file or not parent_meta:
        return None

    for rel in parent_meta.get("relations", list()):
        if rel.get("relationType") not in ("SPIN_OFF", "SEQUEL"):
            continue
        for rel_name in rel.get("names", list()):
            if len(rel_name) >= 10 and rel_name in norm_file:
                raw_names = rel.get("raw_names", list())
                title = raw_names[0] if raw_names else rel_name.title()
                fmt = rel.get("format")
                if rel.get("relationType") == "SEQUEL" and is_same_series_sequel(parent_meta.get("title", ""), title):
                    continue
                if fmt in ("TV", "TV_SHORT", "ONA") and not shares_title_prefix(parent_meta.get("title", ""), title):
                    return {
                        "title": title,
                        "type": "Movie" if fmt == "MOVIE" else "TV",
                        "format": fmt,
                        "year": rel.get("year") if rel.get("year") != 9999 else None,
                    }
    return None


def map_franchise_episode(season, episode, abs_offset):
    if episode is None or season == 0:
        return season, episode
    if abs_offset and episode > abs_offset:
        return season, (episode - abs_offset)
    return season, episode


def match_subfolder_to_parent_relation(sub_clean, parent_clean, parent_meta):
    sub_norm = normalize_text(sub_clean)
    parent_norm = normalize_text(parent_clean)
    if not sub_norm:
        return None

    sub_spaced = normalize_text(re.sub(r'([a-zA-Z])([A-Z][a-z]+)$', r'\1 \2', sub_clean))

    if sub_norm == parent_norm or sub_spaced == parent_norm:
        return {"season": 1, "is_special": False}

    relations = parent_meta.get("relations", list())
    tv_sequels = sorted(
        [r for r in relations if r.get("relationType") == "SEQUEL" and r.get("format") in ("TV", "TV_SHORT")],
        key=lambda x: x.get("year", 9999)
    )

    for rel in relations:
        rel_type = rel.get("relationType")
        if rel_type in ("PREQUEL", "PARENT", "SPIN_OFF"):
            continue
        fmt = rel.get("format")
        for rel_name in rel.get("names", list()):
            phrase_match = (
                len(sub_norm) >= 6
                and " " in sub_norm
                and rel_type in ("SIDE_STORY", "SPECIAL", "OVA", "SUMMARY")
                and re.search(r'\b' + re.escape(sub_norm) + r'\b', rel_name)
            )
            if sub_norm == rel_name or sub_spaced == rel_name or phrase_match:
                if fmt in ("MOVIE", "OVA", "SPECIAL", "ONA") or rel_type in ("SIDE_STORY", "SPECIAL", "OVA", "SUMMARY"):
                    return {"season": 0, "is_special": True}

                if rel_type == "SEQUEL" and fmt in ("TV", "TV_SHORT"):
                    if not any(shares_title_prefix(parent_meta.get("title", ""), rn) for rn in rel.get("raw_names", list())):
                        continue
                    season_num = 2
                    for idx, seq in enumerate(tv_sequels, start=2):
                        if seq == rel:
                            season_num = idx
                            break
                    return {"season": season_num, "is_special": False}

    return None


def find_parent_from_cache(folder_clean, folder_meta, all_top_folders, cache):
    folder_norm = normalize_text(folder_clean)
    if not folder_norm or not folder_meta:
        return None

    folder_fmt = folder_meta.get("format")
    if folder_fmt in ("TV", "TV_SHORT") and not has_direct_same_series_prequel(folder_meta):
        return None

    for other_folder in all_top_folders:
        other_clean = clean_anime_name(other_folder)
        other_norm = normalize_text(other_clean)
        if not other_norm or other_norm == folder_norm:
            continue

        parent_meta = cache.get(other_clean.lower().strip("!?. "))
        if not isinstance(parent_meta, dict) or parent_meta.get("type") != "TV":
            continue

        if folder_fmt in ("TV", "TV_SHORT"):
            if is_direct_sequel(parent_meta, folder_meta):
                merged = dict(parent_meta)
                merged["force_season"] = 2
                return merged
            continue

        rel_match = match_subfolder_to_parent_relation(folder_clean, other_clean, parent_meta)
        if rel_match:
            merged = dict(parent_meta)
            merged["force_season"] = rel_match.get("season", 0)
            if rel_match.get("is_special"):
                merged["special_subtitle"] = sanitize_filename(folder_clean)
            return merged

    return None


def parse_numbered_movie_series(title_str):
    match = re.search(
        r'^(.*?)\s*(?:#|Case.?|Part|Chapter|Movie)\s*0*(\d{1,2})\b',
        title_str,
        re.IGNORECASE
    )
    if match:
        base_series = match.group(1).strip(" -_:")
        part_num = int(match.group(2))
        if len(base_series) >= 4:
            return base_series, part_num
    return None, None


def sanitize_filename(name):
    cleaned = name.replace("’", "'").replace("‘", "'").replace("“", "").replace("”", "")
    cleaned = re.sub(r'\s*\(TV\)\s*$', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'[/\\:]', ' ', cleaned)
    cleaned = re.sub(r'[*?"<>|]', '', cleaned)
    return " ".join(cleaned.split()).strip(" .")


def extract_episode_title(base_name, safe_title):
    source_text = unwrap_legacy_name(base_name)

    existing_match = re.match(
        rf'^{re.escape(safe_title)}\s*-\s*S\d+E\d+(?:-E\d+)?(?:v\d+)?\s*-\s*(.+)$',
        source_text,
        re.IGNORECASE
    )
    if existing_match:
        ep_title = sanitize_filename(existing_match.group(1))
        if len(ep_title) >= 2 and not re.match(r'^(E|Ep|Episode|S\d+E\d+)\s*\d*$', ep_title, re.IGNORECASE):
            return ep_title

    cleaned = re.sub(r'\[.*?\]', '', source_text)
    cleaned = re.sub(r'\((?:19|20)\d{2}\)', '', cleaned)
    cleaned = cleaned.replace('*', ' ')
    cleaned = re.sub(
        r'\b(BD|1080p|720p|480p|HEVC|x265|x264|10bit|Dual-Audio|Dual Audio|Multi-Subs|WEB-DL|WEBRip|BluRay)\b',
        '',
        cleaned,
        flags=re.IGNORECASE
    )
    cleaned = " ".join(cleaned.split()).strip(" -*")

    if cleaned.lower().startswith(safe_title.lower()):
        cleaned = cleaned[len(safe_title):].strip(" -_:")

    if re.match(r'^0*\d{1,3}\s*-\s*0*\d{1,3}(?:v\d+)?$', cleaned, re.IGNORECASE):
        return None

    ep_prefix = re.match(
        r'^(?:S\d+E\d+(?:-E\d+)?(?:v\d+)?|(?:E|Ep|Episode)\s*0*\d+(?:v\d+)?|0*\d{1,3}(?:v\d+)?)\s*-\s*(.+)$',
        cleaned,
        re.IGNORECASE
    )

    if ep_prefix:
        ep_title = sanitize_filename(ep_prefix.group(1))
        if len(ep_title) >= 2 and not re.match(r'^(E|Ep|Episode|S\d+E\d+)\s*\d*$', ep_title, re.IGNORECASE):
            return ep_title

    return None


def extract_special_label(base_name, safe_title, fallback_subtitle=None):
    source_text = unwrap_legacy_name(base_name)

    cleaned = re.sub(r'\[.*?\]', '', source_text)
    cleaned = re.sub(r'\((?:19|20)\d{2}\)', '', cleaned)
    cleaned = cleaned.replace('*', ' ')
    cleaned = re.sub(r'\bS\d+E\d+(?:v\d+)?\b', '', cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r'\b(BD|1080p|720p|480p|HEVC|x265|x264|10bit|Dual-Audio|Dual Audio)\b', '', cleaned, flags=re.IGNORECASE)
    cleaned = " ".join(cleaned.split()).strip(" -*")

    if normalize_text(cleaned).replace(" ", "") == normalize_text(safe_title).replace(" ", ""):
        return None

    if cleaned.lower().startswith(safe_title.lower()):
        remainder = cleaned[len(safe_title):].strip(" -_:")
        if len(remainder) >= 3 and not re.match(r'^(E|Ep|Episode|OVA|OAD|SP)?\s*\d+$', remainder, re.IGNORECASE):
            return sanitize_filename(remainder)

    if fallback_subtitle and normalize_text(fallback_subtitle).replace(" ", "") != normalize_text(safe_title).replace(" ", ""):
        if fallback_subtitle.lower().startswith(safe_title.lower()):
            rem = fallback_subtitle[len(safe_title):].strip(" -_:")
            if len(rem) >= 3:
                return sanitize_filename(rem)
        return sanitize_filename(fallback_subtitle)

    if cleaned and not re.match(r'^(E|Ep|Episode|OVA|OAD|SP)?\s*\d+$', cleaned, re.IGNORECASE):
        return sanitize_filename(cleaned)

    return None


def folder_has_duplicate_episodes(dest_folder, season):
    if not os.path.isdir(dest_folder):
        return False
    seen = set()
    for existing in os.listdir(dest_folder):
        m = re.search(rf'\bS{season:02d}E0*(\d+)', existing, re.IGNORECASE)
        if m:
            ep = int(m.group(1))
            if ep in seen:
                return True
            seen.add(ep)
    return False


def get_next_available_episode(dest_folder, safe_title, season, ext, reserved_episodes, scan_folder=True):
    folder_key = dest_folder.lower()
    used = reserved_episodes.setdefault(folder_key, set())

    if scan_folder and os.path.exists(dest_folder):
        for existing in os.listdir(dest_folder):
            if " - ALT (" in existing:
                continue
            m = re.search(rf'S{season:02d}E0*(\d+)', existing, re.IGNORECASE)
            if m:
                used.add(int(m.group(1)))

    ep = 1
    while ep in used:
        ep += 1
    used.add(ep)
    return ep


def detect_season(file_name, folder_path):
    folder_match = re.search(r'\b(?:season|s)\s*0*(\d+)\b', folder_path.lower())
    if folder_match:
        return int(folder_match.group(1))

    combined = (file_name + " " + folder_path).lower()
    s_match = re.search(r'\b(?:season|s)\s*0*(\d+)\b', combined)
    if s_match:
        return int(s_match.group(1))
    if any(x in combined for x in ("2nd season", "ni gakki", "part 2", "k-on!!", "zoku sayonara")):
        return 2
    if any(x in combined for x in ("3rd season", "san gakki", "zan sayonara")):
        return 3
    return 1


def parse_episode_and_season(file_name, folder_path, forced_season=None):
    raw_base, _ = os.path.splitext(file_name)
    base_name = unwrap_legacy_name(raw_base)

    folder_season_match = re.search(r'\b(?:season|s)\s*0*(\d+)\b', folder_path.lower())
    folder_season = int(folder_season_match.group(1)) if folder_season_match else None

    range_match = re.search(r'\b0*(\d{1,3})\s*-\s*0*(\d{1,3})\b', base_name)
    if range_match:
        s_ep, e_ep = int(range_match.group(1)), int(range_match.group(2))
        if 0 < e_ep - s_ep <= 3:
            season = forced_season if forced_season is not None else (folder_season or detect_season(base_name, folder_path))
            return season, s_ep, e_ep

    s_e_match = re.search(r'\b(?:S|s)(\d+)(?:E|e)(\d+)(?:-[Ee](\d+))?(?:v\d+)?\b', base_name)
    if s_e_match:
        parsed_s = int(s_e_match.group(1))
        parsed_e = int(s_e_match.group(2))
        parsed_end = int(s_e_match.group(3)) if s_e_match.group(3) else None
        if parsed_end is not None and parsed_end <= parsed_e:
            parsed_end = None
        if forced_season is not None:
            return forced_season, parsed_e, parsed_end
        if folder_season is not None:
            return folder_season, parsed_e, parsed_end
        if parsed_s >= 10:
            return 0, None, None
        return parsed_s, parsed_e, parsed_end

    num_movie_match = re.search(r'(?:#|Movie[\s_-]*)0*(\d{1,3})\b', base_name, re.IGNORECASE)
    if num_movie_match:
        return (forced_season if forced_season is not None else 0), int(num_movie_match.group(1)), None

    season = forced_season if forced_season is not None else detect_season(base_name, folder_path)

    lead_bracket = re.match(r'^\[0*(\d{1,3})\]', base_name)
    if lead_bracket:
        return season, int(lead_bracket.group(1)), None

    cleaned = re.sub(r'\[.*?\]', '', base_name)
    cleaned = re.sub(r'\((?:19|20)\d{2}\)', '', cleaned)
    cleaned = cleaned.replace('_', ' ').strip()

    e_match = re.search(r'(?:^|\s|-|\d)(?:E|Ep|Episode|OVA|OAD|SP)\s*0*(\d{1,3})(?:v\d+)?\b', cleaned, re.IGNORECASE)
    if e_match:
        return season, int(e_match.group(1)), None

    dash_match = re.search(r'\s-\s*0*(\d{1,3})(?:v\d+|β|[a-zA-Z])?(?:\s|$|-|\()', cleaned)
    if dash_match:
        return season, int(dash_match.group(1)), None

    lead_num = re.match(r'^0*(\d{1,3})(?:\.\d+)?\s*-\s*', cleaned)
    if lead_num:
        return season, int(lead_num.group(1)), None

    trail_num = re.search(r'\s0*(\d{1,3})(?:v\d+)?(?:-Final)?$', cleaned, re.IGNORECASE)
    if trail_num:
        return season, int(trail_num.group(1)), None

    release_num = re.search(
        r'(?:^|\s)0*(\d{1,3})(?:v\d+)?\s+(?:\d{3,4}p|BD|BDRip|BluRay|WEB|WEB-DL|WEBRip|Hi10p|HEVC|x264|x265)\b',
        cleaned,
        re.IGNORECASE
    )
    if release_num:
        return season, int(release_num.group(1)), None

    return season, None, None


def is_special_item(file_name, rel_subpath, safe_title=""):
    raw_base, _ = os.path.splitext(file_name)
    base_name = unwrap_legacy_name(raw_base)
    special_pattern = (
        r'(?:^|\b|\d)(ova\d*|oav\d*|oad\d*|specials?|sp\d*|nced\d*|ncop\d*|openings?\d*|endings?\d*|extras?|bonus|shorts?|movie|remix|'
        r'consultation|missing\s*(?:link|footage)|featurettes?)\b'
    )

    stripped_base = base_name
    if safe_title:
        stripped_base = re.sub(re.escape(safe_title), '', stripped_base, flags=re.IGNORECASE).strip(" -_")

    in_season_00 = bool(re.search(r'(?:^|[\\/])season\s*0*0(?:$|[\\/])', rel_subpath, re.IGNORECASE))
    if in_season_00 or re.search(r'\bS00E\d+\b', base_name, re.IGNORECASE):
        return True

    if re.search(r'\bseason\s*0*[1-9]\b', rel_subpath, re.IGNORECASE) and not re.search(
        special_pattern,
        stripped_base,
        re.IGNORECASE
    ):
        return False

    core_name = re.sub(r'S\d+E\d+(?:v\d+)?\s*-.*$', '', stripped_base, flags=re.IGNORECASE)
    check_text = (core_name + " " + rel_subpath).lower()
    return bool(re.search(special_pattern, check_text))


def is_named_subfolder(parent_clean, sub_raw, sub_clean):
    if STRUCTURAL_SUBFOLDERS.match(sub_raw.strip()):
        return False
    if not sub_clean or STRUCTURAL_SUBFOLDERS.match(sub_clean):
        return False
    if sub_clean.lower() == parent_clean.lower():
        return False
    if sub_clean.rstrip('!').lower() == parent_clean.rstrip('!').lower():
        return False
    return True


def discover_series_units(anime_root, cache):
    units = list()
    all_entries = os.listdir(anime_root)
    all_top_folders = [
        d for d in all_entries
        if not d.startswith(('.', '_')) and os.path.isdir(os.path.join(anime_root, d))
    ]

    # Loose video/subtitle files directly inside ANIME_DIR
    for fname in all_entries:
        fpath = os.path.join(anime_root, fname)
        if not os.path.isfile(fpath):
            continue
        stem, ext = os.path.splitext(fname)
        if ext.lower() not in VALID_EXTS:
            continue
        cleaned_file = clean_anime_name(unwrap_legacy_name(stem))
        meta, made_api_call = fetch_anime_info(cleaned_file, cache, need_relations=True)
        if made_api_call:
            save_cache(cache)
            time.sleep(0.7)
        meta = resolve_series_hierarchy(meta, cleaned_file, cache)
        units.append({
            'path': fpath,
            'is_single_file': True,
            'search_name': cleaned_file,
            'meta': meta,
            'exclude_dirs': set(),
            'forced_seasons': dict()
        })

    # Pre-warm cache for all top-level folders so relation matching sees the entire library
    for entry in all_top_folders:
        entry_path = os.path.join(anime_root, entry)
        parent_clean = clean_anime_name(entry)
        _, made_api_call = fetch_anime_info(parent_clean, cache, need_relations=True, folder_path=entry_path)
        if made_api_call:
            save_cache(cache)
            time.sleep(0.7)

    for entry in all_top_folders:
        entry_path = os.path.join(anime_root, entry)
        parent_clean = clean_anime_name(entry)

        parent_meta, made_api_call = fetch_anime_info(parent_clean, cache, need_relations=True, folder_path=entry_path)
        if made_api_call:
            save_cache(cache)
            time.sleep(0.7)

        resolved_meta = resolve_series_hierarchy(parent_meta, parent_clean, cache)
        if resolved_meta.get("title") != parent_meta.get("title") or resolved_meta.get("force_season") is not None:
            units.append({
                'path': entry_path,
                'search_name': parent_clean,
                'meta': resolved_meta,
                'exclude_dirs': set(),
                'forced_seasons': dict()
            })
            continue

        matched_parent = find_parent_from_cache(parent_clean, parent_meta, all_top_folders, cache)
        if matched_parent:
            units.append({
                'path': entry_path,
                'search_name': parent_clean,
                'meta': matched_parent,
                'exclude_dirs': set(),
                'forced_seasons': dict()
            })
            continue

        subdirs = [d for d in os.listdir(entry_path) if os.path.isdir(os.path.join(entry_path, d))]
        named_subdirs = [d for d in subdirs if is_named_subfolder(parent_clean, d, clean_anime_name(d))]

        spinoff_dirs = list()
        forced_subfolder_seasons = dict()

        for sub in named_subdirs:
            sub_clean = clean_anime_name(sub)
            rel_match = match_subfolder_to_parent_relation(sub_clean, parent_clean, resolved_meta)
            if rel_match:
                if rel_match.get("season") != 1:
                    forced_subfolder_seasons.update({os.path.join(entry_path, sub): rel_match.get("season")})
            else:
                spinoff_dirs.append(sub)
                units.append({
                    'path': os.path.join(entry_path, sub),
                    'search_name': sub_clean,
                    'meta': None,
                    'exclude_dirs': set(),
                    'forced_seasons': dict()
                })

        if len(spinoff_dirs) < len(subdirs) or any(os.path.isfile(os.path.join(entry_path, f)) for f in os.listdir(entry_path)):
            units.append({
                'path': entry_path,
                'search_name': parent_clean,
                'meta': resolved_meta,
                'exclude_dirs': {os.path.join(entry_path, sub) for sub in spinoff_dirs},
                'forced_seasons': forced_subfolder_seasons
            })

    return units


def clean_empty_folders(path):
    for root, dirs, files in os.walk(path, topdown=False):
        for dirname in dirs:
            dir_to_check = os.path.join(root, dirname)
            try:
                if not os.listdir(dir_to_check):
                    os.rmdir(dir_to_check)
                    print(f"[CLEAN] Removed empty folder: {os.path.relpath(dir_to_check, ANIME_DIR)}")
            except Exception:
                pass


def count_video_files(unit_path, exclude_dirs, safe_title=""):
    if os.path.isfile(unit_path):
        return 1
    count = 0
    for root, dirs, files in os.walk(unit_path):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in exclude_dirs]
        rel_subpath = os.path.relpath(root, unit_path)
        if rel_subpath == ".":
            rel_subpath = ""
        for f in files:
            _, ext = os.path.splitext(f)
            ext = ext.lower()
            if ext in VALID_EXTS and ext not in SUBTITLE_EXTS:
                if not is_special_item(f, rel_subpath, safe_title):
                    count += 1
    return count


def iter_unit_files(unit):
    unit_path = unit.get('path')
    if unit.get('is_single_file'):
        yield os.path.dirname(unit_path), [os.path.basename(unit_path)], ""
        return

    exclude_dirs = unit.get('exclude_dirs', set())
    for root, dirs, files in os.walk(unit_path):
        dirs[:] = [d for d in dirs if os.path.join(root, d) not in exclude_dirs]
        rel_subpath = os.path.relpath(root, unit_path)
        if rel_subpath == ".":
            rel_subpath = ""
        yield root, files, rel_subpath


def main():
    if not os.path.exists(ANIME_DIR):
        print("[ERROR] Path does not exist!")
        return

    cache = load_cache()
    change_queue = list()
    planned_targets = set()
    reserved_episodes = dict()
    movie_ep_by_base = dict()
    print("=== Step 1: Gathering files and checking database relations ===")

    series_units = discover_series_units(ANIME_DIR, cache)

    for unit in series_units:
        cleaned_name = unit.get('search_name')
        anime_meta = unit.get('meta')
        unit_path = unit.get('path')

        if anime_meta is None:
            anime_meta, made_api_call = fetch_anime_info(cleaned_name, cache, need_relations=True, folder_path=unit_path)
            if made_api_call:
                save_cache(cache)
                time.sleep(0.7)
            anime_meta = resolve_series_hierarchy(anime_meta, cleaned_name, cache)

        safe_title = sanitize_filename(anime_meta.get('title', cleaned_name))
        special_subtitle = anime_meta.get('special_subtitle')
        exclude_dirs = unit.get('exclude_dirs', set())
        forced_seasons = unit.get('forced_seasons', dict())
        unit_forced_season = anime_meta.get('force_season')
        keep_existing_seasons = anime_meta.get('keep_existing_seasons', False)
        abs_offset = anime_meta.get('abs_offset', 0)

        is_movie_type = anime_meta.get('type') == 'Movie'
        series_base, _ = parse_numbered_movie_series(safe_title) if is_movie_type else (None, None)
        video_count = count_video_files(unit_path, exclude_dirs, safe_title) if is_movie_type else 0

        if is_movie_type and series_base:
            clean_series = sanitize_filename(series_base)
            target_root_folder = os.path.join(ANIME_DIR, clean_series)
        else:
            target_root_folder = os.path.join(ANIME_DIR, safe_title)

        for root, files, rel_subpath in iter_unit_files(unit):
            in_existing_season = bool(re.search(r'(?:^|[\\/])season\s*0*\d+(?:$|[\\/])', rel_subpath, re.IGNORECASE))
            forced_season = unit_forced_season
            if keep_existing_seasons and in_existing_season:
                forced_season = None

            for f_path, f_season in forced_seasons.items():
                if root == f_path or root.startswith(f_path + os.sep):
                    forced_season = f_season
                    break

            def file_sort_key(fn):
                stem, fext = os.path.splitext(fn)
                uw = unwrap_legacy_name(stem).strip().lower()
                is_sub = 1 if fext.lower() in SUBTITLE_EXTS else 0
                has_full_canonical = 0 if re.match(rf'^{re.escape(safe_title.lower())}\s-\ss\d+e\d+(?:-e\d+)?\s-\s.+$', uw) else 1
                is_already_canonical = 0 if uw.startswith(f"{safe_title.lower()} - s") else 1
                is_exact_movie = 0 if (is_movie_type and uw == safe_title.lower()) else 1
                has_explicit_ep = 0 if re.search(r'\bS\d+E\d+\b', uw, re.IGNORECASE) else 1
                is_alt = 1 if " - ALT (" in fn else 0
                return (is_sub, has_full_canonical, is_already_canonical, is_exact_movie, has_explicit_ep, is_alt, fn.lower())

            sorted_files = sorted(files, key=file_sort_key)

            for file in sorted_files:
                file_path = os.path.join(root, file)
                file_name = os.path.basename(file_path)
                raw_base, ext = os.path.splitext(file_name)
                ext = ext.lower()

                if ext not in VALID_EXTS:
                    continue

                unwrapped_base = unwrap_legacy_name(raw_base)

                spinoff_override = detect_standalone_spinoff_from_file(unwrapped_base, anime_meta, cache)
                active_title = sanitize_filename(spinoff_override["title"]) if spinoff_override else safe_title
                active_root = os.path.join(ANIME_DIR, active_title) if spinoff_override else target_root_folder
                active_is_movie = (spinoff_override.get("type") == "Movie") if spinoff_override else is_movie_type

                season = 1

                if active_is_movie and series_base and not spinoff_override:
                    clean_series = sanitize_filename(series_base)
                    season = 1
                    _, part_num, _ = parse_episode_and_season(unwrapped_base + ext, rel_subpath, forced_season=1)
                    dest_folder = os.path.join(active_root, "Season 01")
                    used_eps = reserved_episodes.setdefault(dest_folder.lower(), set())
                    if part_num is None or part_num in used_eps:
                        part_num = get_next_available_episode(dest_folder, clean_series, 1, ext, reserved_episodes)
                    else:
                        used_eps.add(part_num)
                    dest_file_name = f"{clean_series} - S01E{part_num:02d}{ext}"

                elif active_is_movie:
                    parsed_s, ep_num, _ = parse_episode_and_season(unwrapped_base + ext, rel_subpath)
                    if (
                        video_count > 1
                        and parsed_s >= 1
                        and ep_num is not None
                        and not is_special_item(unwrapped_base + ext, rel_subpath, active_title)
                    ):
                        season = 1
                        dest_folder = os.path.join(active_root, "Season 01")
                        used_eps = reserved_episodes.setdefault(dest_folder.lower(), set())
                        if ep_num in used_eps:
                            ep_num = get_next_available_episode(dest_folder, active_title, 1, ext, reserved_episodes)
                        else:
                            used_eps.add(ep_num)
                        ep_title = extract_episode_title(unwrapped_base, active_title)
                        dest_file_name = (
                            f"{active_title} - S01E{ep_num:02d} - {ep_title}{ext}"
                            if ep_title else f"{active_title} - S01E{ep_num:02d}{ext}"
                        )
                    elif not MOVIES_AS_TV_SPECIALS:
                        year = anime_meta.get("year")
                        movie_folder_name = f"{active_title} ({year})" if year else active_title
                        dest_folder = os.path.join(ANIME_DIR, movie_folder_name)
                        dest_file_name = f"{movie_folder_name}{ext}"
                    else:
                        season = 0
                        dest_folder = os.path.join(active_root, "Season 00")
                        video_key = (dest_folder.lower(), unwrapped_base.lower())
                        s00_has_dupes = folder_has_duplicate_episodes(dest_folder, 0)
                        already_in_s00 = (
                            not s00_has_dupes
                            and rel_subpath.lower() == "season 00"
                            and file_name.lower().startswith(f"{active_title.lower()} - s00e")
                        )
                        if already_in_s00:
                            ep_m = re.search(r'\bS00E0*(\d+)\b', file_name, re.IGNORECASE)
                            if ep_m:
                                ep_num = int(ep_m.group(1))
                                reserved_episodes.setdefault(dest_folder.lower(), set()).add(ep_num)
                                if ext not in SUBTITLE_EXTS:
                                    movie_ep_by_base[video_key] = ep_num
                                dest_file_name = file_name
                            else:
                                ep_num = get_next_available_episode(dest_folder, active_title, 0, ext, reserved_episodes)
                                label = extract_special_label(unwrapped_base, active_title, special_subtitle)
                                dest_file_name = (
                                    f"{active_title} - S00E{ep_num:02d} - {label}{ext}"
                                    if label else f"{active_title} - S00E{ep_num:02d}{ext}"
                                )
                        else:
                            if ext in SUBTITLE_EXTS and video_key in movie_ep_by_base:
                                ep_num = movie_ep_by_base[video_key]
                            else:
                                ep_num = get_next_available_episode(
                                    dest_folder, active_title, 0, ext, reserved_episodes, scan_folder=not s00_has_dupes
                                )
                                if ext not in SUBTITLE_EXTS:
                                    movie_ep_by_base[video_key] = ep_num

                            label = extract_special_label(unwrapped_base, active_title, special_subtitle)
                            dest_file_name = (
                                f"{active_title} - S00E{ep_num:02d} - {label}{ext}"
                                if label else f"{active_title} - S00E{ep_num:02d}{ext}"
                            )

                else:
                    eff_forced_season = None if spinoff_override else forced_season
                    season, episode, end_episode = parse_episode_and_season(
                        unwrapped_base + ext, rel_subpath, forced_season=eff_forced_season
                    )

                    if not spinoff_override and (eff_forced_season == 0 or is_special_item(unwrapped_base + ext, rel_subpath, active_title)):
                        season = 0
                    else:
                        if season == 0:
                            season = 1
                        if not spinoff_override and abs_offset and not (keep_existing_seasons and in_existing_season):
                            season, episode = map_franchise_episode(season, episode, abs_offset)

                    dest_folder = os.path.join(active_root, f"Season {season:02d}")
                    folder_key = dest_folder.lower()
                    used_eps = reserved_episodes.setdefault(folder_key, set())
                    video_key = (folder_key, unwrapped_base.lower())

                    s00_has_dupes = season == 0 and folder_has_duplicate_episodes(dest_folder, 0)
                    already_in_s00 = (
                        season == 0
                        and not s00_has_dupes
                        and rel_subpath.lower() == "season 00"
                        and file_name.lower().startswith(f"{active_title.lower()} - s00e")
                    )

                    canonical_ep = None
                    canonical_label = None
                    if season == 0 and not spinoff_override:
                        canonical_ep, canonical_label = canonical_special_number(
                            active_title, [unwrapped_base, special_subtitle], episode
                        )
                        if canonical_ep is not None:
                            episode = canonical_ep
                            already_in_s00 = False

                    if already_in_s00:
                        ep_m = re.search(r'\bS00E0*(\d+)\b', file_name, re.IGNORECASE)
                        if ep_m and int(ep_m.group(1)) > 0:
                            used_eps.add(int(ep_m.group(1)))
                        dest_file_name = file_name
                    else:
                        if ext in SUBTITLE_EXTS and video_key in movie_ep_by_base:
                            episode = movie_ep_by_base[video_key]
                        elif season == 0 and canonical_ep is None and (
                            eff_forced_season == 0
                            or (eff_forced_season is None and is_special_item(unwrapped_base + ext, rel_subpath, active_title))
                            or s00_has_dupes
                            or episode is None or episode == 0 or episode == 99 or episode in used_eps
                        ):
                            episode = get_next_available_episode(
                                dest_folder, active_title, season, ext, reserved_episodes, scan_folder=not s00_has_dupes
                            )
                        elif episode is not None and ext not in SUBTITLE_EXTS:
                            used_eps.add(episode)
                            if end_episode:
                                for ep_i in range(episode, end_episode + 1):
                                    used_eps.add(ep_i)

                        if episode is not None and ext not in SUBTITLE_EXTS:
                            movie_ep_by_base[video_key] = episode

                        if episode is not None:
                            ep_tag = f"S{season:02d}E{episode:02d}-E{end_episode:02d}" if end_episode else f"S{season:02d}E{episode:02d}"
                            if season == 0:
                                label = canonical_label or extract_special_label(unwrapped_base, active_title, special_subtitle)
                            else:
                                label = extract_episode_title(unwrapped_base, active_title)

                            dest_file_name = (
                                f"{active_title} - {ep_tag} - {label}{ext}"
                                if label else f"{active_title} - {ep_tag}{ext}"
                            )
                        else:
                            cleaned_unwrapped = sanitize_filename(clean_anime_name(unwrapped_base))
                            if normalize_text(cleaned_unwrapped) == normalize_text(active_title):
                                cleaned_unwrapped = ""
                            elif cleaned_unwrapped.lower().startswith(active_title.lower()):
                                cleaned_unwrapped = cleaned_unwrapped[len(active_title):].strip(" -_:")
                            elif active_title.lower().endswith(cleaned_unwrapped.lower()):
                                cleaned_unwrapped = ""

                            single_ep = get_next_available_episode(dest_folder, active_title, season, ext, reserved_episodes)
                            if ext not in SUBTITLE_EXTS:
                                movie_ep_by_base[video_key] = single_ep

                            if cleaned_unwrapped:
                                dest_file_name = f"{active_title} - S{season:02d}E{single_ep:02d} - {cleaned_unwrapped}{ext}"
                            else:
                                dest_file_name = f"{active_title} - S{season:02d}E{single_ep:02d}{ext}"

                dest_path = os.path.join(dest_folder, dest_file_name)

                if dest_path.lower() in planned_targets:
                    alt_base, alt_ext = os.path.splitext(dest_file_name)
                    alt_idx = 2
                    dest_file_name = f"{alt_base} - ALT ({unwrapped_base}){alt_ext}"
                    dest_path = os.path.join(dest_folder, dest_file_name)
                    while dest_path.lower() in planned_targets:
                        dest_file_name = f"{alt_base} - ALT {alt_idx} ({unwrapped_base}){alt_ext}"
                        dest_path = os.path.join(dest_folder, dest_file_name)
                        alt_idx += 1

                planned_targets.add(dest_path.lower())

                if file_path.lower() != dest_path.lower():
                    change_queue.append({
                        'original': file_path,
                        'dest_folder': dest_folder,
                        'dest_path': dest_path,
                        'display_name': os.path.relpath(file_path, ANIME_DIR),
                        'target_name': os.path.relpath(dest_path, ANIME_DIR)
                    })

    if not change_queue:
        print("\n[OK] Your folders are already fully updated and aligned to Plex standards! Nothing to change.")
        return

    print(f"\n[WRITE] Writing plan blueprint to: {PREVIEW_FILE}")
    with open(PREVIEW_FILE, 'w', encoding='utf-8') as f:
        f.write("========================================================================\n")
        f.write("                     PLEX ANIME RENAMING PREVIEW                        \n")
        f.write("========================================================================\n")
        f.write("Review the plan below. If accurate, type 'yes' in the console window.\n\n")

        for item in change_queue:
            f.write(f"FROM: {item.get('display_name')}\n")
            f.write(f"TO:   {item.get('target_name')}\n")
            f.write("-" * 80 + "\n")

    print("\n==========================================================")
    print("[READY] PREVIEW GENERATED SUCCESSFULLY!")
    print(f"Please open the file: {PREVIEW_FILE}")
    print("Review the proposed changes inside it carefully.")
    print("==========================================================\n")

    user_choice = input("Are you satisfied with this layout? Type 'yes' to apply changes: ").strip().lower()

    if user_choice == 'yes':
        print("\n[SAVE] Saving undo blueprint to undo_log.json...")
        undo_file = os.path.join(APP_DIR, "undo_log.json")
        undo_records = list()

        print("[RUN] Executing file alignment structures...")
        success_count = 0
        staged_moves = list()

        for idx, item in enumerate(change_queue):
            try:
                os.makedirs(item.get('dest_folder'), exist_ok=True)
                temp_path = f"{item.get('dest_path')}.tmp_move_{idx}"
                os.rename(item.get('original'), temp_path)
                staged_moves.append((temp_path, item))
            except Exception as e:
                print(f"[ERROR] Error staging {os.path.basename(item.get('original'))}: {e}")

        for temp_path, item in staged_moves:
            try:
                os.rename(temp_path, item.get('dest_path'))
                undo_records.append({
                    'moved_to': item.get('dest_path'),
                    'original': item.get('original')
                })
                success_count += 1
            except Exception as e:
                print(f"[ERROR] Error finalizing {os.path.basename(item.get('original'))}: {e}")

        with open(undo_file, 'w', encoding='utf-8') as uf:
            json.dump(undo_records, uf, indent=4, ensure_ascii=False)

        print(f"\n[DONE] Adjusted {success_count} files into clean Plex patterns.")
        print(f"[SAFE] Undo log saved at: {undo_file}")

        print("\n[CLEAN] Scanning for empty legacy folders to clean up...")
        clean_empty_folders(ANIME_DIR)

        try:
            os.remove(PREVIEW_FILE)
        except Exception:
            pass
        print("\n[OK] All operations completed successfully!")


if __name__ == "__main__":
    main()
