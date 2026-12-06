"""
gu_github_pusher.py  —  The Dark Tides GitHub Push Tool  (PyQt6)
"""

import sys, os, re, json, base64, threading, time, traceback, faulthandler, subprocess, zlib, struct
import urllib.request, urllib.error, urllib.parse
from pathlib import Path

# ── Crash-Logger ──────────────────────────────────────────────────────────────
# Ohne diesen Block schluckt PyQt6 viele Fehler in Slots stillschweigend und
# schließt das Fenster, sobald eine unbehandelte Exception (oder ein C-Segfault
# in Qt) auftritt. Wir schreiben:
#   * Python-Tracebacks via sys.excepthook → stderr + pusher_crash.log
#   * C-Level-Crashes via faulthandler     → pusher_faulthandler.log
# So ist beim nächsten "stillen" Crash sofort sichtbar woran es lag.
_CRASH_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "pusher_crash.log",
)
_FAULT_LOG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "pusher_faulthandler.log",
)
try:
    _fault_fp = open(_FAULT_LOG, "w", encoding="utf-8")
    faulthandler.enable(file=_fault_fp, all_threads=True)
except Exception:
    pass

def _crash_excepthook(exc_type, exc_value, exc_tb):
    msg = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    sys.__stderr__.write("\n=== UNHANDLED EXCEPTION ===\n" + msg + "\n")
    sys.__stderr__.flush()
    try:
        with open(_CRASH_LOG, "a", encoding="utf-8") as fp:
            fp.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n{msg}\n")
    except Exception:
        pass

sys.excepthook = _crash_excepthook

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QScrollArea, QFrame, QLabel, QLineEdit, QTextEdit, QPushButton,
    QCheckBox, QRadioButton, QFileDialog, QStackedWidget, QPlainTextEdit,
    QProgressBar, QComboBox, QSizePolicy, QMessageBox, QSpacerItem,
    QStyle, QInputDialog
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QSize
from PyQt6.QtGui import QFont, QCursor, QIcon

# ── Config ─────────────────────────────────────────────────────────────────────
OWNER  = "ZazaJr24"
REPO   = "Game-Files-UpdateR"
BRANCH = "main"
TOKEN  = os.environ.get("GITHUB_TOKEN", "")

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

MANIFESTS_DIR = os.path.join(BASE, "Manifests")
ICONS_DIR     = os.path.join(BASE, "Icons")
ASSETS_DIR    = os.path.join(BASE, "assets")  # local mirror of ui/assets/<Game>/{capsule,header,logo}.{png,jpg,...}
CMDS_LOCAL    = os.path.join(BASE, "cmds.json")

# ── Hubcap Manifest API ─────────────────────────────────────────────────────────
# Pull manifests + lua (depot keys) for a Steam app id straight from
# hubcapmanifest.com and lay them out in our manifest-folder format, so a game
# can be added / updated with one click instead of hand-picking a folder.
# The API key is NEVER hard-coded here (this file holds a GitHub token and may be
# shared) — it lives in a local secrets file / env var, see load_hubcap_key().
sys.path.insert(0, os.path.join(BASE, "tools"))
try:
    import hubcap as _hubcap
    _hubcap_import_error = ""
except Exception as _e:           # pragma: no cover - import guard
    _hubcap = None
    _hubcap_import_error = str(_e)

HUBCAP_DIR = os.path.join(BASE, "HubcapManifests")
_HUBCAP_SECRETS = os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"),
    "TheDarkTides", "pusher_secrets.json")

def load_hubcap_key():
    """Hubcap API key from env first, then the local secrets file."""
    k = os.environ.get("HUBCAP_API_KEY", "").strip()
    if k:
        return k
    try:
        with open(_HUBCAP_SECRETS, encoding="utf-8") as f:
            return str(json.load(f).get("hubcap_api_key", "")).strip()
    except Exception:
        return ""

def save_hubcap_key(key):
    data = {}
    try:
        with open(_HUBCAP_SECRETS, encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        data = {}
    data["hubcap_api_key"] = str(key or "").strip()
    try:
        os.makedirs(os.path.dirname(_HUBCAP_SECRETS), exist_ok=True)
        with open(_HUBCAP_SECRETS, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

ICON_PACK_TARGETS = {
    "Standard Pack": "Icons",
    "2K Pack": "Icons_2k",
    "4K Pack": "Icons_4k",
    "Original Pack": "Icons_original",
}

# Per-game game-page artwork stored under assets/<Folder>/<kind>.<ext>
# - capsule = Main Page Icon (the 600×900 portrait shown on the home grid + game detail sidebar)
# - header  = Download Page Icon (the wide banner shown above the download button)
# - logo    = Transparent logo overlaid on the header on the download page
# - icon    = Legacy alias for capsule
ASSET_KINDS = ("capsule", "header", "logo", "icon")
ASSET_KIND_ALIASES = {
    "capsule": "capsule",
    "cover": "capsule",
    "poster": "capsule",
    "portrait": "capsule",
    "main": "capsule",
    "icon": "icon",
    "header": "header",
    "banner": "header",
    "hero": "header",
    "wide": "header",
    "logo": "logo",
}
ASSET_EXTS  = (".png", ".webp", ".jpg", ".jpeg")

def _asset_kind_from_stem(stem):
    return ASSET_KIND_ALIASES.get(str(stem or "").strip().lower())

def _normalize_asset_key(name):
    return re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()

def _safe_asset_basename(name):
    s = (name or "").strip()
    # Must match the launcher's nameToRepoFile(): remove punctuation like
    # LEGO®/Batman™ markers, keep letters/numbers/space/_/-, collapse spaces.
    s = s.replace(":", "").replace("'", "").replace("’", "").replace("`", "")
    s = re.sub(r"[^A-Za-z0-9 _-]", "", s)
    s = re.sub(r"\s+", "_", s).strip("_ ")
    s = re.sub(r"_+", "_", s)
    return s or "game"

def _asset_folder_candidates(name):
    raw = (name or "").strip()
    safe = _safe_asset_basename(raw)
    key = _normalize_asset_key(raw)
    aliases = []
    if key == "anno 117 pax romana":
        aliases.append("Anno_117_Pax_Romana")
    if key.startswith("dead space"):
        aliases.append("Dead_Space")
    if "borderlands 4" in key:
        aliases.append("Borderlands_4")
    if "madden nfl 26" in key:
        aliases.extend(["EA_SPORTS_Madden_NFL_26", "Madden_NFL_26"])
    if key == "f1 25" or key.startswith("f1 25 "):
        aliases.append("F1_25")
    if key == "pragmata":
        aliases.extend(["PRAGMATA", "Pragmata"])
    if "sonic x shadow generations" in key:
        aliases.extend(["SONIC_X_SHADOW_GENERATIONS", "Sonic_X_Shadow_Generations"])
    if "crimson desert" in key:
        aliases.append("Crimson_Desert")
    if "lego batman" in key and "legacy of the dark knight" in key:
        aliases.append("LEGO_Batman_Legacy_of_the_Dark_Knight")
    candidates = [
        *aliases,
        safe,
        raw.replace(" ", "_"),
        key.replace(" ", "_"),
    ]
    out = []
    for cand in candidates:
        cand = (cand or "").strip().strip("/\\")
        if cand and cand not in out:
            out.append(cand)
    return out

def _asset_folder_name(name):
    candidates = _asset_folder_candidates(name)
    if os.path.isdir(ASSETS_DIR):
        for folder in os.listdir(ASSETS_DIR):
            if any(folder.lower() == cand.lower() for cand in candidates):
                return folder
    return candidates[0] if candidates else "game"

def _repo_icon_name(game_name, source_name):
    ext = Path(source_name or "").suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    return f"{_safe_asset_basename(game_name)}{ext}"

GAME_NAME_ALIASES = {
    "dead space 2023": "Dead Space",
}

STEAM_APP_ID_OVERRIDES = {
    "007 first light": "3768760",
    "anno 117 pax romana": "3274580",
    "dead space": "1693980",
    "dead space 2023": "1693980",
    "ea sports madden nfl 26": "3230400",
    "madden nfl 26": "3230400",
}

STEAM_POSTER_OVERRIDES_BY_APP = {
    "3230400": "https://cdn2.steamgriddb.com/grid/02440e5170f71d792397576ad0682744.png",
}

def _canonical_game_name(name):
    raw = str(name or "").strip()
    return GAME_NAME_ALIASES.get(_normalize_asset_key(raw), raw)

def _steam_appid_override_for_name(name):
    return STEAM_APP_ID_OVERRIDES.get(_normalize_asset_key(_canonical_game_name(name)), "")

def _steam_library_image(appid):
    appid = str(appid or "").strip()
    if appid in STEAM_POSTER_OVERRIDES_BY_APP:
        return STEAM_POSTER_OVERRIDES_BY_APP[appid]
    return f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/library_600x900.jpg" if appid.isdigit() else ""

def _game_added_at_ms(game):
    raw = (game or {}).get("addedAt", None)
    if raw in (None, ""):
        raw = (game or {}).get("added_at", None)
    if raw in (None, ""):
        return 0
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    return int(n * 1000) if n < 1_000_000_000_000 else int(n)

def _game_alpha_key(game):
    return re.sub(r"[^a-z0-9]+", " ", _canonical_game_name((game or {}).get("name", "")).lower()).strip()

def _game_dedupe_key(game):
    appid = str((game or {}).get("appid") or (game or {}).get("steam_appid") or "").strip()
    if not appid:
        appid = _steam_appid_override_for_name((game or {}).get("name", ""))
    if appid.isdigit():
        return f"app:{appid}"
    name = _game_alpha_key(game)
    name = re.sub(r"\b(manifest|manifests|keys|key)\b", " ", name)
    name = re.sub(r"\b(deluxe|ultimate|premium|standard|edition|remaster|remastered)\b", " ", name)
    name = re.sub(r"\b20\d{2}\b", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return f"name:{name}" if name else ""

def _game_quality_score(game):
    name = str((game or {}).get("name", ""))
    score = 0.0
    if str((game or {}).get("appid") or "").strip().isdigit():
        score += 12
    if str((game or {}).get("url") or "").strip().lower() != "coming_soon":
        score += 5
    if str((game or {}).get("image") or "").strip():
        score += 3
    if not re.search(r"\b20\d{2}\b", name):
        score += 2
    if not re.search(r"\b(manifest|manifests|keys)\b", name, re.I):
        score += 2
    score += max(0, 80 - len(_game_alpha_key(game))) / 100
    return score

def _merge_game_rows(primary, secondary):
    merged = dict(secondary or {})
    merged.update(dict(primary or {}))
    for key in ("appid", "url", "image", "size", "build_id", "addedAt"):
        if merged.get(key) in (None, "") and (secondary or {}).get(key) not in (None, ""):
            merged[key] = (secondary or {}).get(key)
    if merged.get("url") != "coming_soon":
        merged.pop("coming_soon", None)
    return merged

def _dedupe_games_for_launcher(games):
    by_key = {}
    for row in (games or []):
        if not str((row or {}).get("name", "")).strip():
            continue
        game = dict(row)
        key = _game_dedupe_key(game)
        if not key:
            continue
        current = by_key.get(key)
        if current is None:
            by_key[key] = game
            continue
        primary, secondary = (game, current) if _game_quality_score(game) > _game_quality_score(current) else (current, game)
        by_key[key] = _merge_game_rows(primary, secondary)
    return list(by_key.values())

def _sort_games_for_launcher(games):
    rows = _dedupe_games_for_launcher(games)
    rows.sort(key=_game_alpha_key)
    return rows

def _first_appid_from_cmd_entry(entry):
    if not isinstance(entry, dict):
        return ""
    for depot in entry.get("depots") or []:
        appid = str((depot or {}).get("app", "")).strip()
        if appid.isdigit():
            return appid
    for build in entry.get("builds") or []:
        for depot in (build or {}).get("depots") or []:
            appid = str((depot or {}).get("app", "")).strip()
            if appid.isdigit():
                return appid
    appid = str(entry.get("appid") or entry.get("steam_appid") or "").strip()
    return appid if appid.isdigit() else ""

# ══════════════════════════════════════════════════════════════════════════════
# Business Logic
# ══════════════════════════════════════════════════════════════════════════════
def parse_manifest_filename(fname):
    m = re.match(r'^(\d+)_(\d+)\.manifest$', fname)
    if m: return {"depot": m.group(1), "manifest": m.group(2), "mf": fname}
    return None

def parse_key_filename(fname):
    m = re.match(r'^(\d+)\.key$', fname)
    if m: return {"app": m.group(1), "key_file": fname}
    return None

def _is_bundle_metadata_file(fname, *, include_lua=False):
    lower = os.path.basename(str(fname or "")).lower()
    if lower == "_meta.json":
        return False
    if lower in ("build_id.txt", "buildid.txt"):
        return True
    if lower.endswith((".manifest", ".key", ".acf", ".json")):
        return True
    if include_lua and lower.endswith((".lua", ".st")):
        return True
    return False

def _read_csf_script(path):
    """Read CSF-style .lua or compressed .st metadata.

    The old CSF downloader stored depot info as addappid(...) and
    setManifestid(...) calls. We only use this locally for metadata; the
    launcher still downloads from explicit .manifest files.
    """
    suffix = Path(path).suffix.lower()
    if suffix == ".lua":
        return Path(path).read_text(encoding="utf-8", errors="replace")
    if suffix == ".st":
        raw = Path(path).read_bytes()
        if len(raw) < 12:
            return ""
        xorkey, size, _verify = struct.unpack("III", raw[:12])
        xorkey = (xorkey ^ 0xFFFEA4C8) & 0xFF
        data = bytearray(raw[12:12 + size])
        for i in range(len(data)):
            data[i] ^= xorkey
        return zlib.decompress(data)[512:].decode("utf-8", errors="replace")
    return ""

def parse_csf_lua_content(content):
    addappid = re.compile(r'addappid\(\s*(\d+)\s*(?:,\s*\d+\s*,\s*"([0-9a-fA-F]{64})"\s*)?\)')
    setmanifest = re.compile(r'setManifestid\(\s*(\d+)\s*,\s*"(\d+)"\s*(?:,\s*\d+\s*)?\)')
    appids = []
    keys = {}
    manifests = {}
    for m in addappid.finditer(content or ""):
        depot = m.group(1)
        appids.append(depot)
        if m.group(2):
            keys[depot] = m.group(2).lower()
    for m in setmanifest.finditer(content or ""):
        manifests[m.group(1)] = m.group(2)
    return {
        "appid": appids[0] if appids else "",
        "appids": appids,
        "keys": keys,
        "manifests": manifests,
    }

def csf_lua_metadata_from_folder(folder_path):
    combined = {"appid": "", "appids": [], "keys": {}, "manifests": {}}
    try:
        names = sorted(os.listdir(folder_path))
    except Exception:
        return combined
    for fname in names:
        if not fname.lower().endswith((".lua", ".st")):
            continue
        path = os.path.join(folder_path, fname)
        try:
            parsed = parse_csf_lua_content(_read_csf_script(path))
        except Exception:
            continue
        if parsed.get("appid") and not combined["appid"]:
            combined["appid"] = parsed["appid"]
        for appid in parsed.get("appids") or []:
            if appid not in combined["appids"]:
                combined["appids"].append(appid)
        combined["keys"].update(parsed.get("keys") or {})
        combined["manifests"].update(parsed.get("manifests") or {})
    return combined

def _manifest_pairs_match(depots, depot_manifest_map):
    if not depot_manifest_map:
        return False
    for d in depots or []:
        depot = str(d.get("depot", "")).strip()
        manifest = str(d.get("manifest", "")).strip()
        if depot and manifest and str(depot_manifest_map.get(depot, "")).strip() != manifest:
            return False
    return True

def _depot_map_from_record(record):
    raw = record.get("depots") or record.get("manifests") or {}
    out = {}
    if isinstance(raw, dict):
        for depot, manifest in raw.items():
            if isinstance(manifest, dict):
                manifest = manifest.get("manifest") or manifest.get("manifest_id") or manifest.get("gid")
            if depot and manifest:
                out[str(depot)] = str(manifest)
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            depot = item.get("depot") or item.get("depot_id") or item.get("id")
            manifest = item.get("manifest") or item.get("manifest_id") or item.get("gid")
            if depot and manifest:
                out[str(depot)] = str(manifest)
    return out

def _iter_buildid_records(raw):
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(raw, dict):
        return
    if raw.get("build_id") or raw.get("buildid"):
        yield raw
    for key in ("builds", "entries", "mappings"):
        items = raw.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    yield item
    for key, value in raw.items():
        if isinstance(value, dict):
            record = dict(value)
            if str(key).isdigit() and not (record.get("build_id") or record.get("buildid")):
                record["build_id"] = str(key)
            yield record

def _buildid_from_manifest_buildids(folder_path, depots):
    path = os.path.join(folder_path, "manifest_buildids.json")
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return ""
    for record in _iter_buildid_records(raw):
        build_id = str(record.get("build_id") or record.get("buildid") or "").strip()
        if not re.fullmatch(r"\d+", build_id):
            continue
        if _manifest_pairs_match(depots, _depot_map_from_record(record)):
            return build_id
    return ""

def _parse_appmanifest_build_info(text):
    m = re.search(r'"buildid"\s*"([^"]+)"', text or "", re.IGNORECASE)
    buildid = m.group(1).strip() if m else ""
    depots = {}
    stack = []
    current_depot = ""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        open_m = re.match(r'"([^"]+)"\s*\{\s*$', line)
        if open_m:
            key = open_m.group(1)
            stack.append(key)
            if len(stack) >= 2 and stack[-2].lower() == "installeddepots" and key.isdigit():
                current_depot = key
            continue
        if line.startswith("}"):
            if stack:
                popped = stack.pop()
                if popped == current_depot:
                    current_depot = ""
            continue
        kv = re.match(r'"([^"]+)"\s*"([^"]*)"', line)
        if kv and current_depot and kv.group(1).lower() == "manifest":
            depots[current_depot] = kv.group(2).strip()
    return {"buildid": buildid, "depots": depots}

def exact_build_id_for_folder(folder_path, depots):
    """Find an exact-match Manifest Version using ONLY local metadata. Order:
       1. manifest_buildids.json (written by manifest-manager.py)
       2. build_id.txt / buildid.txt
       3. appmanifest_*.acf with matching InstalledDepots
       Returns the Manifest Version as a string, or '' if no local source matched.
       """
    build_id = _buildid_from_manifest_buildids(folder_path, depots)
    if build_id:
        return build_id
    for fname in ("build_id.txt", "buildid.txt"):
        path = os.path.join(folder_path, fname)
        if not os.path.exists(path):
            continue
        try:
            first = open(path, encoding="utf-8").read().splitlines()[0].strip()
        except Exception:
            first = ""
        if re.fullmatch(r"\d+", first):
            return first
    try:
        names = sorted(os.listdir(folder_path))
    except Exception:
        names = []
    for fname in names:
        lower = fname.lower()
        if not (lower.startswith("appmanifest") and lower.endswith(".acf")) and not lower.endswith(".acf"):
            continue
        try:
            info = _parse_appmanifest_build_info(open(os.path.join(folder_path, fname), encoding="utf-8", errors="replace").read())
        except Exception:
            continue
        build_id = str(info.get("buildid") or "").strip()
        if re.fullmatch(r"\d+", build_id) and _manifest_pairs_match(depots, info.get("depots", {})):
            return build_id
    return ""


# ══════════════════════════════════════════════════════════════════════════════
# Manifest Version Resolver — portiert aus tools/manifest_id_buildid.py
# ══════════════════════════════════════════════════════════════════════════════
# Der Launcher zeigt einen Manifest Version-Chip auf jeder Spielkachel + im Patch-Notes-
# Panel. Damit dieser Chip sichtbar wird, MUSS cmds.json[name].build_id gesetzt
# sein. Dieses Modul stellt drei Layer bereit, in absteigender Vertrauenswürdigkeit:
#
#   1. exact_build_id_for_folder(...)
#      → liest lokale Metadaten (manifest_buildids.json, build_id.txt, .acf)
#      → 100% exakt, weil die ManifestIDs paar-genau matchen müssen
#
#   2. steamcmd_resolve_buildid(appid, depots, branch="public")
#      → fragt die OPEN steamcmd.net API ab (kein API-Key nötig)
#      → matcht die heutigen public-branch-Manifests gegen unsere Depots
#      → liefert nur dann zurück, wenn JEDES Depot exakt passt — sonst leer.
#        Damit kann man nicht versehentlich eine ältere Manifest Version auf neuere
#        Manifests pappen.
#
#   3. resolve_build_id_full(folder_path, appid, depots)
#      → Convenience-Wrapper: erst (1), dann (2) als Fallback.
#      → liefert (build_id, source) — source ist menschenlesbar für Logging.

_BUILDID_CACHE = {}     # appid -> {"ts": time, "build_id": str, "source": str, "verified_against": str}
_APPINFO_CACHE = {}     # appid -> {"ts": time, "appinfo": dict | None}
_BUILDID_CACHE_TTL = 600  # 10 min, damit steamcmd nicht gespammt wird
_APPINFO_CACHE_TTL = 600  # 10 min

def steamcmd_fetch_appinfo(appid, timeout=20):
    """Holt das komplette steamcmd.net appinfo-JSON für die appid und cached
    es für 10 Minuten. Returns das `data[appid]` dict (mit `depots`,
    `common.name`, etc.) oder None bei Fehler."""
    appid = str(appid or "").strip()
    if not appid.isdigit():
        return None
    cached = _APPINFO_CACHE.get(appid)
    if cached and (time.time() - cached["ts"]) < _APPINFO_CACHE_TTL:
        return cached["appinfo"]
    url = f"https://api.steamcmd.net/v1/info/{appid}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TheDarkTides-Pusher/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        _APPINFO_CACHE[appid] = {"ts": time.time(), "appinfo": None}
        return None
    data = raw.get("data") if isinstance(raw, dict) else {}
    appinfo = data.get(appid) if isinstance(data, dict) else None
    if not isinstance(appinfo, dict):
        appinfo = None
    _APPINFO_CACHE[appid] = {"ts": time.time(), "appinfo": appinfo}
    return appinfo

def steamcmd_depot_metadata(appid, depots, branch="public"):
    """Liefert für jeden Depot in `depots` das echte Steam-Metadata zurück:
       depot_id -> {
           "name":          str,   # menschenlesbarer Depot-Name aus Steam
           "max_size":      int,   # Bytes — installed-size hint (max füllung)
           "manifest_size": int,   # Bytes — download-size für public branch
       }
       Fehlende Felder bleiben weg. Leeres Dict wenn appid invalid / nicht
       erreichbar / depots nicht in appinfo."""
    return _collect_depot_metadata([appid], depots, branch)

def _depot_meta_from_info(depot_info, branch="public"):
    """Extract {name, max_size, manifest_size} from one steamcmd depot dict.
    Fields that aren't present are simply left out."""
    if not isinstance(depot_info, dict):
        return {}
    meta = {}
    # Same SteamDB-style resolver as the label map so language and DLC depots
    # (whose raw `name` field is empty) still get a real name.
    nm = _resolve_depot_display_name(depot_info)
    if nm:
        meta["name"] = nm
    # maxsize ist die installierte Größe — was tatsächlich auf der Platte
    # landet. Anders als manifest_size (komprimiertes Download-Volumen) ist das
    # die für den User relevante "GB Belegt".
    max_raw = depot_info.get("maxsize") or depot_info.get("max_size") or ""
    try:
        max_int = int(str(max_raw).strip())
        if max_int > 0:
            meta["max_size"] = max_int
    except (ValueError, TypeError):
        pass
    # Download-Größe pro Branch falls vorhanden (manifest-spezifisch).
    manifests = depot_info.get("manifests") if isinstance(depot_info.get("manifests"), dict) else {}
    bm = manifests.get(branch)
    if isinstance(bm, dict):
        sz = bm.get("size") or bm.get("download")
        try:
            sz_int = int(str(sz).strip())
            if sz_int > 0:
                meta["manifest_size"] = sz_int
        except (ValueError, TypeError):
            pass
    # Wenn steamcmd kein maxsize liefert (viele neue Apps), Manifest-Größe als
    # depot.size nehmen, sonst zeigt der Launcher "- GB".
    if "max_size" not in meta and "manifest_size" in meta:
        meta["max_size"] = meta["manifest_size"]
    return meta

def _candidate_owning_appids(depots, entry_appid=""):
    """Every Steam app id that might own one of this entry's depots. A single
    game often mixes its base app, separate DLC apps and shared redist/Ubisoft
    apps, so trusting one app id misses most depot names. Order tried: the
    entry's own app id, each depot's `app` field, then — for depots whose app
    field is wrong/missing — the depot id itself (a DLC depot usually shares the
    DLC's app id) and depot id minus 1 (the content depot is usually app+1)."""
    cands = []
    def add(x):
        x = str(x or "").strip()
        if x.isdigit() and x not in cands:
            cands.append(x)
    add(entry_appid)
    for d in depots or []:
        if isinstance(d, dict):
            add(d.get("app"))
    for d in depots or []:
        if isinstance(d, dict):
            did = str(d.get("depot") or d.get("depot_id") or "").strip()
            if did.isdigit():
                add(did)
                add(int(did) - 1)
    return cands

def _collect_depot_metadata(appids, depots, branch="public"):
    """Resolve depot name/size metadata by scanning candidate apps in order and
    merging — the first app that actually lists a given depot wins. Stops as
    soon as every depot is resolved, so well-formed single-app entries still
    only hit steamcmd once (results are cached anyway)."""
    want = [str(d.get("depot") or d.get("depot_id") or "").strip()
            for d in (depots or []) if isinstance(d, dict)]
    want = [w for w in want if w]
    if not want:
        return {}
    need = set(want)
    out = {}
    for appid in appids:
        if need <= set(out.keys()):
            break
        appinfo = steamcmd_fetch_appinfo(appid)
        if not isinstance(appinfo, dict):
            continue
        app_depots = appinfo.get("depots") if isinstance(appinfo.get("depots"), dict) else {}
        if not app_depots:
            continue
        for depot in want:
            if depot in out:
                continue
            meta = _depot_meta_from_info(app_depots.get(depot), branch)
            if meta:
                out[depot] = meta
    return out

def steamcmd_depot_metadata_multi(depots, entry_appid="", branch="public"):
    """Like steamcmd_depot_metadata but resolves across ALL apps that could own
    the depots (base app + DLC apps + shared redist apps), so mixed-app entries
    like Avatar still get every language / DLC depot named instead of just the
    handful owned by the first app id."""
    return _collect_depot_metadata(_candidate_owning_appids(depots, entry_appid), depots, branch)

# Steam language codes → human labels, matching exactly how SteamDB names
# language depots in its "Configuration" column (plain names, region suffixes).
_STEAM_LANG_NAMES = {
    "english": "English", "german": "German", "french": "French", "italian": "Italian",
    "spanish": "Spanish - Spain", "latam": "Spanish - Latin America",
    "spanish-latam": "Spanish - Latin America",
    "koreana": "Korean", "japanese": "Japanese", "schinese": "Simplified Chinese",
    "tchinese": "Traditional Chinese", "russian": "Russian",
    "portuguese": "Portuguese - Portugal", "brazilian": "Portuguese - Brazil",
    "polish": "Polish", "danish": "Danish",
    "dutch": "Dutch", "finnish": "Finnish", "norwegian": "Norwegian", "swedish": "Swedish",
    "czech": "Czech", "hungarian": "Hungarian", "turkish": "Turkish", "thai": "Thai",
    "ukrainian": "Ukrainian", "arabic": "Arabic", "greek": "Greek", "bulgarian": "Bulgarian",
    "romanian": "Romanian", "vietnamese": "Vietnamese", "indonesian": "Indonesian",
}
_STEAM_OS_SUFFIX = {"windows": "", "macos": " (macOS)", "linux": " (Linux)"}

def _resolve_depot_display_name(depot_info, timeout=20):
    """SteamDB-style display name for one depot's PICS `depots[id]` dict.

    Resolution order: 1. the depot's explicit `name`; 2. its `config.language`
    mapped to a human label (plus an OS suffix when it is not a Windows depot,
    so language packs for different platforms don't collide); 3. the linked
    DLC's real title via `dlcappid`. Returns '' when none apply, so callers keep
    their own 'Base Game' / 'Pack N' fallback.
    """
    if not isinstance(depot_info, dict):
        return ""
    name = str(depot_info.get("name") or "").strip()
    if name:
        return name
    cfg = depot_info.get("config") if isinstance(depot_info.get("config"), dict) else {}
    lang = str(cfg.get("language") or "").strip().lower()
    os_suffix = _STEAM_OS_SUFFIX.get(str(cfg.get("oslist") or "").strip().lower(), "")
    if lang:
        pretty = _STEAM_LANG_NAMES.get(lang, lang.replace("_", " ").title())
        return f"{pretty}{os_suffix}"
    dlcid = str(depot_info.get("dlcappid") or "").strip()
    if dlcid.isdigit():
        dlc_info = steamcmd_fetch_appinfo(dlcid, timeout=timeout)
        dlc_name = ""
        if isinstance(dlc_info, dict):
            dlc_name = str((dlc_info.get("common") or {}).get("name") or "").strip()
        return dlc_name or f"Depot from {dlcid}"
    return ""

def steam_depot_label_map(appid, timeout=20):
    """depot_id (str) -> human-readable name in the SteamDB style, so the
    download chooser can show 'English Language Pack', a DLC's real title, etc.
    instead of the generic 'Pack 1/2/3'. Resolution order per depot:
        1. the depot's own `name` from Steam PICS,
        2. a language label when the depot is a `config.language` pack,
        3. the linked DLC's title when the depot carries `dlcappid`.
    Depots with none of these are left out, so the caller keeps its own
    'Base Game'/'Pack N' fallback. Returns {} on any network/parse failure."""
    appinfo = steamcmd_fetch_appinfo(appid, timeout=timeout)
    if not isinstance(appinfo, dict):
        return {}
    app_depots = appinfo.get("depots") if isinstance(appinfo.get("depots"), dict) else {}
    if not app_depots:
        return {}
    out = {}
    for did, info in app_depots.items():
        if not str(did).isdigit() or not isinstance(info, dict):
            continue
        nm = _resolve_depot_display_name(info, timeout=timeout)
        if nm:
            out[str(did)] = nm
    return out

def apply_steam_depot_labels(depots, log=None):
    """Overwrite the generic 'Base Game'/'Pack N' labels on a built depot list
    with real Steam depot names wherever they can be resolved. Mutates `depots`
    in place. Groups by app id so steamcmd.net is hit once per app (and the
    result is cached anyway). Fully best-effort: any failure leaves the
    existing labels untouched."""
    apps = {str(d.get("app") or "").strip() for d in (depots or [])}
    label_by_app = {}
    for app in apps:
        if app.isdigit():
            try:
                label_by_app[app] = steam_depot_label_map(app)
            except Exception:
                label_by_app[app] = {}
    renamed = 0
    for d in depots or []:
        app = str(d.get("app") or "").strip()
        depot = str(d.get("depot") or "").strip()
        real = label_by_app.get(app, {}).get(depot)
        if real and real != d.get("label"):
            d["label"] = real
            renamed += 1
    if log and renamed:
        try:
            log(f"  🏷  {renamed} Depot-Namen von Steam übernommen")
        except Exception:
            pass
    return depots

def steamcmd_resolve_buildid(appid, depots, branch="public", timeout=20):
    """Lookup the exact Manifest Version for the given depot-manifest set against
    the steamcmd.net public mirror. Returns (build_id, source) — source is
    'steamcmd:public' on hit, or '' on miss/error. We require ALL depots
    in `depots` to match the steamcmd branch manifest before accepting
    the Manifest Version — partial match could mean we'd attach a wrong/older
    Manifest Version to a freshly-built manifest set."""
    appid = str(appid or "").strip()
    branch = str(branch or "public").strip() or "public"
    if not appid.isdigit():
        return "", ""

    # Cache hit?
    cached = _BUILDID_CACHE.get(appid)
    if cached and (time.time() - cached["ts"]) < _BUILDID_CACHE_TTL:
        if cached.get("verified_against") == _depot_signature(depots):
            return cached["build_id"], cached["source"]

    # Nutzt den geteilten appinfo-Cache, damit nicht parallel zwei Anfragen
    # rausgehen wenn jemand Build-ID + Depot-Namen am selben Spiel zieht.
    appinfo = steamcmd_fetch_appinfo(appid, timeout=timeout)
    if not isinstance(appinfo, dict):
        return "", ""
    app_depots_raw = appinfo.get("depots")
    app_depots = app_depots_raw if isinstance(app_depots_raw, dict) else {}
    branches_raw = app_depots.get("branches")
    branches = branches_raw if isinstance(branches_raw, dict) else {}
    branch_info = branches.get(branch) if isinstance(branches.get(branch), dict) else {}
    build_id = str(branch_info.get("buildid") or "").strip()
    if not build_id.isdigit():
        return "", ""

    # Verifiziere: jedes unserer Depots muss mit der steamcmd-Variante übereinstimmen.
    checked = 0
    mismatches = []
    for item in depots or []:
        depot = str(item.get("depot") or item.get("depot_id") or "").strip()
        manifest = str(item.get("manifest") or item.get("manifest_id") or "").strip()
        depot_info = app_depots.get(depot)
        if not depot or not manifest or not isinstance(depot_info, dict):
            continue
        manifests = depot_info.get("manifests") if isinstance(depot_info.get("manifests"), dict) else {}
        bm = manifests.get(branch)
        branch_manifest = ""
        if isinstance(bm, dict):
            branch_manifest = str(bm.get("gid") or bm.get("manifest") or bm.get("manifest_id") or "").strip()
        elif bm:
            branch_manifest = str(bm).strip()
        if not branch_manifest:
            continue
        checked += 1
        if branch_manifest != manifest:
            mismatches.append(f"{depot}:{manifest}!={branch_manifest}")

    if mismatches or checked <= 0:
        # Cache the miss too — same depot set won't suddenly match in 10min.
        _BUILDID_CACHE[appid] = {
            "ts": time.time(),
            "build_id": "",
            "source": "",
            "verified_against": _depot_signature(depots),
        }
        return "", ""

    source = f"steamcmd:{branch}"
    _BUILDID_CACHE[appid] = {
        "ts": time.time(),
        "build_id": build_id,
        "source": source,
        "verified_against": _depot_signature(depots),
    }
    return build_id, source

def _depot_signature(depots):
    """Stable hash key for a depot set — used as cache invalidation key
    so a manifest update purges the cached steamcmd answer for the appid."""
    pairs = []
    for d in depots or []:
        depot = str(d.get("depot") or d.get("depot_id") or "").strip()
        manifest = str(d.get("manifest") or d.get("manifest_id") or "").strip()
        if depot and manifest:
            pairs.append(f"{depot}:{manifest}")
    return "|".join(sorted(pairs))

def resolve_build_id_full(folder_path, appid, depots, *, allow_steamcmd=True):
    """Best-effort Manifest Version resolver. Returns (build_id, source).
       source examples: 'steamcmd:public', 'manifest_buildids.json', …

       Reihenfolge GEÄNDERT: steamcmd ZUERST. Grund: lokale Metadaten
       (manifest_buildids.json, build_id.txt) können STALE sein — z.B. eine
       alte manuell gesetzte Manifest Version die nicht mehr zum aktuellen Manifest
       passt (genau der 007-Bug: lokal/manuell 23388781, echt 23430993).
       steamcmd verifiziert die Manifests paar-genau gegen den public-branch
       und liefert die LIVE-Manifest Version — das ist autoritativ. Nur wenn steamcmd
       NICHTS liefert (Manifest weicht vom public-branch ab = privater/alter
       Build), fallen wir auf die lokalen Metadaten zurück."""
    # Layer 1: steamcmd.net (live + manifest-verifiziert) — autoritativ.
    if allow_steamcmd and appid:
        bid, src = steamcmd_resolve_buildid(appid, depots)
        if bid:
            return bid, src

    # Layer 2: lokale Metadaten (Fallback wenn steamcmd nicht matchen kann).
    local = exact_build_id_for_folder(folder_path, depots) if folder_path else ""
    if local:
        if folder_path:
            if os.path.isfile(os.path.join(folder_path, "manifest_buildids.json")):
                return local, "manifest_buildids.json"
            for fn in ("build_id.txt", "buildid.txt"):
                if os.path.isfile(os.path.join(folder_path, fn)):
                    return local, fn
        return local, "local"

    return "", ""

def apply_depot_metadata_to_entry(entry, depot_metadata):
    """Schreibt für jeden Depot in `entry["depots"]` (oder builds[*].depots)
    die Steam-echten Namen + Größen rein. depot_metadata kommt von
    steamcmd_depot_metadata(). Returns (renamed, sized) counts für Logging.

    Felder die geschrieben werden:
       depot.label             = "EA SPORTS FC 26 - English"  (statt "Depot 2")
       depot.size              = "12345678901"  (Bytes als String — Launcher
                                                  liest int OR GB-float)
       depot.max_size          = "12345678901"  (Alias damit beides funktioniert)
       depot.steam_name        = name           (für Debug)
       depot.steam_manifest_size = "..."        (download-Volumen, optional)

    Wenn entry "depots" leer ist aber "builds" vorhanden, werden die
    builds[is_latest].depots aktualisiert."""
    if not isinstance(entry, dict) or not depot_metadata:
        return 0, 0

    def _apply_to(depot_list):
        r, s = 0, 0
        for d in depot_list or []:
            if not isinstance(d, dict):
                continue
            depot_id = str(d.get("depot") or d.get("depot_id") or "").strip()
            meta = depot_metadata.get(depot_id)
            if not meta:
                continue
            if meta.get("name"):
                d["label"] = meta["name"]
                d["steam_name"] = meta["name"]
                r += 1
            if meta.get("max_size"):
                # Als String speichern damit der Launcher beide Formate liest
                # (alte cmds.json hatte "39" für GB, neue "41875931136" für Bytes).
                d["size"] = str(meta["max_size"])
                d["max_size"] = str(meta["max_size"])
                s += 1
            if meta.get("manifest_size"):
                d["steam_manifest_size"] = str(meta["manifest_size"])
        return r, s

    renamed_total = 0
    sized_total = 0
    r, s = _apply_to(entry.get("depots"))
    renamed_total += r; sized_total += s

    builds = entry.get("builds") or []
    if isinstance(builds, list):
        for b in builds:
            if isinstance(b, dict):
                r, s = _apply_to(b.get("depots"))
                renamed_total += r; sized_total += s

    # Total-Game-Size aus der Summe der max_sizes berechnen — das ist die
    # Zahl die der Launcher als "39 GB" auf der Game-Page anzeigt. War vorher
    # bei vielen Spielen falsch oder leer.
    total_bytes = 0
    for d in entry.get("depots") or []:
        if isinstance(d, dict):
            try:
                total_bytes += int(str(d.get("max_size") or d.get("size") or "0"))
            except (ValueError, TypeError):
                pass
    if total_bytes > 0:
        # Setze den GB-Wert aufs game-entry-Level. Float damit "70.3 GB"
        # statt "70 GB" möglich ist.
        entry["size_bytes"] = str(total_bytes)
        entry["size_gb"] = round(total_bytes / 1_000_000_000, 2)

    return renamed_total, sized_total

def apply_buildid_to_cmds_entry(entry, build_id, source=""):
    """Schreibt einen Manifest Version in einen cmds.json-Eintrag in dem GENAUEN
    Format das der Launcher erwartet (siehe ui/index.html → profileBuildVersion):
       entry.build_id    = "16240582"
       entry.buildid     = "16240582"   (älteres Alias)
       entry.build_name  = "B_16240582" (Launcher-Anzeige-Label)
       entry.build_id_source = "manifest_buildids.json" / "steamcmd:public" / ...
       entry.build_id_exact  = True
       je Depot:
         depot.buildid        = "16240582"
         depot.target_buildid = "16240582"
    Macht nichts wenn build_id leer ist — bestehender Wert bleibt."""
    bid = str(build_id or "").strip()
    if not bid or not bid.isdigit():
        return False
    if not isinstance(entry, dict):
        return False
    entry["build_id"]   = bid
    entry["buildid"]    = bid
    entry["build_name"] = f"B_{bid}"
    if source:
        entry["build_id_source"] = source
    entry["build_id_exact"] = True
    for depot in entry.get("depots") or []:
        if isinstance(depot, dict):
            depot["buildid"] = bid
            depot["target_buildid"] = bid
    # Auch ein evtl. vorhandener builds-Block (Multi-Build-Spiele) bekommt
    # den Manifest Version auf der NEUESTEN Variante zugewiesen — die ist im Launcher
    # die mit is_latest=true (oder Position 0).
    builds = entry.get("builds") or []
    if isinstance(builds, list) and builds:
        target = next((b for b in builds if isinstance(b, dict) and b.get("is_latest")), None)
        if not target:
            target = builds[0] if isinstance(builds[0], dict) else None
        if isinstance(target, dict):
            target["build_id"]   = bid
            target["buildid"]    = bid
            target["build_name"] = f"B_{bid}"
            if source:
                target["build_id_source"] = source
            target["build_id_exact"] = True
    return True

def manifest_sizes_from_folder(folder_path):
    """Read exact per-depot sizes from local .manifest files via SteamKit."""
    try:
        folder = Path(folder_path)
        manifests = sorted(folder.glob("*.manifest"))
        if not manifests:
            return {}
        root = Path(BASE)
        if not (root / "tools" / "manifest_size_reader").exists():
            root = root.parent
        project = root / "tools" / "manifest_size_reader" / "ManifestSizeReader.csproj"
        dll = root / "tools" / "manifest_size_reader" / "bin" / "Release" / "net9.0" / "ManifestSizeReader.dll"
        if not project.exists():
            return {}
        if not dll.exists():
            subprocess.run(
                ["dotnet", "build", str(project), "-c", "Release"],
                cwd=str(root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
                check=True,
            )
        out = {}
        for i in range(0, len(manifests), 30):
            batch = manifests[i : i + 30]
            proc = subprocess.run(
                ["dotnet", str(dll), *[str(p) for p in batch]],
                cwd=str(root),
                text=True,
                capture_output=True,
                timeout=120,
                check=True,
            )
            for item in json.loads(proc.stdout or "[]"):
                if item.get("Error"):
                    continue
                name = os.path.basename(item.get("Path") or item.get("File") or "").lower()
                size = int(item.get("TotalUncompressedSize") or 0)
                compressed = int(item.get("TotalCompressedSize") or 0)
                if name and size > 0:
                    out[name] = {"size": size, "compressed": compressed}
        return out
    except Exception:
        return {}

def analyze_folder(folder_path, folder_name):
    manifests, keys = [], []
    lua_meta = csf_lua_metadata_from_folder(folder_path)
    for fname in sorted(os.listdir(folder_path)):
        if fname.endswith(".manifest"):
            p = parse_manifest_filename(fname)
            if p: manifests.append(p)
        elif fname.endswith(".key"):
            p = parse_key_filename(fname)
            if p: keys.append(p)
    if not manifests: return None
    default_key = keys[0]["key_file"] if keys else None
    size_meta = manifest_sizes_from_folder(folder_path)
    depots = []
    for i, mf in enumerate(manifests):
        best = next((k for k in keys if mf["depot"].startswith(k["app"][:5])), keys[0] if keys else None)
        lua_manifest = (lua_meta.get("manifests") or {}).get(mf["depot"])
        lua_appid = (lua_meta.get("appid") or "").strip()
        if lua_manifest and lua_manifest != mf["manifest"]:
            # The manifest filename is the source of truth for the binary
            # file we can actually download. Lua metadata is only a helper.
            pass
        entry = {"app": best["app"] if best else mf["depot"], "depot": mf["depot"],
                 "manifest": mf["manifest"], "mf": mf["mf"],
                 "label": "Base Game" if i == 0 else f"Pack {i}"}
        if not best and lua_appid:
            entry["app"] = lua_appid
        if best: entry["key"] = best["key_file"]
        meta = size_meta.get(mf["mf"].lower())
        if meta:
            size = str(meta["size"])
            entry["size"] = size
            entry["max_size"] = size
            entry["size_bytes"] = size
            if meta.get("compressed"):
                entry["steam_manifest_size"] = str(meta["compressed"])
        depots.append(entry)
    # Replace the generic "Base Game"/"Pack N" labels with real Steam depot
    # names (language packs, DLC titles, …) so the download chooser reads like
    # SteamDB. Best-effort — keeps the generic labels if Steam is unreachable.
    apply_steam_depot_labels(depots)
    game_name = folder_name.replace(" Manifests and Keys", "").strip()
    build_id = exact_build_id_for_folder(folder_path, depots)
    data = {"game": game_name, "manifest_folder": folder_name,
            "key_file": default_key or "", "depots": depots}
    if lua_meta.get("appid"):
        data["appid"] = lua_meta["appid"]
    if lua_meta.get("manifests"):
        data["lua_manifests"] = lua_meta["manifests"]
    total_bytes = 0
    for depot in depots:
        try:
            total_bytes += int(str(depot.get("max_size") or depot.get("size_bytes") or depot.get("size") or "0"))
        except (TypeError, ValueError):
            pass
    if total_bytes > 0:
        data["size_bytes"] = str(total_bytes)
        data["size_gb"] = round(total_bytes / 1_000_000_000, 2)
    if build_id:
        data["build_id"] = build_id
        data["buildid"] = build_id
        data["build_name"] = f"B_{build_id}"
        for d in data["depots"]:
            d.setdefault("buildid", build_id)
            d.setdefault("target_buildid", build_id)
    return data

def _appid_from_folder(fp):
    """Steam AppID of a manifest folder (the app that owns the depots).

    Resolution order — we try hard to find an AppID so the repo folder is
    keyed by AppID and NEVER falls back to the game name when a key/lua is
    present:
      1. A file literally named <appid>.key / .lua / .keys (the canonical
         Hubcap/CSF layout, e.g. 2840770.lua).
      2. If the key/lua is named after the game instead (e.g.
         "Avatar.lua"), parse its CONTENT: the FIRST `addappid(<id>, …)`
         in a .lua is the MAIN APPLICATION, and the first `<id>;<hex>`
         line in a .key/.keys is the owning app.
    Returns None only when the folder has no numeric id to be found at all.
    """
    try:
        files = os.listdir(fp)
    except OSError:
        return None
    # 1) authoritative: <digits>.key / .lua / .keys filename
    for f in files:
        m = re.match(r'^(\d{4,})\.(?:key|lua|keys)$', f, re.IGNORECASE)
        if m:
            return m.group(1)
    # 2) fall back to the key/lua CONTENT (handles game-name-named key files)
    for f in files:
        if not re.search(r'\.(?:lua|key|keys)$', f, re.IGNORECASE):
            continue
        try:
            with open(os.path.join(fp, f), "r", encoding="utf-8", errors="ignore") as fh:
                txt = fh.read()
        except OSError:
            continue
        m = re.search(r'addappid\s*\(\s*(\d{4,})', txt)          # .lua main app
        if m:
            return m.group(1)
        m = re.search(r'^\s*(\d{4,})\s*;', txt, re.MULTILINE)     # .key "<id>;<hex>"
        if m:
            return m.group(1)
    return None


def remote_manifest_folder(fp, fn):
    """Remote GitHub folder for a game's manifests: 'Manifests/<AppID>' so the
    repo is keyed by AppID (matches the launcher, not the game name). Falls back
    to the on-disk folder name only when no <appid>.key/.lua is present."""
    aid = _appid_from_folder(fp)
    return f"Manifests/{aid}" if aid else f"Manifests/{fn}"


def build_cmds_json(log):
    log("🔍 Analysiere Manifest-Ordner...")
    result = {}
    if os.path.isdir(MANIFESTS_DIR):
        for fn in sorted(os.listdir(MANIFESTS_DIR)):
            fp = os.path.join(MANIFESTS_DIR, fn)
            if not os.path.isdir(fp): continue
            try:
                data = analyze_folder(fp, fn)
                if data:
                    # Repo is keyed by AppID → Manifests/<AppID>, NOT the game
                    # name. (Same folder scan_local uploads to.) Games without
                    # a <appid>.key/.lua keep their name as a fallback.
                    rf = remote_manifest_folder(fp, fn)
                    data["manifest_folder"] = rf
                    n_mf  = len([f for f in os.listdir(fp) if f.endswith(".manifest")])
                    n_key = len([f for f in os.listdir(fp) if f.endswith(".key")])
                    result[data["game"]] = data
                    log(f"  ✅ {data['game']}: {n_mf} manifests, {n_key} keys  →  {rf}")
                else:
                    log(f"  ⚠ Manifests/{fn}: keine .manifest Dateien")
            except Exception as e:
                log(f"  ❌ Manifests/{fn}: {e}")
    try:
        for fn in sorted(os.listdir(BASE)):
            # Loose folders dropped directly in the base directory. We accept
            # both "<Game> Manifests and Keys" (the canonical layout used on
            # the GitHub repo) and bare "<Game>" folders.
            if not ("Manifests and Keys" in fn or fn.endswith(" Keys")): continue
            fp = os.path.join(BASE, fn)
            if not os.path.isdir(fp): continue
            try:
                data = analyze_folder(fp, fn)
                if data and data["game"] not in result:
                    # Key the remote folder by AppID (Manifests/<AppID>), same
                    # as the upload step, so cmds.json resolves to the real path.
                    rf = remote_manifest_folder(fp, fn)
                    data["manifest_folder"] = rf
                    result[data["game"]] = data
                    log(f"  ✅ {data['game']} (alt)  →  {rf}")
            except Exception as e:
                log(f"  ❌ {fn}: {e}")
    except Exception as e:
        log(f"  ❌ {e}")
    if not result:
        log("  ⚠ Keine Manifest-Ordner gefunden"); return result
    try:
        with open(CMDS_LOCAL, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        log(f"  ✅ cmds.json → {len(result)} Spiele")
    except Exception as e:
        log(f"  ❌ Speichern: {e}")
    return result

_KNOWN_DISPLAY = {
    "007 First Light":("007 First Light",""),
    "Anno 117_ Pax Romana":("Anno 117: Pax Romana",""),
    "Anno 117: Pax Romana":("Anno 117: Pax Romana",""),
    "Resident Evil Requiem":("Resident Evil Requiem","re9.png"),
    "WWE 2K26":("WWE 2K26","WWE2k26.png"),
    "Undisputed":("Undisputed","Undisputed.png"),
    "Black Myth Wukong":("Black Myth: Wukong","BlackMythWukong.png"),
    "Two Point Campus":("Two Point Campus","tpc.png"),
    "Jurassic World Evolution 2":("Jurassic World Evolution 2","Jwe.png"),
    "Life is Strange Reunion":("Life is Strange: Reunion","LisReunion.png"),
    "Pragmata":("Pragmata","Pragmata.png"),
    "Crimson Desert":("Crimson Desert","crimsondesert.png"),
    "Planet Zoo":("Planet Zoo","pz.png"),
    "Assassins Creed Shadows":("Assassin's Creed Shadows","ACS.png"),
    "Assassins Creed Mirage":("Assassin's Creed Mirage","ACMirage.png"),
    "Stellar Blade":("Stellar Blade","StellarBlade.png"),
    "Star Wars Outlaws":("Star Wars Outlaws","StarWarsOutlaws.png"),
    "Monster Hunter Wilds":("Monster Hunter Wilds","MonsterHunterWilds.png"),
    "Hogwarts Legacy":("Hogwarts Legacy","HogwartsLegacy.png"),
    "Dragons Dogma 2":("Dragon's Dogma 2","DragonsDogma2.png"),
    "DOOM The Dark Ages":("DOOM: The Dark Ages","DOOMTheDarkAges.png"),
    "Borderlands 4":("Borderlands 4 Super Deluxe","Borderlands4SuperDeluxe.png"),
    "Mortal Kombat 1":("Mortal Kombat 1","Mk1.png"),
    "Like a Dragon Infinite Wealth":("Like a Dragon: Infinite Wealth","LikeADragon.png"),
    "Street Fighter 6":("Street Fighter 6","SF6.png"),
    "EA SPORTS FC 25":("EA SPORTS FC 25","FC25.png"),
    "EA SPORTS FC 24":("EA SPORTS FC 24","FC24.png"),
    "F1 25":("F1 25 Champions","F125.png"),
    "Football Manager 26":("Football Manager 26","Fm26.png"),
    "Need for Speed Unbound":("Need for Speed Unbound","NFSUnbound.png"),
    "Dead Space":("Dead Space","DeadSpace2023.png"),
    "Dead Space 2023":("Dead Space","DeadSpace2023.png"),
    "EA SPORTS Madden NFL 26":("EA SPORTS Madden NFL 26",""),
    "EA SPORTS™ Madden NFL 26":("EA SPORTS™ Madden NFL 26",""),
    "Sonic Frontiers":("Sonic Frontiers","SonicFrontiers.png"),
    "The First Berserker Khazan":("The First Berserker: Khazan","TFBK.png"),
    "DEATH STRANDING 2 ON THE BEACH":("DEATH STRANDING 2 ON THE BEACH","DS2OTB.png"),
    "CODE VEIN II":("CODE VEIN II","CodeVeinII.png"),
    "Mafia The Old Country":("Mafia The Old Country","MafiaTheOldCountry.png"),
    "Persona 3 Reload":("Persona 3 Reload Premium","Persona3Reload.png"),
    "Persona 5 Royal":("Persona 5 Royal","Persona5Royal.png"),
    "Avatar Frontiers of Pandora":("Avatar: Frontiers of Pandora","AvatarFrontiersofPandora.png"),
    "Sniper Elite Resistance":("Sniper Elite: Resistance","SniperEliteResistance.png"),
    "Planet Coaster 2":("Planet Coaster 2","planetcoaster2.png"),
    "Construction Simulator":("Construction Simulator","cs.png"),
    "GRID Legends":("GRID Legends Deluxe","GL.png"),
}

_SIZES = {
    "Resident Evil Requiem":78,"WWE 2K26":120,"Undisputed":17,
    "Black Myth Wukong":155,"Two Point Campus":20,"Jurassic World Evolution 2":20,
    "Life is Strange Reunion":35,"Crimson Desert":68,"Planet Zoo":20,
    "Assassins Creed Shadows":134,"Assassins Creed Mirage":59,"Stellar Blade":62,
    "Star Wars Outlaws":84,"Monster Hunter Wilds":83,"Hogwarts Legacy":68,
    "Dragons Dogma 2":68,"DOOM The Dark Ages":82,"Borderlands 4":87,
    "Mortal Kombat 1":67,"Like a Dragon Infinite Wealth":71,"Street Fighter 6":100,
    "EA SPORTS FC 25":51,"EA SPORTS FC 24":51,"F1 25":83,"Football Manager 26":6,
    "Need for Speed Unbound":42,"Dead Space":35,"Sonic Frontiers":25,
    "The First Berserker Khazan":23,"DEATH STRANDING 2 ON THE BEACH":70,
    "CODE VEIN II":30,"Mafia The Old Country":46,"Avatar Frontiers of Pandora":106,
    "Sniper Elite Resistance":100,"Planet Coaster 2":15,"Construction Simulator":45,
    "GRID Legends":37,
}

_EXAMPLE_SIZE_GB = {20, 40, 80}

def _game_size_gb_from_cmd_entry(gd, key):
    def parse(value):
        try:
            n = float(str(value or "").strip())
        except (TypeError, ValueError):
            return 0.0
        if n <= 0:
            return 0.0
        if n > 10000:
            return n / 1_000_000_000
        return n

    exact_bytes = parse(gd.get("size_bytes") or gd.get("max_size"))
    if exact_bytes > 0:
        return round(exact_bytes, 2)

    exact = parse(gd.get("size_gb") or gd.get("download_size_gb"))
    if exact > 0 and round(exact) not in _EXAMPLE_SIZE_GB:
        return round(exact, 2)

    hint = parse(_SIZES.get(key, 0))
    if hint > 0 and round(hint) not in _EXAMPLE_SIZE_GB:
        return round(hint, 2)

    return 0.0

def scan_local(log):
    result = {"manifests":[], "icons":[], "icons_2k":[], "icons_4k":[], "icons_original":[], "cmds_json":None, "games_json":None}
    seen_repo_paths = set()  # avoid duplicate entries when a folder is in both places
    if os.path.isdir(MANIFESTS_DIR):
        for spiel in sorted(os.listdir(MANIFESTS_DIR)):
            sp = os.path.join(MANIFESTS_DIR, spiel)
            if not os.path.isdir(sp): continue
            rf = remote_manifest_folder(sp, spiel)
            for fname in os.listdir(sp):
                if fname.endswith((".manifest", ".key", ".lua")):
                    repo_path = f"{rf}/{fname}"
                    if repo_path in seen_repo_paths: continue
                    seen_repo_paths.add(repo_path)
                    result["manifests"].append((os.path.join(sp, fname), repo_path))
    # ALSO collect loose "<Game> Manifests and Keys" folders that sit
    # directly in BASE. These get pushed to GitHub under
    # Manifests/<full_folder_name>/<file> — i.e. the suffix is preserved
    # so cmds.json's manifest_folder entry resolves correctly.
    try:
        for fn in sorted(os.listdir(BASE)):
            if "Manifests and Keys" not in fn: continue
            fp = os.path.join(BASE, fn)
            if not os.path.isdir(fp): continue
            rf = remote_manifest_folder(fp, fn)
            for fname in os.listdir(fp):
                if fname.endswith((".manifest", ".key", ".lua")):
                    repo_path = f"{rf}/{fname}"
                    if repo_path in seen_repo_paths: continue
                    seen_repo_paths.add(repo_path)
                    result["manifests"].append((os.path.join(fp, fname), repo_path))
    except Exception as e:
        log(f"  ⚠ Loose Manifest-Ordner scan: {e}")
    log(f"  📦 {len(result['manifests'])} Manifest/Key/Lua Dateien")
    if os.path.isdir(ICONS_DIR):
        for fname in sorted(os.listdir(ICONS_DIR)):
            if not fname.lower().endswith((".png",".jpg",".jpeg",".webp")): continue
            fpath = os.path.join(ICONS_DIR, fname)
            stem = os.path.splitext(fname)[0]
            if stem.endswith("_4k"): result["icons_4k"].append((fpath, f"Icons_4k/{fname}"))
            elif stem.endswith("_2k"): result["icons_2k"].append((fpath, f"Icons_2k/{fname}"))
            elif stem.endswith("_original"): result["icons_original"].append((fpath, f"Icons_original/{fname}"))
            else: result["icons"].append((fpath, f"Icons/{fname}"))
        log(f"  🖼  {len(result['icons'])} Icons | {len(result['icons_2k'])} 2K | {len(result['icons_4k'])} 4K")
    if os.path.exists(CMDS_LOCAL):
        result["cmds_json"] = CMDS_LOCAL; log("  📋 cmds.json vorhanden")
    gp = os.path.join(BASE, "games.json")
    if os.path.exists(gp):
        result["games_json"] = gp
        try:
            with open(gp, encoding="utf-8") as f: n = len(json.load(f))
            log(f"  🎮 games.json vorhanden ({n} Spiele)")
        except: log("  🎮 games.json vorhanden")
    return result

# ══════════════════════════════════════════════════════════════════════════════
# Encryption — repo-side payloads are AES-256-CTR encrypted under fixed paths
# ══════════════════════════════════════════════════════════════════════════════
#
# The four config files are stored on GitHub under randomized names with their
# contents encrypted, so the repo isn't trivially scrape-able by bots:
#
#   games.json      ↔  data/a.bin
#   game_data.json  ↔  data/b.bin
#   dlc_data.json   ↔  data/c.bin
#   cmds.json       ↔  data/d.bin
#
# Every encrypted file is `[16-byte IV][ciphertext]` then base64 encoded into
# a single line. The Rust launcher's crypto.rs uses the exact same scheme.
#
# This is **obfuscation, not security** — the master key below is identical to
# the one baked into the launcher binary, and anyone willing to run `strings`
# on the .exe can pull it out. The point is to keep the repo from being
# trivially indexable by drive-by scrapers.

# Match exactly the bytes of MASTER_KEY in crypto.rs.
MASTER_KEY = bytes.fromhex(
    "6c4a626c68c0183bac955175eb3904e34f26271ecf7fadeeff291ef6f8885c64"
)

# Logical filename → encrypted on-repo path. Used by GitHub.get_json/put_json
# below — anything else (Manifests/, Icons/, assets/) is passed through as-is.
ENCRYPTED_PATHS = {
    "games.json":     "data/a.bin",
    "game_data.json": "data/b.bin",
    "dlc_data.json":  "data/c.bin",
    "cmds.json":      "data/d.bin",
}


# ── Pure-Python AES-256 with T-tables (no PyCryptodome dependency) ──────────
# AES is structurally byte-twiddly, but you can collapse SubBytes + ShiftRows
# + MixColumns into four 32-bit lookup tables (T-tables). That turns the inner
# loop from ~16 individual byte ops per round into 4 table lookups, ~10× faster.
# Now ~25ms per 50KB JSON, fast enough that the migration of 4 config files
# is barely noticeable.

_AES_SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16"
)

_RCON = (
    0x01000000, 0x02000000, 0x04000000, 0x08000000,
    0x10000000, 0x20000000, 0x40000000, 0x80000000,
    0x1b000000, 0x36000000, 0x6c000000, 0xd8000000,
)

def _xtime(x):
    return ((x << 1) ^ 0x1b) & 0xff if x & 0x80 else (x << 1) & 0xff

# Build T-tables — each maps a single byte through SubBytes + the appropriate
# MixColumns multiplications, packed into a 32-bit word. Computed once at
# module import.
def _build_tables():
    T0 = [0]*256; T1 = [0]*256; T2 = [0]*256; T3 = [0]*256
    for i in range(256):
        s = _AES_SBOX[i]
        s2 = _xtime(s)
        s3 = s2 ^ s
        # MixColumns matrix * SubBytes(byte): {02 03 01 01} for each row offset
        T0[i] = (s2 << 24) | (s  << 16) | (s  << 8) | s3
        T1[i] = (s3 << 24) | (s2 << 16) | (s  << 8) | s
        T2[i] = (s  << 24) | (s3 << 16) | (s2 << 8) | s
        T3[i] = (s  << 24) | (s  << 16) | (s3 << 8) | s2
    return T0, T1, T2, T3

_T0, _T1, _T2, _T3 = _build_tables()

def _sub_word(w):
    return ((_AES_SBOX[(w >> 24) & 0xff] << 24)
          | (_AES_SBOX[(w >> 16) & 0xff] << 16)
          | (_AES_SBOX[(w >>  8) & 0xff] <<  8)
          |  _AES_SBOX[ w        & 0xff])

def _rot_word(w):
    return ((w << 8) & 0xffffffff) | (w >> 24)

def _expand_key_aes256(key):
    """AES-256 key schedule → 60 32-bit words (15 round keys)."""
    assert len(key) == 32
    w = [int.from_bytes(key[i*4:(i+1)*4], 'big') for i in range(8)]
    for i in range(8, 60):
        t = w[i-1]
        if i % 8 == 0:
            t = _sub_word(_rot_word(t)) ^ _RCON[i // 8 - 1]
        elif i % 8 == 4:
            t = _sub_word(t)
        w.append(w[i-8] ^ t)
    return w

def _aes_encrypt_block(block, rk):
    """Encrypt a single 16-byte block. Inner loop uses T-tables."""
    # Initial AddRoundKey — read state as 4 columns of 32 bits each.
    s0 = int.from_bytes(block[ 0: 4], 'big') ^ rk[0]
    s1 = int.from_bytes(block[ 4: 8], 'big') ^ rk[1]
    s2 = int.from_bytes(block[ 8:12], 'big') ^ rk[2]
    s3 = int.from_bytes(block[12:16], 'big') ^ rk[3]

    # 13 main rounds. Each round combines SubBytes + ShiftRows + MixColumns
    # in a single table lookup per byte.
    for r in range(1, 14):
        t0 = _T0[(s0 >> 24) & 0xff] ^ _T1[(s1 >> 16) & 0xff] ^ _T2[(s2 >> 8) & 0xff] ^ _T3[s3 & 0xff] ^ rk[r*4    ]
        t1 = _T0[(s1 >> 24) & 0xff] ^ _T1[(s2 >> 16) & 0xff] ^ _T2[(s3 >> 8) & 0xff] ^ _T3[s0 & 0xff] ^ rk[r*4 + 1]
        t2 = _T0[(s2 >> 24) & 0xff] ^ _T1[(s3 >> 16) & 0xff] ^ _T2[(s0 >> 8) & 0xff] ^ _T3[s1 & 0xff] ^ rk[r*4 + 2]
        t3 = _T0[(s3 >> 24) & 0xff] ^ _T1[(s0 >> 16) & 0xff] ^ _T2[(s1 >> 8) & 0xff] ^ _T3[s2 & 0xff] ^ rk[r*4 + 3]
        s0, s1, s2, s3 = t0, t1, t2, t3

    # Final round — SubBytes + ShiftRows + AddRoundKey, no MixColumns.
    o0 = ((_AES_SBOX[(s0 >> 24) & 0xff] << 24)
        | (_AES_SBOX[(s1 >> 16) & 0xff] << 16)
        | (_AES_SBOX[(s2 >>  8) & 0xff] <<  8)
        |  _AES_SBOX[ s3        & 0xff]) ^ rk[56]
    o1 = ((_AES_SBOX[(s1 >> 24) & 0xff] << 24)
        | (_AES_SBOX[(s2 >> 16) & 0xff] << 16)
        | (_AES_SBOX[(s3 >>  8) & 0xff] <<  8)
        |  _AES_SBOX[ s0        & 0xff]) ^ rk[57]
    o2 = ((_AES_SBOX[(s2 >> 24) & 0xff] << 24)
        | (_AES_SBOX[(s3 >> 16) & 0xff] << 16)
        | (_AES_SBOX[(s0 >>  8) & 0xff] <<  8)
        |  _AES_SBOX[ s1        & 0xff]) ^ rk[58]
    o3 = ((_AES_SBOX[(s3 >> 24) & 0xff] << 24)
        | (_AES_SBOX[(s0 >> 16) & 0xff] << 16)
        | (_AES_SBOX[(s1 >>  8) & 0xff] <<  8)
        |  _AES_SBOX[ s2        & 0xff]) ^ rk[59]

    return o0.to_bytes(4, 'big') + o1.to_bytes(4, 'big') + o2.to_bytes(4, 'big') + o3.to_bytes(4, 'big')

# Pre-compute the round keys once at module load — keeps every encrypt/decrypt
# call from re-running the key schedule.
_ROUND_KEYS = _expand_key_aes256(MASTER_KEY)


def _aes_ctr_xor(iv, payload):
    """AES-256-CTR keystream XOR. Counter is incremented as a 64-bit BE
    integer in the low half of the IV (Ctr64BE convention — matches the
    Rust crate `ctr::Ctr64BE`). High 8 bytes of IV stay constant."""
    nonce_high = bytes(iv[:8])
    counter = int.from_bytes(iv[8:], 'big')
    out = bytearray(len(payload))
    pos = 0
    while pos < len(payload):
        ctr_block = nonce_high + counter.to_bytes(8, 'big')
        keystream = _aes_encrypt_block(ctr_block, _ROUND_KEYS)
        chunk = min(16, len(payload) - pos)
        for i in range(chunk):
            out[pos + i] = payload[pos + i] ^ keystream[i]
        counter = (counter + 1) & 0xffffffffffffffff
        pos += chunk
    return bytes(out)


def encrypt_payload(plaintext_str):
    """Encrypt a string and return a base64-encoded ciphertext string."""
    iv = os.urandom(16)
    pt_bytes = plaintext_str.encode("utf-8")
    ct = _aes_ctr_xor(iv, pt_bytes)
    return base64.b64encode(iv + ct).decode("ascii")


def decrypt_payload(b64_ciphertext):
    """Decrypt a base64-encoded ciphertext string. Tolerates plaintext JSON
    pass-through so a botched migration step doesn't brick the tooling."""
    s = (b64_ciphertext or "").strip()
    if s.startswith("{") or s.startswith("["):
        return s  # plaintext fallback
    raw = base64.b64decode(s)
    if len(raw) < 16:
        raise ValueError(f"ciphertext too short ({len(raw)} bytes)")
    iv, ct = raw[:16], raw[16:]
    return _aes_ctr_xor(iv, ct).decode("utf-8")


# ══════════════════════════════════════════════════════════════════════════════
class GitHub:
    def __init__(self, token, owner, repo, branch="main"):
        self.token = token; self.owner = owner
        self.repo = repo; self.branch = branch
        self._api = f"https://api.github.com/repos/{owner}/{repo}"

    def _h(self, extra=None):
        h = {"Authorization": f"token {self.token}",
             "Accept":        "application/vnd.github.v3+json",
             "User-Agent":    "TheDarkTides-Pusher/2.0",
             "Content-Type":  "application/json",
             "Connection":    "close"}   # always close — prevents keep-alive reuse bugs
        if extra: h.update(extra)
        return h

    def _req(self, url, data=None, method=None, timeout=20):
        """Central request with automatic retry on connection-reset errors."""
        import ssl
        ctx = ssl.create_default_context()
        ctx.check_hostname = True
        ctx.verify_mode    = ssl.CERT_REQUIRED

        hdrs = self._h()
        if data is not None:
            hdrs["Content-Length"] = str(len(data))

        # Dynamic timeout for uploads
        if data:
            timeout = max(30, min(180, len(data) // 50_000 + 30))

        last_exc = None
        for attempt in range(5):
            if attempt:
                wait = min(2 ** attempt, 16)   # 2, 4, 8, 16 s
                time.sleep(wait)
            try:
                kw = {}
                if method: kw["method"] = method
                req = urllib.request.Request(url, data, hdrs, **kw)
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    return r.read()
            except urllib.error.HTTPError:
                raise          # HTTP errors (4xx/5xx) — don't retry
            except (OSError, urllib.error.URLError) as e:
                last_exc = e
                continue       # WinError 10054, connection reset, timeout → retry
        raise RuntimeError(f"Verbindung nach 5 Versuchen fehlgeschlagen: {last_exc}")

    def test_token(self):
        try:
            raw = self._req(self._api)
            return True, json.loads(raw).get("full_name", "OK")
        except urllib.error.HTTPError as e: return False, f"HTTP {e.code}"
        except Exception as e: return False, str(e)

    def get_sha(self, path):
        url = f"{self._api}/contents/{urllib.parse.quote(path, safe='/')}?ref={self.branch}"
        try:
            raw = self._req(url)
            return json.loads(raw).get("sha")
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            raise

    def list_tree(self):
        ref_url = f"{self._api}/git/refs/heads/{urllib.parse.quote(self.branch, safe='')}"
        raw = self._req(ref_url, timeout=30)
        head_sha = json.loads(raw)["object"]["sha"]
        tree_url = f"{self._api}/git/trees/{head_sha}?recursive=1"
        raw = self._req(tree_url, timeout=60)
        return json.loads(raw).get("tree", [])

    def list_folder_files(self, folder_path):
        prefix = folder_path.replace("\\", "/").strip("/")
        if prefix:
            prefix += "/"
        out = {}
        for item in self.list_tree():
            if item.get("type") != "blob":
                continue
            path = str(item.get("path") or "")
            if not path.startswith(prefix):
                continue
            rest = path[len(prefix):]
            if not rest or "/" in rest:
                continue
            out[rest] = {"path": path, "sha": item.get("sha")}
        return out

    def push(self, repo_path, content_bytes, message=None, sha=None):
        """PUT eine Datei zu GitHub. Resilient gegen HTTP 409 (stale SHA)
        Race-Conditions die bei parallelem Push häufig auftreten:

        Zwei Worker pushen kurz hintereinander auf das gleiche Repo.
        Worker A liest SHA=X, Worker B pusht und ändert die SHA zu Y,
        Worker A versucht PUT mit SHA=X → GitHub antwortet 409 mit
        "is at Y but expected X". Genau diese Meldung sieht der User.

        Fix: bei 409 die SHA nochmal frisch holen + retry. Bis zu 4
        Versuche mit exponentiellem Backoff (0.5s, 1s, 2s) — danach
        geben wir auf weil es vermutlich ein echter Konflikt ist
        (z.B. jemand pusht parallel via die Web-UI)."""
        if sha is None: sha = self.get_sha(repo_path)
        url = f"{self._api}/contents/{urllib.parse.quote(repo_path, safe='/')}"

        def _build_body(current_sha):
            body = {"message": message or f"Update {os.path.basename(repo_path)}",
                    "content": base64.b64encode(content_bytes).decode(),
                    "branch":  self.branch}
            if current_sha: body["sha"] = current_sha
            return json.dumps(body).encode()

        last_err = None
        current_sha = sha
        for attempt in range(4):
            data = _build_body(current_sha)
            try:
                raw = self._req(url, data=data, method="PUT")
                return json.loads(raw).get("content", {}).get("sha", "ok")
            except urllib.error.HTTPError as e:
                err_body = ""
                try: err_body = e.read().decode(errors='replace')[:300]
                except Exception: pass
                if e.code == 409 and attempt < 3:
                    # Stale-SHA Race: GitHub sagt uns sogar in der Meldung
                    # was der ECHTE current-SHA ist ("is at X but expected Y").
                    # Wir können den direkt parsen statt nochmal get_sha
                    # aufzurufen — spart einen Round-Trip.
                    m = re.search(r'is at ([0-9a-f]{40})', err_body)
                    if m:
                        current_sha = m.group(1)
                    else:
                        # Fallback: nochmal frisch fetchen
                        try:
                            current_sha = self.get_sha(repo_path) or current_sha
                        except Exception:
                            pass
                    # Kleines Backoff damit wir GitHub nicht hämmern wenn
                    # mehrere parallele Worker das gleiche tun.
                    time.sleep(0.5 * (2 ** attempt))
                    last_err = e
                    continue
                # Anderer HTTP-Fehler (403 rate-limit, 5xx Server, etc.)
                # → durchreichen, kein Retry.
                raise RuntimeError(f"HTTP {e.code}: {err_body}")
        raise RuntimeError(f"HTTP 409 nach {attempt + 1} Retries (stale SHA conflict bleibt bestehen): {last_err}")

    def push_file(self, repo_path, local_path, message=None, sha=None):
        with open(local_path, "rb") as f:
            return self.push(repo_path, f.read(), message, sha)

    def get_json(self, path):
        # Transparent redirect: callers ask for "games.json" but we actually
        # fetch "data/a.bin", decrypt it, and parse as JSON. Keeps every
        # existing call site (~12 places in this file) working as-is.
        actual_path = ENCRYPTED_PATHS.get(path, path)
        url = f"{self._api}/contents/{urllib.parse.quote(actual_path, safe='/')}?ref={self.branch}"
        try:
            raw = self._req(url)
        except urllib.error.HTTPError as e:
            if e.code == 404 and path in ENCRYPTED_PATHS:
                # Encrypted file doesn't exist yet — return an empty
                # container of the right shape so first-time push works.
                return ([], None) if path == "games.json" else ({}, None)
            raise
        d = json.loads(raw)
        body_str = base64.b64decode(d["content"]).decode("utf-8")
        if path in ENCRYPTED_PATHS:
            body_str = decrypt_payload(body_str)
        return json.loads(body_str), d["sha"]

    def put_json(self, path, data, sha, msg):
        """Encrypted JSON push mit der gleichen 409-Race-Schutzlogik wie
        push(). cmds.json (= data/d.bin) ist besonders anfällig weil
        push_game UND bulk-resolver beide reinpushen können."""
        actual_path = ENCRYPTED_PATHS.get(path, path)
        plaintext = json.dumps(data, indent=2, ensure_ascii=False)
        if path in ENCRYPTED_PATHS:
            payload = encrypt_payload(plaintext).encode("ascii")
        else:
            payload = plaintext.encode("utf-8")
        # If we redirected to an encrypted path we need to (re)resolve the
        # SHA against the actual on-repo file, not against the logical name.
        if path in ENCRYPTED_PATHS:
            sha = self.get_sha(actual_path)
        url = f"{self._api}/contents/{urllib.parse.quote(actual_path, safe='/')}"

        def _build_body(current_sha):
            body = {"message": msg,
                    "content": base64.b64encode(payload).decode(),
                    "branch": self.branch}
            if current_sha: body["sha"] = current_sha
            return json.dumps(body).encode()

        last_err = None
        current_sha = sha
        for attempt in range(4):
            raw = _build_body(current_sha)
            try:
                self._req(url, data=raw, method="PUT")
                return
            except urllib.error.HTTPError as e:
                err_body = ""
                try: err_body = e.read().decode(errors='replace')[:300]
                except Exception: pass
                if e.code == 409 and attempt < 3:
                    m = re.search(r'is at ([0-9a-f]{40})', err_body)
                    if m:
                        current_sha = m.group(1)
                    else:
                        try: current_sha = self.get_sha(actual_path) or current_sha
                        except Exception: pass
                    time.sleep(0.5 * (2 ** attempt))
                    last_err = e
                    continue
                raise RuntimeError(f"HTTP {e.code}: {err_body}")
        raise RuntimeError(f"HTTP 409 nach {attempt + 1} Retries: {last_err}")

    def delete_path(self, path, sha=None, msg=None):
        if sha is None:
            sha = self.get_sha(path)
        if not sha:
            return False
        body = {"message": msg or f"Delete {os.path.basename(path)}",
                "sha": sha,
                "branch": self.branch}
        url = f"{self._api}/contents/{urllib.parse.quote(path, safe='/')}"
        raw = json.dumps(body).encode()
        try:
            self._req(url, data=raw, method="DELETE")
            return True
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}")

def push_batch(gh, files, log, prog=None, skip_existing=True):
    total = len(files); done = pushed = skipped = errors = 0
    for local, repo in files:
        fname = os.path.basename(local)
        try:
            sha = gh.get_sha(repo)
            if sha and skip_existing:
                skipped += 1
            else:
                # File-size-aware delay: big files need more breathing room
                try:
                    fsize = os.path.getsize(local)
                except Exception:
                    fsize = 0
                gh.push_file(repo, local, sha=sha)
                log(f"  ✅ {repo}")
                pushed += 1
                # Tightened delays — keep some breathing room for big files,
                # but small ones don't need a noticeable pause.
                if fsize > 5_000_000:
                    time.sleep(0.4)
                elif fsize > 1_000_000:
                    time.sleep(0.15)
        except Exception as e:
            log(f"  ❌ {fname}: {e}")
            errors += 1
            time.sleep(0.3)   # pause after any error
        done += 1
        if prog and (done == total or done % 5 == 0):
            prog(int(done / total * 100))
    return pushed, skipped, errors


def push_batch_parallel(token, files, log, prog=None, skip_existing=True, max_workers=12):
    """Concurrent variant of push_batch.

    Each worker has its own GitHub() instance so connection-keep-alive issues
    don't ripple between threads. We use a fairly modest worker count (6 by
    default) because GitHub's contents API throttles aggressively above that
    and single-blob writes also need to be serialized at the file level
    (which they already are because each file goes to a different path).

    Returns (pushed, skipped, errors).
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    total   = len(files)
    pushed  = 0
    skipped = 0
    errors  = 0
    done    = 0
    lock    = threading.Lock()

    def _one(local_repo):
        local, repo = local_repo
        # Fresh GitHub client per call — urllib + Connection: close means
        # there's no socket reuse anyway, so this is essentially free.
        gh = GitHub(token, OWNER, REPO, BRANCH)
        try:
            sha = gh.get_sha(repo)
        except Exception as e:
            return ("err", repo, f"sha lookup failed: {e}")
        if sha and skip_existing:
            return ("skip", repo, None)
        try:
            gh.push_file(repo, local, sha=sha)
            return ("ok", repo, None)
        except Exception as e:
            return ("err", repo, str(e))

    with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as ex:
        futures = {ex.submit(_one, lr): lr for lr in files}
        for fut in as_completed(futures):
            local, repo = futures[fut]
            try:
                result, repo_path, err = fut.result()
            except Exception as e:
                result, repo_path, err = ("err", repo, str(e))
            with lock:
                if result == "ok":
                    pushed += 1
                    log(f"  ✅ {repo_path}")
                elif result == "skip":
                    skipped += 1
                else:
                    errors += 1
                    log(f"  ❌ {os.path.basename(local)}: {err}")
                done += 1
                if prog and (done == total or done % 3 == 0):
                    prog(int(done / total * 100))
    return pushed, skipped, errors


def collect_asset_files(assets_root):
    """Walk a local mirror of `ui/assets/<Folder>/{capsule,header,logo,icon}.<ext>`.

    Returns a list of (local_path, repo_path) tuples ready for push_batch_parallel.
    Only files that match the expected ASSET_KINDS / ASSET_EXTS combinations are
    picked up — this filters out junk files like .DS_Store, Thumbs.db, etc.
    """
    pairs = []
    if not os.path.isdir(assets_root):
        return pairs
    for folder in sorted(os.listdir(assets_root)):
        sub = os.path.join(assets_root, folder)
        if not os.path.isdir(sub):
            continue
        for fname in sorted(os.listdir(sub)):
            stem, ext = os.path.splitext(fname)
            if ext.lower() not in ASSET_EXTS:
                continue
            # Accept launcher names plus common human names. GitHub always
            # receives the canonical launcher filename.
            kind = _asset_kind_from_stem(stem)
            if not kind:
                continue
            local = os.path.join(sub, fname)
            repo  = f"assets/{folder}/{kind}{ext.lower()}"
            pairs.append((local, repo))
    return pairs

def collect_single_game_assets(assets_root, game_name):
    """Resolve and collect capsule/header/logo/icon for one game folder."""
    out = []
    if not os.path.isdir(assets_root):
        return out
    raw_name = (game_name or "").strip()
    if not raw_name:
        return out
    candidates = _asset_folder_candidates(raw_name)
    for folder in candidates:
        sub = os.path.join(assets_root, folder)
        if not os.path.isdir(sub):
            continue
        for fname in sorted(os.listdir(sub)):
            stem, ext = os.path.splitext(fname)
            if ext.lower() not in ASSET_EXTS:
                continue
            kind = _asset_kind_from_stem(stem)
            if not kind:
                continue
            out.append((os.path.join(sub, fname), f"assets/{folder}/{kind}{ext.lower()}"))
        if out:
            break
    return out

def steam_lookup(appid):
    """Fetch game data from Steam API. appid can be numeric string or game name. Returns dict or raises."""
    def _hdrs():
        return {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept-Language": "en-US,en;q=0.9", "Accept": "application/json"}
    def _fetch(url, timeout=20):
        req = urllib.request.Request(url, headers=_hdrs())
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    def _strip(s):
        s = re.sub(r'<br\s*/?>', ' ', s or '')
        return re.sub(r'<[^>]+>', '', s).strip()
    def _req(txt, *labels):
        for lbl in labels:
            m = re.search(r'<strong>' + re.escape(lbl) + r':</strong>\s*(.*?)(?:<br|</li|$)',
                          txt or '', re.IGNORECASE)
            if m:
                val = _strip(m.group(1))
                if val: return val
        return ''
    # If appid is not numeric, search by name first
    if not str(appid).isdigit():
        sr = _fetch(f"https://store.steampowered.com/api/storesearch/?term={urllib.parse.quote(str(appid))}&l=english&cc=US", timeout=15)
        items = sr.get("items", [])
        if not items:
            raise ValueError(f"Steam: kein Ergebnis für '{appid}'")
        q_low = str(appid).lower()
        best = next((i for i in items if i.get("name","").lower() == q_low), items[0])
        appid = str(best["id"])
    raw = _fetch(f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=US&l=english")
    entry = raw.get(str(appid), {})
    if not entry.get("success"):
        raw = _fetch(f"https://store.steampowered.com/api/appdetails?appids={appid}")
        entry = raw.get(str(appid), {})
    if not entry.get("success"):
        raise ValueError(f"App ID {appid} nicht gefunden")
    d = entry["data"]
    pc = d.get("pc_requirements", {})
    if isinstance(pc, list): pc = pc[0] if pc else {}
    min_txt, rec_txt = pc.get("minimum",""), pc.get("recommended","")
    release = d.get("release_date",{}).get("date","")
    year = re.search(r'(\d{4})', release)
    year = year.group(1) if year else ""
    dlcs = []
    for did in d.get("dlc",[])[:20]:
        try:
            dr = _fetch(f"https://store.steampowered.com/api/appdetails?appids={did}&cc=US&l=english", timeout=10)
            de = dr.get(str(did),{})
            if de.get("success"):
                dd = de["data"]
                po = dd.get("price_overview",{})
                price = str(po.get("final",0)/100) if po else ""
                dlcs.append({"name":dd.get("name",""), "desc":_strip(dd.get("short_description","")),
                             "appid":str(did), "price":price})
        except: pass
    return {
        "name": d.get("name",""),
        "desc": _strip(d.get("short_description","")),
        "developer": ", ".join(d.get("developers",[])),
        "publisher": ", ".join(d.get("publishers",[])),
        "release": release, "release_year": year,
        "genres": ", ".join(g["description"] for g in d.get("genres",[])),
        "min_os":   _req(min_txt,"OS"),   "min_cpu": _req(min_txt,"Processor"),
        "min_ram":  _req(min_txt,"Memory"), "min_gpu": _req(min_txt,"Graphics"),
        "min_dx":   _req(min_txt,"DirectX"), "min_stor": _req(min_txt,"Storage"),
        "rec_os":   _req(rec_txt,"OS"),   "rec_cpu": _req(rec_txt,"Processor"),
        "rec_ram":  _req(rec_txt,"Memory"), "rec_gpu": _req(rec_txt,"Graphics"),
        "rec_dx":   _req(rec_txt,"DirectX"), "rec_stor": _req(rec_txt,"Storage"),
        "dlcs": dlcs,
    }

def steam_build_history(appid, count=30):
    """Query Steam's public build history endpoint and return a list of
    dicts: [{build_id, date 'YYYY-MM-DD', description, depots: {depot_id: manifest_id}}]
    sorted newest-first. No API key required, no Steam credentials. Empty list
    on any failure (offline / private app / rate-limit)."""
    if not str(appid).isdigit():
        return []
    url = f"https://api.steampowered.com/ISteamApps/GetAppBuildHistory/v1/?appid={appid}&count={int(count)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TheDarkTides-Pusher/2.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = json.loads(r.read().decode("utf-8", errors="replace"))
    except Exception:
        return []
    raw_builds = raw.get("response", {}).get("builds", {})
    out = []
    for bid, b in raw_builds.items():
        depot_map = {}
        for did, dinfo in (b.get("depots") or {}).items():
            manifests = dinfo.get("manifests", {}) if isinstance(dinfo, dict) else {}
            mid = manifests.get("public") or next(iter(manifests.values()), None) if manifests else None
            if mid:
                depot_map[str(did)] = str(mid)
        ts = b.get("timeupdated", 0)
        try:
            ts = int(ts)
        except Exception:
            ts = 0
        date = ""
        if ts > 0:
            try:
                date = time.strftime("%Y-%m-%d", time.gmtime(ts))
            except Exception:
                date = ""
        out.append({
            "build_id": str(bid),
            "date": date,
            "timeupdated": ts,
            "description": (b.get("description") or "").strip(),
            "depots": depot_map,
        })
    out.sort(key=lambda x: int(x["build_id"]) if x["build_id"].isdigit() else 0, reverse=True)
    return out

# ══════════════════════════════════════════════════════════════════════════════
# PyQt6 UI — Styles
# ══════════════════════════════════════════════════════════════════════════════
C_BG     = "#07090f"
C_CARD   = "#0d1220"
C_CARD2  = "#0a0f1e"
C_BORDER = "#1a2238"
C_ACCENT = "#1a7fe8"
C_ACCT2  = "#7c3aed"
C_TEXT   = "#e8f4ff"
C_TEXT2  = "#8090a8"
C_TEXT3  = "#3a4a5a"
C_OK     = "#22c55e"
C_ERR    = "#ef4444"
C_WARN   = "#f59e0b"

APP_QSS = f"""
QMainWindow, QWidget#root {{ background:{C_BG}; color:{C_TEXT}; }}
QWidget {{ font-family:'Segoe UI'; font-size:12px; color:{C_TEXT}; }}
QScrollArea {{ background:transparent; border:none; }}
QScrollBar:vertical {{
    background:rgba(255,255,255,.04); width:6px; border-radius:3px; margin:0;
}}
QScrollBar::handle:vertical {{
    background:rgba(26,127,232,.45); border-radius:3px; min-height:24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:none; }}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {{
    background:{C_CARD2}; border:1px solid {C_BORDER}; border-radius:8px;
    color:{C_TEXT}; padding:8px 10px; font-size:12px;
    selection-background-color:{C_ACCENT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color:rgba(26,127,232,.7); background:#0d1428;
}}
QComboBox::drop-down {{ border:none; width:20px; }}
QComboBox QAbstractItemView {{
    background:{C_CARD}; border:1px solid {C_BORDER}; color:{C_TEXT};
    selection-background-color:{C_ACCENT};
}}
QPushButton {{
    background:{C_CARD}; border:1px solid {C_BORDER}; border-radius:8px;
    color:{C_TEXT}; padding:8px 16px; font-size:12px; font-weight:600;
}}
QPushButton:hover {{ background:#141a2e; border-color:{C_ACCENT}; }}
QPushButton:pressed {{ background:#0a0f1e; }}
QPushButton:disabled {{ color:{C_TEXT3}; border-color:{C_TEXT3}; }}
QCheckBox {{ color:{C_TEXT2}; spacing:8px; background:transparent; }}
QCheckBox::indicator {{
    width:16px; height:16px; border:1px solid {C_BORDER};
    border-radius:4px; background:{C_CARD2};
}}
QCheckBox::indicator:checked {{
    background:{C_ACCENT}; border-color:{C_ACCENT};
}}
QPlainTextEdit {{ font-family:Consolas,monospace; font-size:11px; }}
QProgressBar {{
    background:rgba(255,255,255,.06); border:none; border-radius:3px; height:4px;
}}
QProgressBar::chunk {{
    background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {C_ACCENT},stop:1 {C_ACCT2});
    border-radius:3px;
}}
"""

def _card(parent=None, radius=14):
    f = QFrame(parent)
    f.setStyleSheet(f"QFrame{{background:{C_CARD};border:1px solid {C_BORDER};border-radius:{radius}px;}}")
    return f

def _lbl(text, size=10, color=C_TEXT2, bold=False):
    l = QLabel(text)
    l.setStyleSheet(f"color:{color};font-size:{size}px;{'font-weight:700;' if bold else ''}background:transparent;")
    return l

def _inp(placeholder="", min_h=36):
    e = QLineEdit(); e.setPlaceholderText(placeholder); e.setMinimumHeight(min_h)
    return e

def _btn(text, bg=C_ACCENT, fg="#fff", bold=True):
    b = QPushButton(text)
    w = "font-weight:700;" if bold else ""
    b.setStyleSheet(f"QPushButton{{background:{bg};border:none;border-radius:8px;color:{fg};padding:9px 18px;font-size:12px;{w}}}QPushButton:hover{{opacity:.85;filter:brightness(1.1);}}QPushButton:disabled{{opacity:.4;}}")
    b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    return b

def _apply_std_icon(button, icon_name, size=16):
    pix = getattr(QStyle.StandardPixmap, icon_name, None)
    if pix is None:
        return
    icon = QApplication.style().standardIcon(pix)
    if icon.isNull():
        return
    button.setIcon(icon)
    button.setIconSize(QSize(size, size))

def _window_icon():
    for rel in ("Icons/logo_d_b.png", "Icons/logo.png", "Icons/logo_w.png", "Icons/logo_w_D.png"):
        path = os.path.join(BASE, rel)
        if os.path.isfile(path):
            return QIcon(path)
    return QIcon()

def _field(label_text, widget, parent=None):
    c = QWidget(parent); c.setStyleSheet("background:transparent;")
    v = QVBoxLayout(c); v.setContentsMargins(0,0,0,0); v.setSpacing(4)
    v.addWidget(_lbl(label_text.upper(), 9, C_TEXT2, True))
    v.addWidget(widget)
    return c

def _sep(parent=None):
    f = QFrame(parent); f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet(f"background:{C_BORDER};border:none;max-height:1px;")
    return f

# ══════════════════════════════════════════════════════════════════════════════
# Worker Thread
# ══════════════════════════════════════════════════════════════════════════════
class Worker(QThread):
    log     = pyqtSignal(str)
    done    = pyqtSignal(bool, str)
    prog    = pyqtSignal(int)

    def __init__(self, fn):
        super().__init__(); self.fn = fn

    def run(self):
        # Wenn `fn` eine unbehandelte Exception wirft (z.B. AttributeError in
        # einem Dict-Access wenn die Daten von GitHub anders aussehen als
        # erwartet), wurde sie früher von QThread schweigend verschluckt —
        # der UI-Status blieb im "⏳ Lade…" stehen, das Fenster reagierte
        # aber sonst noch. Jetzt: Traceback wird ins Crash-Log geschrieben
        # UND als done(False, …) ans Main-Thread zurückgegeben, damit der
        # Push-Status-Balken den echten Fehler zeigt.
        _emitted_done = {"v": False}
        def _wrap_done(ok, msg):
            _emitted_done["v"] = True
            self.done.emit(ok, msg)
        try:
            self.fn(self.log.emit, _wrap_done, self.prog.emit)
        except Exception:
            tb = traceback.format_exc()
            try:
                sys.__stderr__.write("\n=== WORKER EXCEPTION ===\n" + tb + "\n")
                sys.__stderr__.flush()
            except Exception:
                pass
            try:
                with open(_CRASH_LOG, "a", encoding="utf-8") as fp:
                    fp.write(f"\n=== WORKER {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n{tb}\n")
            except Exception:
                pass
            # `fn` may have raised AFTER calling done(...) — only emit a
            # fallback failure if it didn't already report.
            if not _emitted_done["v"]:
                self.done.emit(False, f"Interner Fehler im Worker — siehe pusher_crash.log\n{tb.strip().splitlines()[-1]}")

# ══════════════════════════════════════════════════════════════════════════════
# DLC Item
# ══════════════════════════════════════════════════════════════════════════════
class DLCItem(QFrame):
    removed = pyqtSignal(object)

    def __init__(self, num, data=None):
        super().__init__()
        self.setStyleSheet(f"QFrame{{background:{C_CARD2};border:1px solid {C_BORDER};border-radius:10px;}}")
        lay = QVBoxLayout(self); lay.setContentsMargins(14,12,14,12); lay.setSpacing(10)
        hdr = QHBoxLayout()
        hdr.addWidget(_lbl(f"DLC #{num}", 9, C_ACCENT, True))
        hdr.addStretch()
        rm = QPushButton("✕ Entfernen")
        rm.setStyleSheet("QPushButton{background:rgba(220,50,50,.15);border:1px solid rgba(220,50,50,.25);border-radius:6px;color:#ff8080;padding:3px 10px;font-size:11px;}QPushButton:hover{background:rgba(220,50,50,.3);}")
        rm.clicked.connect(lambda: self.removed.emit(self))
        hdr.addWidget(rm); lay.addLayout(hdr)
        r1 = QHBoxLayout(); r1.setSpacing(12)
        self.name  = _inp("DLC Name"); self.desc = _inp("Beschreibung")
        r1.addWidget(_field("Name *", self.name)); r1.addWidget(_field("Beschreibung *", self.desc))
        lay.addLayout(r1)
        r2 = QHBoxLayout(); r2.setSpacing(12)
        self.price = _inp("0.00"); self.appid = _inp("App ID")
        self.typ = QComboBox(); self.typ.setMinimumHeight(36)
        self.typ.addItems(["Deluxe Edition","Season Pass","Soundtrack","Skin Pack","Story DLC","Sonstiges"])
        r2.addWidget(_field("Preis (€)", self.price)); r2.addWidget(_field("App ID", self.appid))
        r2.addWidget(_field("Typ", self.typ)); lay.addLayout(r2)
        if data:
            self.name.setText(data.get("name",""));  self.desc.setText(data.get("desc",""))
            self.price.setText(data.get("price",""));  self.appid.setText(data.get("appid",""))

    def get_data(self):
        return {"name":self.name.text().strip(), "desc":self.desc.text().strip(),
                "price":self.price.text().strip(), "appid":self.appid.text().strip(),
                "type":self.typ.currentText(), "included":True}

# ══════════════════════════════════════════════════════════════════════════════
# Version Item
# ══════════════════════════════════════════════════════════════════════════════
class VersionItem(QFrame):
    removed = pyqtSignal(object)

    def __init__(self, num):
        super().__init__()
        self.setStyleSheet(f"QFrame{{background:{C_CARD2};border:1px solid {C_BORDER};border-radius:10px;}}")
        lay = QVBoxLayout(self); lay.setContentsMargins(14,12,14,12); lay.setSpacing(10)
        hdr = QHBoxLayout()
        hdr.addWidget(_lbl(f"Version #{num}", 9, C_ACCENT, True))
        hdr.addStretch()
        rm = QPushButton("✕")
        rm.setStyleSheet("QPushButton{background:rgba(220,50,50,.15);border:1px solid rgba(220,50,50,.25);border-radius:6px;color:#ff8080;padding:3px 9px;font-size:11px;font-weight:700;}QPushButton:hover{background:rgba(220,50,50,.3);}")
        rm.clicked.connect(lambda: self.removed.emit(self)); hdr.addWidget(rm); lay.addLayout(hdr)
        r = QHBoxLayout(); r.setSpacing(12)
        self.typ = QComboBox(); self.typ.setMinimumHeight(36)
        self.typ.addItems(["B  (Build)","V  (Version)"])
        self.num_in  = _inp("z.B. 23232")
        self.lbl_in  = _inp("Label (optional)")
        self.size_in = _inp("GB")
        self.latest  = QCheckBox("Primary"); self.latest.setStyleSheet(f"color:{C_TEXT2};background:transparent;")
        r.addWidget(_field("Typ", self.typ)); r.addWidget(_field("Nummer *", self.num_in))
        r.addWidget(_field("Label", self.lbl_in)); r.addWidget(_field("GB", self.size_in))
        cw = QWidget(); cw.setStyleSheet("background:transparent;")
        cv = QVBoxLayout(cw); cv.setContentsMargins(0,0,0,0); cv.setSpacing(4)
        cv.addWidget(_lbl(" ", 9)); cv.addWidget(self.latest)
        r.addWidget(cw); lay.addLayout(r)
        self.preview = _lbl("", 10, "#5aabff")
        lay.addWidget(self.preview)
        self.num_in.textChanged.connect(self._update)
        self.typ.currentIndexChanged.connect(self._update)

    def _update(self):
        t = "B" if "B" in self.typ.currentText() else "V"
        n = self.num_in.text().strip()
        self.preview.setText(f"→  {{GameName}}_{t}_{n}.zip" if n else "")

    def get_data(self, game_name=""):
        t = "B" if "B" in self.typ.currentText() else "V"
        n = self.num_in.text().strip()
        return {"type":t, "number":n,
                "label": self.lbl_in.text().strip() or f"{t}_{n}",
                "size": float(self.size_in.text().strip() or "0"),
                "is_latest": self.latest.isChecked(),
                "manifest_folder": f"Manifests/{game_name}_{t}_{n}"}

# ══════════════════════════════════════════════════════════════════════════════
# Scrollable form page base
# ══════════════════════════════════════════════════════════════════════════════
class ScrollPage(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True); self.setFrameShape(QFrame.Shape.NoFrame)
        self._inner = QWidget(); self._inner.setObjectName("root")
        self._lay = QVBoxLayout(self._inner); self._lay.setContentsMargins(20,20,20,28); self._lay.setSpacing(16)
        self.setWidget(self._inner)

    def _card_section(self, title):
        card = _card(); v = QVBoxLayout(card); v.setContentsMargins(20,18,20,18); v.setSpacing(12)
        v.addWidget(_lbl(title, 10, C_TEXT2, True))
        v.addWidget(_sep())
        self._lay.addWidget(card)
        return v

# ══════════════════════════════════════════════════════════════════════════════
# GameCard — single row in games list
# ══════════════════════════════════════════════════════════════════════════════
class GameCard(QFrame):
    edit_clicked = pyqtSignal(str)
    move_up_clicked = pyqtSignal(str)
    move_down_clicked = pyqtSignal(str)
    def __init__(self, name, ver_count=0, appid=""):
        super().__init__()
        self._game_name = name
        self.setStyleSheet(f"QFrame{{background:{C_CARD};border:1px solid {C_BORDER};border-radius:10px;}}QFrame:hover{{border-color:rgba(26,127,232,.4);background:#0f1626;}}")
        lay = QHBoxLayout(self); lay.setContentsMargins(14,10,10,10); lay.setSpacing(12)
        info = QVBoxLayout(); info.setSpacing(2)
        self._name_lbl = QLabel(name)
        self._name_lbl.setStyleSheet(f"color:{C_TEXT};font-size:13px;font-weight:700;background:transparent;")
        sub_parts = []
        if appid: sub_parts.append(f"App ID: {appid}")
        if ver_count: sub_parts.append(f"{ver_count} Version(en)")
        sub = QLabel("  ·  ".join(sub_parts) if sub_parts else "Keine Versionsdaten")
        sub.setStyleSheet(f"color:{C_TEXT2};font-size:10px;background:transparent;")
        info.addWidget(self._name_lbl); info.addWidget(sub)
        lay.addLayout(info); lay.addStretch()
        self._up_btn = _btn("", "#10243f"); self._up_btn.setFixedWidth(38); self._up_btn.setFixedHeight(34)
        self._down_btn = _btn("", "#10243f"); self._down_btn.setFixedWidth(38); self._down_btn.setFixedHeight(34)
        _apply_std_icon(self._up_btn, "SP_ArrowUp")
        _apply_std_icon(self._down_btn, "SP_ArrowDown")
        self._up_btn.setToolTip("Spiel nach oben schieben")
        self._down_btn.setToolTip("Spiel nach unten schieben")
        self._up_btn.clicked.connect(lambda: self.move_up_clicked.emit(self._game_name))
        self._down_btn.clicked.connect(lambda: self.move_down_clicked.emit(self._game_name))
        lay.addWidget(self._up_btn); lay.addWidget(self._down_btn)
        edit_btn = _btn("Bearbeiten", "#0d2a4a"); edit_btn.setFixedWidth(138); edit_btn.setFixedHeight(34)
        _apply_std_icon(edit_btn, "SP_FileDialogDetailedView")
        edit_btn.setToolTip("Spieldaten oeffnen")
        edit_btn.clicked.connect(lambda: self.edit_clicked.emit(name))
        lay.addWidget(edit_btn)

    def set_move_state(self, can_up, can_down):
        self._up_btn.setEnabled(can_up)
        self._down_btn.setEnabled(can_down)

# ══════════════════════════════════════════════════════════════════════════════
# Page 0 — Games List (Game Manager)
# ══════════════════════════════════════════════════════════════════════════════
class GamesListPage(QWidget):
    load_game = pyqtSignal(str)
    def __init__(self, main_win):
        super().__init__(); self.setObjectName("root"); self.mw = main_win
        lay = QVBoxLayout(self); lay.setContentsMargins(0,0,0,0); lay.setSpacing(0)

        # ── Header bar ──
        hdr = QFrame(); hdr.setStyleSheet(f"QFrame{{background:{C_CARD};border-bottom:1px solid {C_BORDER};}}")
        hdr.setFixedHeight(54)
        hl = QHBoxLayout(hdr); hl.setContentsMargins(20,0,16,0); hl.setSpacing(10)
        hl.addWidget(_lbl("SPIELE  —  GAME MANAGER", 11, C_TEXT, True))
        self.status_lbl = QLabel("Nicht geladen"); self.status_lbl.setStyleSheet(f"color:{C_TEXT2};font-size:10px;background:transparent;")
        hl.addWidget(self.status_lbl); hl.addStretch()
        self.save_order_btn = _btn("Reihenfolge", "#204a16"); self.save_order_btn.setFixedHeight(34); self.save_order_btn.setFixedWidth(150)
        self.reload_btn  = _btn("Laden", "#0d2a4a"); self.reload_btn.setFixedHeight(34); self.reload_btn.setFixedWidth(110)
        self.steam_all_btn = _btn("Alle Steam Daten", "#1a4a1a"); self.steam_all_btn.setFixedHeight(34); self.steam_all_btn.setFixedWidth(170)
        self.new_btn     = _btn("Neues Spiel", "#0d4820"); self.new_btn.setFixedHeight(34); self.new_btn.setFixedWidth(140)
        _apply_std_icon(self.save_order_btn, "SP_DialogSaveButton")
        _apply_std_icon(self.reload_btn, "SP_BrowserReload")
        _apply_std_icon(self.steam_all_btn, "SP_ComputerIcon")
        _apply_std_icon(self.new_btn, "SP_FileDialogNewFolder")
        hl.addWidget(self.reload_btn); hl.addWidget(self.save_order_btn); hl.addWidget(self.steam_all_btn); hl.addWidget(self.new_btn)
        lay.addWidget(hdr)

        # ── Search bar ──
        sb = QFrame(); sb.setStyleSheet(f"QFrame{{background:{C_BG};border-bottom:1px solid {C_BORDER};}}")
        sb.setFixedHeight(44)
        sl = QHBoxLayout(sb); sl.setContentsMargins(16,6,16,6); sl.setSpacing(8)
        self.search = QLineEdit(); self.search.setPlaceholderText("Spiel suchen...")
        self.search.setStyleSheet(f"background:{C_CARD2};border:1px solid {C_BORDER};border-radius:8px;color:{C_TEXT};padding:6px 12px;font-size:12px;")
        self.search.setFixedHeight(32)
        self.search.setClearButtonEnabled(True)
        sl.addWidget(self.search); lay.addWidget(sb)

        # ── Scrollable list ──
        self._scroll = QScrollArea(); self._scroll.setWidgetResizable(True); self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._inner = QWidget(); self._inner.setObjectName("root")
        self._list_lay = QVBoxLayout(self._inner); self._list_lay.setContentsMargins(16,14,16,14); self._list_lay.setSpacing(8)
        self._list_lay.addStretch()
        self._scroll.setWidget(self._inner)
        lay.addWidget(self._scroll)

        # ── Bottom log bar ──
        log_f = QFrame(); log_f.setStyleSheet(f"QFrame{{background:{C_CARD};border-top:1px solid {C_BORDER};}}")
        log_f.setFixedHeight(80)
        ll = QVBoxLayout(log_f); ll.setContentsMargins(12,6,12,6); ll.setSpacing(4)
        ll.addWidget(_lbl("LOG", 9, C_TEXT2, True))
        self.log_box = QPlainTextEdit(); self.log_box.setReadOnly(True)
        self.log_box.setStyleSheet(f"background:transparent;border:none;color:{C_TEXT2};font-size:10px;font-family:Consolas;")
        ll.addWidget(self.log_box); lay.addWidget(log_f)

        self._prog = QProgressBar(); self._prog.setMaximumHeight(3); self._prog.setTextVisible(False); self._prog.setValue(0)
        self._prog.setStyleSheet(f"QProgressBar{{background:rgba(255,255,255,.05);border:none;border-radius:2px;}}QProgressBar::chunk{{background:{C_ACCENT};border-radius:2px;}}")
        lay.addWidget(self._prog)

        self._cards = {}
        self._ordered_games = []
        self._order_dirty = False
        self.reload_btn.clicked.connect(self.mw._load_games_list)
        self.save_order_btn.clicked.connect(self._save_order)
        self.steam_all_btn.clicked.connect(self.mw._steam_fill_all)
        self.new_btn.clicked.connect(self.mw._new_game)
        self.search.textChanged.connect(self._filter)
        self.save_order_btn.setEnabled(False)

    def set_status(self, msg, color=None):
        self.status_lbl.setText(msg)
        if color: self.status_lbl.setStyleSheet(f"color:{color};font-size:10px;background:transparent;")

    def set_progress(self, pct):
        self._prog.setValue(pct)

    def append_log(self, text):
        self.log_box.appendPlainText(text)
        self.log_box.verticalScrollBar().setValue(self.log_box.verticalScrollBar().maximum())

    def populate(self, games, cmds_data):
        self._ordered_games = [dict(g) for g in games]
        self._order_dirty = False
        self.save_order_btn.setEnabled(False)
        self._render_cards(cmds_data)
        self.set_status(f"{len(games)} Spiele geladen", C_OK)

    def _render_cards(self, cmds_data=None):
        if cmds_data is None:
            cmds_data = getattr(self.mw, "_cmds_data", {})
        for card in self._cards.values():
            card.deleteLater()
        self._cards.clear()
        while self._list_lay.count() > 0:
            item = self._list_lay.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        for idx, g in enumerate(self._ordered_games):
            name = g.get("name", "")
            appid = str(g.get("appid", ""))
            builds = cmds_data.get(name, {}).get("builds", [])
            card = GameCard(name, len(builds), appid)
            card.edit_clicked.connect(self.mw._load_game)
            card.move_up_clicked.connect(lambda game_name, delta=-1: self._move_game(game_name, delta))
            card.move_down_clicked.connect(lambda game_name, delta=1: self._move_game(game_name, delta))
            card.set_move_state(idx > 0, idx < len(self._ordered_games) - 1)
            self._list_lay.addWidget(card)
            self._cards[name] = card
        self._list_lay.addStretch()
        self._filter(self.search.text())

    def _move_game(self, name, delta):
        names = [g.get("name", "") for g in self._ordered_games]
        if name not in names:
            return
        idx = names.index(name)
        new_idx = idx + delta
        if new_idx < 0 or new_idx >= len(self._ordered_games):
            return
        self._ordered_games[idx], self._ordered_games[new_idx] = self._ordered_games[new_idx], self._ordered_games[idx]
        self._order_dirty = True
        self.save_order_btn.setEnabled(True)
        self._render_cards()
        self.set_status("Reihenfolge geaendert - jetzt speichern", C_WARN)

    def _save_order(self):
        if not self._order_dirty:
            return
        self.save_order_btn.setEnabled(False)
        self.mw._save_games_order(self._ordered_games)

    def order_saved(self, games):
        self._ordered_games = [dict(g) for g in games]
        self._order_dirty = False
        self.save_order_btn.setEnabled(False)
        self._render_cards()
        self.set_status("Reihenfolge gespeichert", C_OK)

    def order_failed(self):
        self.save_order_btn.setEnabled(True)

    def _filter(self, text):
        t = text.strip().lower()
        for name, card in self._cards.items():
            card.setVisible(not t or t in name.lower())

    def unlock_push(self):
        pass  # compatibility stub

# ══════════════════════════════════════════════════════════════════════════════
# Page 1 — Game Info
# ══════════════════════════════════════════════════════════════════════════════
class GameInfoPage(ScrollPage):
    def __init__(self):
        super().__init__()
        self._steam_data = {}
        self._manifests_path = ""
        self._logo_path = ""
        self._image_name = ""

        # ═══ PFLICHT: App ID + Dateien ═══
        req = _card(); rv = QVBoxLayout(req); rv.setContentsMargins(22,20,22,20); rv.setSpacing(16)
        hh = QHBoxLayout()
        hh.addWidget(_lbl("NEUES SPIEL HINZUFÜGEN", 11, C_TEXT, True))
        hh.addStretch()
        hh.addWidget(_lbl("App ID → Auto-Fill → Manifests & Logo → Push", 10, C_TEXT2))
        rv.addLayout(hh); rv.addWidget(_sep())

        # App ID + Auto-Fill
        id_row = QHBoxLayout(); id_row.setSpacing(10)
        self.steam_id = _inp("Steam App ID  (z.B. 2358720)"); self.steam_id.setMinimumHeight(44)
        self.steam_btn = _btn("⚡  Auto-Fill", "qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1565c0,stop:1 #0288d1)")
        self.steam_btn.setMinimumHeight(44); self.steam_btn.setFixedWidth(150)
        id_row.addWidget(self.steam_id); id_row.addWidget(self.steam_btn)
        rv.addWidget(_lbl("STEAM APP ID *", 9, C_TEXT2, True)); rv.addLayout(id_row)
        self.steam_status = QLabel("App ID eingeben → Auto-Fill befüllt Name, Publisher, Requirements und DLCs automatisch")
        self.steam_status.setWordWrap(True)
        self.steam_status.setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;")
        rv.addWidget(self.steam_status)

        rv.addWidget(_sep())

        # Size
        sz_row = QHBoxLayout(); sz_row.setSpacing(12)
        self.size = _inp("z.B. 78"); self.size.setMinimumHeight(40)
        sz_row.addWidget(_field("GRÖSSE (GB) *", self.size)); sz_row.addStretch(2)
        rv.addLayout(sz_row)

        # Manifests picker
        rv.addWidget(_lbl("MANIFESTS *  (Ordner oder ZIP)", 9, C_TEXT2, True))
        mf_row = QHBoxLayout(); mf_row.setSpacing(10)
        self.mf_lbl = _inp("Noch nichts ausgewählt…"); self.mf_lbl.setReadOnly(True); self.mf_lbl.setMinimumHeight(40)
        self.mf_btn = _btn("📂  Ordner / ZIP", "#102a42"); self.mf_btn.setMinimumHeight(40); self.mf_btn.setFixedWidth(150)
        mf_row.addWidget(self.mf_lbl); mf_row.addWidget(self.mf_btn)
        rv.addLayout(mf_row)
        self.mf_info = QLabel("")
        self.mf_info.setStyleSheet(f"color:#5aabff;font-size:10px;background:transparent;")
        rv.addWidget(self.mf_info)

        # Hubcap one-click fetch: pull manifests + keys by Steam App ID instead
        # of hand-picking a folder. Works for both "add game" (new) and
        # "update game" (re-fetch latest, old manifests/keys get cleaned out).
        hc_row = QHBoxLayout(); hc_row.setSpacing(10)
        self.hubcap_btn = _btn("🌐  Hubcap: Manifests + Keys holen (App ID)", "#10331f")
        self.hubcap_btn.setMinimumHeight(40)
        self.hubcap_key_btn = _btn("🔑", "#222a3a", bold=False)
        self.hubcap_key_btn.setFixedWidth(46); self.hubcap_key_btn.setMinimumHeight(40)
        self.hubcap_key_btn.setToolTip("Hubcap API-Key setzen / ändern")
        hc_row.addWidget(self.hubcap_btn); hc_row.addWidget(self.hubcap_key_btn)
        rv.addLayout(hc_row)
        # One-click: fetch (delete old manifest/lua) → push to GitHub, app-ready.
        self.hubcap_push_btn = _btn("⚡  Update + GitHub Push  (1-Klick)", "#1a7fe8")
        self.hubcap_push_btn.setMinimumHeight(40)
        self.hubcap_push_btn.setToolTip(
            "Holt aktuelle Manifests+Lua (löscht alte), entschlüsselt Keys und "
            "pusht alles zu GitHub — app-ready. Spiel muss geladen sein (Name + Cover).")
        rv.addWidget(self.hubcap_push_btn)
        self.hubcap_info = QLabel("")
        self.hubcap_info.setWordWrap(True)
        self.hubcap_info.setStyleSheet("color:#5fe0c0;font-size:10px;background:transparent;")
        rv.addWidget(self.hubcap_info)
        self.hubcap_btn.clicked.connect(lambda: self._fetch_hubcap(False))
        self.hubcap_push_btn.clicked.connect(lambda: self._fetch_hubcap(True))
        self.hubcap_key_btn.clicked.connect(self._set_hubcap_key)

        # Logo picker
        rv.addWidget(_lbl("LOGO / COVER *  (PNG / JPG)", 9, C_TEXT2, True))
        lo_row = QHBoxLayout(); lo_row.setSpacing(10)
        self.logo_lbl = _inp("Noch nichts ausgewählt…"); self.logo_lbl.setReadOnly(True); self.logo_lbl.setMinimumHeight(40)
        self.logo_btn = _btn("🖼  Bild wählen", "#102a42"); self.logo_btn.setMinimumHeight(40); self.logo_btn.setFixedWidth(150)
        lo_row.addWidget(self.logo_lbl); lo_row.addWidget(self.logo_btn)
        rv.addLayout(lo_row)

        self._lay.addWidget(req)

        # ═══ AUTO-FILL VORSCHAU (editierbar) ═══
        pv = _card(); pv_v = QVBoxLayout(pv); pv_v.setContentsMargins(22,18,22,18); pv_v.setSpacing(14)
        ph = QHBoxLayout()
        ph.addWidget(_lbl("VORSCHAU  —  WIRD AUTOMATISCH BEFÜLLT", 10, "#506070", True))
        ph.addWidget(_lbl("(nach Auto-Fill editierbar)", 9, C_TEXT3))
        ph.addStretch()
        pv_v.addLayout(ph); pv_v.addWidget(_sep())

        nr = QHBoxLayout(); nr.setSpacing(12)
        self.name  = _inp("Wird nach Auto-Fill befüllt…")
        self.appid = _inp("—"); self.appid.setFixedWidth(120)
        nr.addWidget(_field("Name", self.name)); nr.addWidget(_field("App ID", self.appid))
        pv_v.addLayout(nr)

        dr = QHBoxLayout(); dr.setSpacing(12)
        self.dev     = _inp("—"); self.pub = _inp("—"); self.release = _inp("—")
        dr.addWidget(_field("Developer", self.dev))
        dr.addWidget(_field("Publisher", self.pub))
        dr.addWidget(_field("Release Datum", self.release))
        pv_v.addLayout(dr)

        gr = QHBoxLayout(); gr.setSpacing(12)
        self.genres = _inp("—"); self.rating = _inp("—"); self.atr = _inp("4.9")
        gr.addWidget(_field("Genres", self.genres))
        gr.addWidget(_field("Steam Rating", self.rating))
        gr.addWidget(_field("All Time Rating", self.atr))
        pv_v.addLayout(gr)

        self.desc = QTextEdit(); self.desc.setPlaceholderText("Wird nach Auto-Fill befüllt…"); self.desc.setMaximumHeight(80)
        pv_v.addWidget(_field("Beschreibung", self.desc))

        tr = QHBoxLayout(); tr.setSpacing(12)
        self.tag1 = _inp("Action RPG"); self.tag2 = _inp(""); self.tag3 = _inp(""); self.tag4 = _inp("")
        self.quote = _inp("")
        tr.addWidget(_field("Tag 1", self.tag1))
        tr.addWidget(_field("Tag Größe", self.tag2))
        tr.addWidget(_field("Tag Rating", self.tag3))
        tr.addWidget(_field("Jahr", self.tag4))
        pv_v.addLayout(tr)
        pv_v.addWidget(_field("Kurzzitat (optional)", self.quote))

        self._lay.addWidget(pv)

        # ═══ STATUS / VERSION / EXTRA ARTWORK ═══
        # Lets the publisher mark a game as "Coming Soon" (locks the launcher's
        # download button) or "NEW" (green pill on the card grid), and pick
        # explicit capsule/header artwork that overrides the auto-resolved
        # versions on the launcher's game page.
        sx = _card(); sx_v = QVBoxLayout(sx); sx_v.setContentsMargins(22,18,22,18); sx_v.setSpacing(14)
        sx_v.addWidget(_lbl("STATUS  ·  VERSION  ·  EIGENE BILDER", 10, C_TEXT2, True))
        sx_v.addWidget(_sep())

        # Coming Soon + NEW toggles, side by side
        toggles_row = QHBoxLayout(); toggles_row.setSpacing(20)

        cs_box = QVBoxLayout(); cs_box.setSpacing(2)
        cs_top = QHBoxLayout(); cs_top.setSpacing(10)
        self.coming_soon_chk = QCheckBox("Coming Soon")
        self.coming_soon_chk.setStyleSheet(
            f"color:{C_TEXT};font-size:12px;font-weight:600;background:transparent;"
            "padding:6px 0;"
        )
        cs_top.addWidget(self.coming_soon_chk); cs_top.addStretch()
        cs_box.addLayout(cs_top)
        cs_hint = QLabel("Markiert das Spiel als 'noch nicht verfügbar'. Im Launcher wird der Download-Button gesperrt und ein orangenes COMING SOON Badge angezeigt.")
        cs_hint.setWordWrap(True)
        cs_hint.setStyleSheet(f"color:{C_TEXT3};font-size:10px;background:transparent;line-height:1.4;")
        cs_box.addWidget(cs_hint)
        toggles_row.addLayout(cs_box, 1)

        nw_box = QVBoxLayout(); nw_box.setSpacing(2)
        nw_top = QHBoxLayout(); nw_top.setSpacing(10)
        self.is_new_chk = QCheckBox("NEW Badge")
        self.is_new_chk.setStyleSheet(
            f"color:{C_TEXT};font-size:12px;font-weight:600;background:transparent;"
            "padding:6px 0;"
        )
        nw_top.addWidget(self.is_new_chk); nw_top.addStretch()
        nw_box.addLayout(nw_top)
        nw_hint = QLabel("Zeigt ein grünes NEW Pill auf der Spielkachel. Standardmäßig automatisch für 14 Tage nach dem Hinzufügen — Haken setzen für manuelles Override.")
        nw_hint.setWordWrap(True)
        nw_hint.setStyleSheet(f"color:{C_TEXT3};font-size:10px;background:transparent;line-height:1.4;")
        nw_box.addWidget(nw_hint)
        toggles_row.addLayout(nw_box, 1)

        sx_v.addLayout(toggles_row)

        # Version / Build field — wires through to game_data.json `version`
        # which the launcher reads via `gp-build` and renders next to the
        # game name on the detail page.
        ver_row = QHBoxLayout(); ver_row.setSpacing(12)
        self.version_in = _inp("z.B. v1.2.3 oder Build 16240582")
        self.version_in.setMinimumHeight(40)
        ver_row.addWidget(_field("VERSION / BUILD", self.version_in), 2)
        # Optional release-date hint for Coming Soon entries.
        self.release_hint_in = _inp("optional — z.B. Q3 2026 oder 14.06.2026")
        self.release_hint_in.setMinimumHeight(40)
        ver_row.addWidget(_field("RELEASE-HINT (für Coming Soon)", self.release_hint_in), 2)
        sx_v.addLayout(ver_row)

        # ── Steam Manifest Version (exact) ────────────────────────────────────────
        # Geht in cmds.json[name].build_id (+ buildid + build_name = "B_<id>"
        # + build_id_source + build_id_exact + je-Depot buildid/target_buildid).
        # Das Launcher-UI zeigt diesen Manifest Version als Chip ("Manifest Version 16240582")
        # auf jeder Spielkachel UND im Patch-Notes-Panel. Ohne diesen Wert
        # sind alle Update-Status-Chips leer.
        #
        # Drei Wege den Wert reinzukriegen:
        #   1. Manuell eintippen (z.B. von steamdb.info kopiert)
        #   2. "🔍 Aus Manifests lesen" → liest lokale Metadaten
        #   3. "🌐 Steam abfragen"       → fragt steamcmd.net API ab,
        #                                  matcht Depots paar-genau,
        #                                  Treffer nur wenn ALLE übereinstimmen
        sx_v.addWidget(_lbl("STEAM BUILD ID (exakt)", 9, C_TEXT2, True))
        bid_row = QHBoxLayout(); bid_row.setSpacing(10)
        self.buildid_in = _inp("z.B. 16240582  (leer lassen = nicht setzen)")
        self.buildid_in.setMinimumHeight(40)
        self.buildid_scan_btn = _btn("🔍  Aus Manifests", "#102a42")
        self.buildid_scan_btn.setMinimumHeight(40); self.buildid_scan_btn.setFixedWidth(150)
        self.buildid_scan_btn.setToolTip(
            "Liest die exakte Steam Manifest Version aus dem oben gewählten Manifests-Ordner:\n"
            "• manifest_buildids.json (von manifest-manager.py geschrieben)\n"
            "• build_id.txt / buildid.txt\n"
            "• appmanifest_*.acf mit passendem InstalledDepots-Block"
        )
        self.buildid_steam_btn = _btn("🌐  Steam abfragen", "#102a42")
        self.buildid_steam_btn.setMinimumHeight(40); self.buildid_steam_btn.setFixedWidth(170)
        self.buildid_steam_btn.setToolTip(
            "Fragt steamcmd.net nach dem aktuellen public-branch Manifest Version.\n"
            "Übernommen wird der Wert NUR wenn alle Depot-Manifests in dem\n"
            "ausgewählten Ordner exakt mit dem Steam-public-branch übereinstimmen —\n"
            "damit keine alte Manifest Version auf neuere Manifests gepappt wird."
        )
        bid_row.addWidget(self.buildid_in, 2)
        bid_row.addWidget(self.buildid_scan_btn)
        bid_row.addWidget(self.buildid_steam_btn)
        sx_v.addLayout(bid_row)
        # Status-Label zeigt die Herkunft des aktuellen Manifest Version-Werts an,
        # damit der User weiß ob es ein "lokaler exakter Match" oder ein
        # "steamcmd-public-Match" ist. Bei leerem Feld: leer.
        self.buildid_status = QLabel("")
        self.buildid_status.setWordWrap(True)
        self.buildid_status.setStyleSheet(f"color:{C_TEXT3};font-size:10px;background:transparent;line-height:1.4;")
        sx_v.addWidget(self.buildid_status)
        bid_hint = QLabel(
            "Optional — wird in cmds.json gespeichert und vom Launcher als Manifest Version-Chip "
            "auf der Spielkachel angezeigt. Bei leerem Wert wird kein Manifest Version gepusht "
            "(falls vorhanden bleibt der existierende Eintrag erhalten)."
        )
        bid_hint.setWordWrap(True)
        bid_hint.setStyleSheet(f"color:{C_TEXT3};font-size:10px;background:transparent;line-height:1.4;")
        sx_v.addWidget(bid_hint)

        sx_v.addWidget(_sep())

        # Capsule (Main Page Icon) — 600x900 portrait used on the home grid.
        sx_v.addWidget(_lbl("MAIN PAGE ICON  (capsule.png — 600×900 portrait)", 9, C_TEXT2, True))
        cap_row = QHBoxLayout(); cap_row.setSpacing(10)
        self.capsule_lbl = _inp("Optional — fällt sonst auf Logo / Steam-Library zurück")
        self.capsule_lbl.setReadOnly(True); self.capsule_lbl.setMinimumHeight(40)
        self.capsule_btn = _btn("🖼  capsule wählen", "#102a42")
        self.capsule_btn.setMinimumHeight(40); self.capsule_btn.setFixedWidth(170)
        cap_row.addWidget(self.capsule_lbl); cap_row.addWidget(self.capsule_btn)
        sx_v.addLayout(cap_row)
        self._capsule_path = ""

        # Header (Download Page Icon) — wide banner used on the detail page.
        sx_v.addWidget(_lbl("DOWNLOAD PAGE ICON  (header.jpg — wide banner)", 9, C_TEXT2, True))
        hd_row = QHBoxLayout(); hd_row.setSpacing(10)
        self.header_lbl = _inp("Optional — fällt sonst auf Steam-Hero-Image zurück")
        self.header_lbl.setReadOnly(True); self.header_lbl.setMinimumHeight(40)
        self.header_btn = _btn("🖼  header wählen", "#102a42")
        self.header_btn.setMinimumHeight(40); self.header_btn.setFixedWidth(170)
        hd_row.addWidget(self.header_lbl); hd_row.addWidget(self.header_btn)
        sx_v.addLayout(hd_row)
        self._header_path = ""

        self._lay.addWidget(sx)

        self._lay.addStretch()

        # Wire
        self.steam_btn.clicked.connect(self._do_steam)
        self.mf_btn.clicked.connect(self._pick_manifests)
        self.logo_btn.clicked.connect(self._pick_logo)
        self.capsule_btn.clicked.connect(self._pick_capsule)
        self.header_btn.clicked.connect(self._pick_header)
        # Coming Soon implies the user almost always wants the NEW badge OFF
        # (a not-yet-released title is not "new"), but we don't force it —
        # just give a gentle nudge by toggling NEW off when Coming Soon
        # flicks on. The user can still re-enable both manually.
        self.coming_soon_chk.toggled.connect(self._on_coming_soon_toggled)
        # Manifest Version-Buttons:
        #   "🔍 Aus Manifests"  → lokale Metadaten lesen (manifest_buildids.json, .acf, …)
        #   "🌐 Steam abfragen" → steamcmd.net Lookup mit exakter Depot-Match-Validierung
        self.buildid_scan_btn.clicked.connect(self._scan_build_id)
        self.buildid_steam_btn.clicked.connect(self._steam_resolve_build_id)
        # Beim manuellen Eintippen den Status zurücksetzen — wir wissen
        # nicht woher dieser Wert kommt, also keine falsche Sicherheit suggerieren.
        self.buildid_in.textChanged.connect(self._on_buildid_edited)

    def _on_coming_soon_toggled(self, on):
        if on and self.is_new_chk.isChecked():
            self.is_new_chk.setChecked(False)

    def _on_buildid_edited(self, text):
        # Wenn der User selbst tippt, ist die Quelle "manual" — kein
        # Verifizierungs-Source bekannt. Status leeren.
        if not text.strip():
            self.buildid_status.setText("")
        elif not getattr(self, "_buildid_source_auto", False):
            self.buildid_status.setText("Quelle: manuell eingegeben (nicht verifiziert)")
            self.buildid_status.setStyleSheet(
                f"color:{C_TEXT3};font-size:10px;background:transparent;line-height:1.4;"
            )
        self._buildid_source_auto = False

    def _depots_from_manifests_folder(self):
        """Helper: depots aus .manifest-Dateinamen ableiten + appid suchen
        (aus .key-Dateien oder appmanifest)."""
        path = self._manifests_path
        if not path or not os.path.isdir(path):
            return None, None, "Bitte zuerst oben einen Manifests-Ordner auswählen.\n(ZIPs werden nicht gescannt — erst entpacken.)"
        depots = []
        for fn in sorted(os.listdir(path)):
            d = parse_manifest_filename(fn)
            if d: depots.append(d)
        if not depots:
            return None, None, f"Im Ordner '{os.path.basename(path)}' wurden keine .manifest-Dateien gefunden."
        # appid raten: vom .key-Dateinamen oder vom GameInfoPage-Feld.
        appid = ""
        for fn in sorted(os.listdir(path)):
            k = parse_key_filename(fn)
            if k:
                appid = k["app"]; break
        if not appid:
            appid = self.steam_id.text().strip() or self.appid.text().strip()
        # appid in depots reinsetzen damit steamcmd-Resolver sie kennt.
        for d in depots:
            if appid:
                d.setdefault("app", appid)
        return depots, appid, ""

    def _scan_build_id(self):
        """Liest die exakte Manifest Version aus dem Manifests-Ordner via lokaler
        Metadaten (manifest_buildids.json, build_id.txt, appmanifest_*.acf)."""
        depots, appid, err = self._depots_from_manifests_folder()
        if err:
            QMessageBox.information(self, "Manifests-Ordner", err)
            return
        try:
            bid, src = resolve_build_id_full(self._manifests_path, appid, depots, allow_steamcmd=False)
        except Exception as e:
            QMessageBox.critical(self, "Scan-Fehler", f"Konnte Manifest Version nicht extrahieren:\n{e}")
            return
        if bid:
            self._buildid_source_auto = True
            self.buildid_in.setText(bid)
            self.buildid_status.setText(f"✅ Manifest Version = {bid}  ·  Quelle: {src}")
            self.buildid_status.setStyleSheet(
                f"color:{C_OK};font-size:10px;background:transparent;line-height:1.4;font-weight:600;"
            )
        else:
            self.buildid_status.setText(
                "Keine Manifest Version in lokalen Metadaten. Probier '🌐 Steam abfragen' "
                "oder lege manifest_buildids.json / build_id.txt / appmanifest_*.acf "
                "in den Manifests-Ordner."
            )
            self.buildid_status.setStyleSheet(
                f"color:{C_WARN};font-size:10px;background:transparent;line-height:1.4;"
            )

    def _steam_resolve_build_id(self):
        """Fragt steamcmd.net nach dem aktuellen public-branch Manifest Version.
        Übernimmt nur wenn ALLE unsere Depots paar-exakt mit dem Steam
        public-branch übereinstimmen — sonst sehen wir die Diskrepanz im
        Status-Label."""
        depots, appid, err = self._depots_from_manifests_folder()
        if err:
            QMessageBox.information(self, "Manifests-Ordner", err)
            return
        if not appid or not appid.isdigit():
            QMessageBox.warning(self, "App ID fehlt",
                "Für die steamcmd-Abfrage brauche ich eine numerische App ID.\n"
                "Bitte oben im Feld 'STEAM APP ID' eintragen oder eine .key Datei "
                "mit dem Format '<appid>.key' in den Manifests-Ordner legen.")
            return
        self.buildid_steam_btn.setEnabled(False)
        self.buildid_status.setText("⏳  Frage steamcmd.net ab…")
        self.buildid_status.setStyleSheet(
            f"color:{C_ACCENT};font-size:10px;background:transparent;line-height:1.4;"
        )
        def _run(log, done, prog):
            try:
                bid, src = steamcmd_resolve_buildid(appid, depots)
                done(True, json.dumps({"bid": bid, "src": src, "appid": appid}))
            except Exception as e:
                done(False, str(e))
        self._buildid_worker = Worker(_run)
        self._buildid_worker.done.connect(self._on_steam_build_id)
        self._buildid_worker.start()

    def _on_steam_build_id(self, ok, msg):
        self.buildid_steam_btn.setEnabled(True)
        if not ok:
            self.buildid_status.setText(f"❌ steamcmd-Fehler: {msg}")
            self.buildid_status.setStyleSheet(
                f"color:{C_ERR};font-size:10px;background:transparent;line-height:1.4;"
            )
            return
        try:
            d = json.loads(msg)
        except Exception:
            d = {}
        bid = str(d.get("bid") or "").strip()
        src = str(d.get("src") or "").strip()
        appid = str(d.get("appid") or "").strip()
        if bid:
            self._buildid_source_auto = True
            self.buildid_in.setText(bid)
            self.buildid_status.setText(f"✅ Manifest Version = {bid}  ·  Quelle: {src}  (App {appid})")
            self.buildid_status.setStyleSheet(
                f"color:{C_OK};font-size:10px;background:transparent;line-height:1.4;font-weight:600;"
            )
        else:
            self.buildid_status.setText(
                f"❌ Keine Übereinstimmung mit steamcmd public-branch für App {appid}.\n"
                f"Die Manifests passen nicht zum aktuellen Steam-public-Stand. "
                f"Manifest Version NICHT übernommen, um keinen falschen Wert zu pushen. "
                f"Tipp: Manifest Version manuell von steamdb.info → App → Builds eintragen."
            )
            self.buildid_status.setStyleSheet(
                f"color:{C_WARN};font-size:10px;background:transparent;line-height:1.4;"
            )

    def _pick_capsule(self):
        # Default to ui/assets/<game>/ if it already exists, otherwise BASE.
        start = ASSETS_DIR if os.path.isdir(ASSETS_DIR) else BASE
        path, _ = QFileDialog.getOpenFileName(
            self, "Main Page Icon (capsule) wählen", start,
            "Bilder (*.png *.jpg *.jpeg *.webp)"
        )
        if path:
            self._capsule_path = path
            self.capsule_lbl.setText(os.path.basename(path))

    def _pick_header(self):
        start = ASSETS_DIR if os.path.isdir(ASSETS_DIR) else BASE
        path, _ = QFileDialog.getOpenFileName(
            self, "Download Page Icon (header) wählen", start,
            "Bilder (*.png *.jpg *.jpeg *.webp)"
        )
        if path:
            self._header_path = path
            self.header_lbl.setText(os.path.basename(path))

    # Convenience accessors so _push_game can read the new state. Kept as
    # plain getters so existing call-sites remain unchanged.
    def is_coming_soon(self):  return bool(self.coming_soon_chk.isChecked())
    def is_marked_new(self):   return bool(self.is_new_chk.isChecked())
    def get_version(self):     return self.version_in.text().strip()
    def get_release_hint(self):return self.release_hint_in.text().strip()
    def get_capsule_path(self):return self._capsule_path
    def get_header_path(self): return self._header_path
    def get_build_id(self):    return self.buildid_in.text().strip()
    # Symmetrisches Setter-Paar das `_on_game_loaded` aufrufen kann, damit
    # ein geladenes Spiel sein gespeichertes Manifest Version wieder im Feld sieht.
    def set_build_id(self, value):
        try: self.buildid_in.setText(str(value or ""))
        except Exception: pass

    def _pick_manifests(self):
        path = QFileDialog.getExistingDirectory(self, "Manifests-Ordner wählen", BASE)
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Manifests ZIP wählen", BASE, "ZIP (*.zip)")
        if path:
            self._manifests_path = path
            name = os.path.basename(path)
            self.mf_lbl.setText(name)
            is_zip = path.lower().endswith(".zip")
            # Compute the GitHub target. ZIPs get unpacked first; folders are
            # pushed file-by-file; both end up under Manifests/<folder name>/
            # with the "Manifests and Keys" suffix preserved (or appended if
            # the user named their zip without it).
            stem = os.path.splitext(name)[0] if is_zip else name
            target_folder = stem if "Manifests and Keys" in stem else f"{stem} Manifests and Keys"
            if is_zip and os.path.isfile(path):
                kb = os.path.getsize(path) // 1024
                self.mf_info.setText(f"ZIP wird entpackt  →  Manifests/{target_folder}/  ({kb} KB)")
            else:
                self.mf_info.setText(f"Ordner  →  Manifests/{target_folder}/  (einzelne .manifest/.key Dateien)")

    # ── Hubcap: fetch manifests + keys by App ID ────────────────────────────
    def _set_hubcap_key(self):
        cur = load_hubcap_key()
        key, ok = QInputDialog.getText(
            self, "Hubcap API-Key",
            "API-Key (beginnt mit smm_…):\nWird lokal gespeichert, NICHT zu GitHub gepusht.",
            QLineEdit.EchoMode.Normal, cur)
        if ok:
            save_hubcap_key(key.strip())
            self.hubcap_info.setText("✅  API-Key gespeichert." if key.strip()
                                     else "API-Key geleert.")

    def _fetch_hubcap(self, one_click=False):
        if _hubcap is None:
            QMessageBox.critical(self, "Hubcap",
                f"hubcap.py konnte nicht geladen werden:\n{_hubcap_import_error}\n\n"
                f"Erwartet unter: {os.path.join(BASE, 'tools', 'hubcap.py')}")
            return
        appid = (self.steam_id.text().strip() or self.appid.text().strip())
        if not appid.isdigit():
            QMessageBox.warning(self, "App ID fehlt",
                "Bitte oben eine numerische Steam App ID eintragen "
                "(Feld 'STEAM APP ID').")
            return
        key = load_hubcap_key()
        if not key:
            self._set_hubcap_key()
            key = load_hubcap_key()
            if not key:
                return
        name_hint = self.name.text().strip()
        branch = "public"
        # Only arm the one-click chain once we're actually about to start the
        # worker — so an early return above never leaves a stale flag that would
        # make a later plain fetch push unexpectedly.
        self._hubcap_oneclick = bool(one_click)
        self.hubcap_btn.setEnabled(False)
        if getattr(self, "hubcap_push_btn", None) is not None:
            self.hubcap_push_btn.setEnabled(False)
        self.hubcap_info.setText("⏳  Lade Manifests + Keys von Hubcap…"
                                 + ("  (danach Auto-Push)" if one_click else ""))

        def _run(log, done, prog):
            try:
                zip_bytes, lua = _hubcap.fetch_bundle(appid, key, branch=branch)
                gname = name_hint or _hubcap.lua_game_name(lua) or appid
                folder = re.sub(r'[<>:"/\\|?*]+', "_", gname).strip(" .") or appid
                if "Manifests and Keys" not in folder:
                    folder = f"{folder} Manifests and Keys"
                dest = os.path.join(HUBCAP_DIR, folder)
                meta = _hubcap.write_bundle(appid, zip_bytes, lua, dest,
                                            clean=True, log=log)
                meta["dest"] = dest
                done(True, json.dumps(meta))
            except Exception as e:
                done(False, str(e))

        self._hubcap_worker = Worker(_run)
        self._hubcap_worker.done.connect(self._on_hubcap_done)
        self._hubcap_worker.start()

    def _on_hubcap_done(self, ok, msg):
        oneclick = getattr(self, "_hubcap_oneclick", False)
        self._hubcap_oneclick = False
        self.hubcap_btn.setEnabled(True)
        if getattr(self, "hubcap_push_btn", None) is not None:
            self.hubcap_push_btn.setEnabled(True)
        if not ok:
            self.hubcap_info.setText(f"❌  {msg}")
            return
        try:
            meta = json.loads(msg)
        except Exception:
            meta = {}
        dest = meta.get("dest", "")
        if dest:
            self._manifests_path = dest
            base = os.path.basename(dest)
            self.mf_lbl.setText(base)
            self.mf_info.setText(
                f"Ordner  →  Manifests/{base}/  "
                f"({meta.get('depot_count', 0)} Manifests + Keys, via Hubcap)")
        if not self.name.text().strip() and meta.get("game_name"):
            self.name.setText(meta["game_name"])
        if not self.appid.text().strip() and meta.get("appid"):
            self.appid.setText(meta["appid"])
        miss = meta.get("missing_keys") or []
        warn = f"   ⚠ {len(miss)} Depot(s) ohne Key: {', '.join(miss)}" if miss else ""
        self.hubcap_info.setText(
            f"✅  {meta.get('game_name', '') or 'App ' + str(meta.get('appid',''))} — "
            f"{meta.get('depot_count', 0)} Depots geladen.  "
            + ("Pushe zu GitHub…" if oneclick else "Jetzt Manifest Version scannen & pushen.")
            + warn)
        # One-click: chain straight into the existing GitHub push (which handles
        # stale-file deletion + cmds.json + Manifest Version auto-scan itself).
        if oneclick:
            mw = getattr(self, "_main_win", None)
            if mw is not None and hasattr(mw, "_push_game"):
                mw._push_game()
            else:
                QMessageBox.information(self, "Push",
                    "Manifests geladen. Bitte 'Push Game' klicken.")

    def _pick_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Logo / Cover wählen", ICONS_DIR if os.path.isdir(ICONS_DIR) else BASE,
                                               "Bilder (*.png *.jpg *.jpeg *.webp)")
        if path:
            self._logo_path = path
            name = os.path.basename(path)
            self._image_name = name
            self.logo_lbl.setText(name)
            # Auto-set the image filename in name field hint
            if not self.name.text() or self.name.text() == "Wird nach Auto-Fill befüllt…":
                stem = os.path.splitext(name)[0]
                self.name.setPlaceholderText(stem)

    def _set_status(self, msg, kind="info"):
        colors = {"ok":C_OK, "err":C_ERR, "info":C_TEXT2, "loading":C_ACCENT}
        self.steam_status.setStyleSheet(f"color:{colors.get(kind,C_TEXT2)};font-size:11px;background:transparent;")
        self.steam_status.setText(msg)

    def _do_steam(self):
        appid = self.steam_id.text().strip()
        if not appid: self._set_status("App ID eingeben!", "err"); return
        self.steam_btn.setEnabled(False); self._set_status("⏳  Lade Steam Daten…", "loading")
        def _run(log, done, prog):
            try:
                g = steam_lookup(appid)
                done(True, json.dumps(g))
            except Exception as e:
                done(False, str(e))
        self._w = Worker(_run)
        self._w.done.connect(self._on_steam)
        self._w.start()

    def _on_steam(self, ok, msg):
        self.steam_btn.setEnabled(True)
        if not ok: self._set_status(f"❌  {msg}", "err"); return
        g = json.loads(msg)
        self._steam_data = g
        # Immediately propagate to requirements + DLCs pages via main window
        if hasattr(self, '_main_win'):
            self._main_win._apply_steam_data()
        def sv(w, v):
            if not v: return
            if isinstance(w, QTextEdit): w.setPlainText(v)
            else: w.setText(v)
        sv(self.name,    g.get("name",""))
        sv(self.appid,   self.steam_id.text().strip())
        sv(self.desc,    g.get("desc",""))
        sv(self.dev,     g.get("developer",""))
        sv(self.pub,     g.get("publisher",""))
        sv(self.release, g.get("release",""))
        sv(self.genres,  g.get("genres",""))
        sv(self.tag4,    g.get("release_year",""))
        ndlc = len(g.get("dlcs",[]))
        self._set_status(f"✅  {g.get('name','')}  —  {ndlc} DLC(s), Requirements und Publisher wurden befüllt.", "ok")

    def get_manifests_path(self): return self._manifests_path
    def get_logo_path(self):      return self._logo_path

    def get_steam_dlcs(self):
        return self._steam_data.get("dlcs",[])

    def get_steam_reqs(self):
        g = self._steam_data
        return {k:g.get(k,"") for k in ["min_os","min_cpu","min_ram","min_gpu","min_dx","min_stor",
                                          "rec_os","rec_cpu","rec_ram","rec_gpu","rec_dx","rec_stor"]}

    def get_data(self):
        logo_name = self._image_name or (os.path.basename(self._logo_path) if self._logo_path else "")
        return {
            "name":      self.name.text().strip(),
            "image":     logo_name,
            "developer": self.dev.text().strip(),
            "publisher": self.pub.text().strip(),
            "release":   self.release.text().strip(),
            "size":      self.size.text().strip(),
            "rating":    self.rating.text().strip(),
            "appid":     self.appid.text().strip(),
            "genres":    self.genres.text().strip(),
            "atr":       self.atr.text().strip(),
            "desc":      self.desc.toPlainText().strip(),
            "tag1":      self.tag1.text().strip(),
            "tag2":      self.tag2.text().strip(),
            "tag3":      self.tag3.text().strip(),
            "tag4":      self.tag4.text().strip(),
            "quote":     self.quote.text().strip(),
        }

# ══════════════════════════════════════════════════════════════════════════════
# Page 2 — PC Requirements
# ══════════════════════════════════════════════════════════════════════════════
class RequirementsPage(ScrollPage):
    def __init__(self):
        super().__init__()
        for section, prefix, color in [("MINIMUM", "min", C_WARN), ("EMPFOHLEN", "rec", C_OK)]:
            card = _card(); v = QVBoxLayout(card); v.setContentsMargins(20,18,20,18); v.setSpacing(12)
            v.addWidget(_lbl(section, 10, color, True)); v.addWidget(_sep())
            r1 = QHBoxLayout(); r1.setSpacing(12)
            os_  = _inp("Windows 10 64-bit"); cpu_ = _inp("Intel Core i7-9700")
            r1.addWidget(_field("OS", os_)); r1.addWidget(_field("CPU", cpu_)); v.addLayout(r1)
            r2 = QHBoxLayout(); r2.setSpacing(12)
            ram_ = _inp("16 GB RAM"); gpu_ = _inp("NVIDIA GeForce RTX 2060")
            r2.addWidget(_field("RAM", ram_)); r2.addWidget(_field("GPU", gpu_)); v.addLayout(r2)
            r3 = QHBoxLayout(); r3.setSpacing(12)
            dx_  = _inp("Version 12"); stor_= _inp("130 GB SSD")
            r3.addWidget(_field("DirectX", dx_)); r3.addWidget(_field("Storage", stor_)); v.addLayout(r3)
            setattr(self, f"{prefix}_os", os_); setattr(self, f"{prefix}_cpu", cpu_)
            setattr(self, f"{prefix}_ram", ram_); setattr(self, f"{prefix}_gpu", gpu_)
            setattr(self, f"{prefix}_dx", dx_); setattr(self, f"{prefix}_stor", stor_)
            self._lay.addWidget(card)
        self._lay.addStretch()

    def fill(self, data):
        for k, v in data.items():
            w = getattr(self, k, None)
            if w and v: w.setText(v)

    def get_data(self):
        def g(k): return getattr(self,k).text().strip()
        return {
            "min_req": {"os":g("min_os"),"cpu":g("min_cpu"),"ram":g("min_ram"),
                        "gpu":g("min_gpu"),"directx":g("min_dx"),"storage":g("min_stor")},
            "rec_req": {"os":g("rec_os"),"cpu":g("rec_cpu"),"ram":g("rec_ram"),
                        "gpu":g("rec_gpu"),"directx":g("rec_dx"),"storage":g("rec_stor")},
        }

# ══════════════════════════════════════════════════════════════════════════════
# Page 3 — DLCs
# ══════════════════════════════════════════════════════════════════════════════
class DLCsPage(ScrollPage):
    def __init__(self):
        super().__init__()
        self._items = []; self._count = 0
        hdr = QHBoxLayout()
        hdr.addWidget(_lbl("DLC / PACKS", 10, C_TEXT2, True))
        hdr.addStretch()
        self.add_btn = _btn("+ DLC hinzufügen", "#1a2e4a")
        self.add_btn.setFixedWidth(160)
        self.add_btn.clicked.connect(self.add_dlc)
        hdr.addWidget(self.add_btn)
        self._lay.addLayout(hdr)
        self._container = QWidget(); self._container.setStyleSheet("background:transparent;")
        self._c_lay = QVBoxLayout(self._container); self._c_lay.setContentsMargins(0,0,0,0); self._c_lay.setSpacing(10)
        self._lay.addWidget(self._container)
        self._lay.addStretch()

    def add_dlc(self, data=None):
        self._count += 1
        item = DLCItem(self._count, data)
        item.removed.connect(self._remove)
        self._items.append(item)
        self._c_lay.addWidget(item)

    def _remove(self, item):
        self._items.remove(item); item.deleteLater()

    def clear_all(self):
        for it in list(self._items): it.deleteLater()
        self._items.clear(); self._count = 0

    def fill(self, dlcs):
        self.clear_all()
        for d in dlcs: self.add_dlc(d)

    def get_data(self):
        return [it.get_data() for it in self._items if it.get_data().get("name")]

# ══════════════════════════════════════════════════════════════════════════════
# Page 4 — Versions & Builds
# ══════════════════════════════════════════════════════════════════════════════
class VersionsPage(ScrollPage):
    def __init__(self):
        super().__init__()
        self._items = []; self._count = 0
        self._appid_provider = lambda: ""  # set externally by MainWindow
        hdr = QHBoxLayout()
        hdr.addWidget(_lbl("VERSIONEN & BUILDS", 10, C_TEXT2, True))
        hdr.addStretch()
        self.history_btn = _btn("📜  Steam-History laden", "#1c3258")
        self.history_btn.setFixedWidth(190)
        self.history_btn.setToolTip("Holt alle Build-IDs der letzten Versionen direkt von Steam und füllt die Liste")
        self.history_btn.clicked.connect(self._load_steam_history)
        hdr.addWidget(self.history_btn)
        self.add_btn = _btn("+ Version / Build", "#1a2e4a")
        self.add_btn.setFixedWidth(160)
        self.add_btn.clicked.connect(self.add_version)
        hdr.addWidget(self.add_btn)
        self._lay.addLayout(hdr)
        info = _card()
        iv = QVBoxLayout(info); iv.setContentsMargins(16,12,16,12)
        iv.addWidget(_lbl("Format: {Spielname}_{B|V}_{Nummer}.zip  →  z.B.  Black Myth Wu Kong_B_23232.zip", 10, "#5aabff"))
        self._lay.addWidget(info)
        self.history_status = QLabel("")
        self.history_status.setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;")
        self.history_status.setWordWrap(True)
        self._lay.addWidget(self.history_status)
        self._container = QWidget(); self._container.setStyleSheet("background:transparent;")
        self._c_lay = QVBoxLayout(self._container); self._c_lay.setContentsMargins(0,0,0,0); self._c_lay.setSpacing(10)
        self._lay.addWidget(self._container)
        self._lay.addStretch()

    def add_version(self, data=None):
        self._count += 1
        item = VersionItem(self._count)
        item.removed.connect(self._remove)
        if data:
            t = data.get("type","B")
            item.typ.setCurrentIndex(0 if t=="B" else 1)
            item.num_in.setText(str(data.get("number",data.get("build_id",""))))
            item.lbl_in.setText(data.get("label",""))
            item.size_in.setText(str(data.get("size","") or ""))
            if data.get("is_latest"): item.latest.setChecked(True)
            item._update()
        self._items.append(item)
        self._c_lay.addWidget(item)

    def fill(self, builds):
        for it in list(self._items): it.deleteLater()
        self._items.clear(); self._count = 0
        for b in (builds or []):
            self.add_version(b)

    def _remove(self, item):
        self._items.remove(item); item.deleteLater()

    def get_data(self, game_name=""):
        return [it.get_data(game_name) for it in self._items if it.num_in.text().strip()]

    def set_appid_provider(self, fn):
        """MainWindow calls this so the History button knows which appid to query."""
        self._appid_provider = fn

    def _load_steam_history(self):
        """Fetch the public Steam build history for the current appid and append
        each historical build as a new VersionItem. The newest gets is_latest=true.
        Existing entries are kept, duplicates (same build_id) are skipped."""
        appid = (self._appid_provider() or "").strip()
        if not appid or not appid.isdigit():
            self.history_status.setStyleSheet(f"color:{C_ERR};font-size:11px;background:transparent;")
            self.history_status.setText("⚠  Erst gültige Steam App ID eingeben (Tab „Spiel-Info“).")
            return
        self.history_status.setStyleSheet(f"color:{C_ACCENT};font-size:11px;background:transparent;")
        self.history_status.setText(f"⏳  Lade Build-History für AppID {appid} …")
        QApplication.processEvents()
        try:
            builds = steam_build_history(appid, count=30)
        except Exception as ex:
            self.history_status.setStyleSheet(f"color:{C_ERR};font-size:11px;background:transparent;")
            self.history_status.setText(f"❌  Fehler: {ex}")
            return
        if not builds:
            self.history_status.setStyleSheet(f"color:{C_ERR};font-size:11px;background:transparent;")
            self.history_status.setText("⚠  Keine Builds gefunden (private App oder Steam blockt).")
            return
        existing = {it.num_in.text().strip() for it in self._items if it.num_in.text().strip()}
        added = 0; skipped = 0
        # Newest first — Steam returns by build_id desc; first entry = Latest.
        for idx, b in enumerate(builds):
            bid = str(b.get("build_id", "")).strip()
            if not bid:
                continue
            if bid in existing:
                skipped += 1
                continue
            label = b.get("description") or ""
            if not label and b.get("date"):
                label = f"Patch {b['date']}"
            self.add_version({
                "type": "B",
                "number": bid,
                "label": label,
                "size": "",
                "is_latest": (idx == 0 and not existing),
            })
            added += 1
        self.history_status.setStyleSheet(f"color:{C_OK};font-size:11px;background:transparent;")
        self.history_status.setText(f"✅  {added} Builds hinzugefügt ({skipped} bereits vorhanden) — AppID {appid}")

# ══════════════════════════════════════════════════════════════════════════════
# Page 5 — ZIP Upload
# ══════════════════════════════════════════════════════════════════════════════
class ZipUploadPage(QWidget):
    def __init__(self, main_win):
        super().__init__(); self.setObjectName("root"); self.mw = main_win
        lay = QVBoxLayout(self); lay.setContentsMargins(20,20,20,20); lay.setSpacing(14)

        card = _card(); v = QVBoxLayout(card); v.setContentsMargins(20,18,20,18); v.setSpacing(14)
        v.addWidget(_lbl("ZIP → GITHUB", 10, C_TEXT2, True)); v.addWidget(_sep())
        info = QLabel("1.  zip_and_push.bat ausführen  →  erstellt die ZIP lokal\n"
                       "2.  ZIP hier auswählen  →  wird zu  Manifests/{dateiname}  gepusht")
        info.setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;line-height:1.7;")
        v.addWidget(info)

        pick_row = QHBoxLayout(); pick_row.setSpacing(10)
        self.zip_path = _inp("Keine ZIP ausgewählt…"); self.zip_path.setReadOnly(True)
        self.zip_pick = _btn("📂  ZIP wählen", "#1a3a5a")
        self.zip_pick.setFixedWidth(140)
        pick_row.addWidget(self.zip_path); pick_row.addWidget(self.zip_pick); v.addLayout(pick_row)

        self.zip_info = QLabel("")
        self.zip_info.setStyleSheet(f"color:#5aabff;font-size:11px;font-family:Consolas;background:transparent;")
        v.addWidget(self.zip_info)
        self.zip_prog = QProgressBar(); self.zip_prog.setMaximumHeight(4); self.zip_prog.setTextVisible(False); self.zip_prog.setValue(0)
        v.addWidget(self.zip_prog)
        self.push_zip_btn = _btn("📦  ZIP zu GitHub pushen", "#0d4878")
        self.push_zip_btn.setMinimumHeight(46)
        v.addWidget(self.push_zip_btn)
        self.zip_status = QLabel(""); self.zip_status.setWordWrap(True)
        self.zip_status.setStyleSheet(f"color:{C_TEXT2};font-size:12px;background:transparent;")
        v.addWidget(self.zip_status)
        lay.addWidget(card); lay.addStretch()

        self.zip_pick.clicked.connect(self._pick_zip)
        self.push_zip_btn.clicked.connect(self._push)
        self._zip_file = None

    def _pick_zip(self):
        path, _ = QFileDialog.getOpenFileName(self, "ZIP auswählen", BASE, "ZIP (*.zip)")
        if path:
            self._zip_file = path
            name = os.path.basename(path)
            kb   = os.path.getsize(path) // 1024
            self.zip_path.setText(name)
            self.zip_info.setText(f"→  Manifests/{name}   ({kb} KB)")

    def _set_status(self, msg, kind="info"):
        c = {C_OK:"ok",C_ERR:"err",C_ACCENT:"loading"}.get(kind, kind)
        colors = {"ok":C_OK,"err":C_ERR,"loading":C_ACCENT,"info":C_TEXT2}
        self.zip_status.setStyleSheet(f"color:{colors.get(kind,C_TEXT2)};font-size:12px;background:transparent;")
        self.zip_status.setText(msg)

    def _push(self):
        if not self._zip_file: self._set_status("❌  Keine ZIP ausgewählt", "err"); return
        pat = self.mw.get_token()
        if not pat: self._set_status("❌  GitHub Token fehlt", "err"); return
        self.push_zip_btn.setEnabled(False); self._set_status("⏳  Pushe…", "loading")
        self.zip_prog.setValue(10)
        zip_name = os.path.basename(self._zip_file)
        zip_path = self._zip_file
        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                with open(zip_path,"rb") as f: data = f.read()
                mb = len(data)/1_048_576
                log(f"📦  {zip_name}  ({mb:.1f} MB) — pushe zu GitHub…")
                if mb > 50:
                    done(False, f"❌  Datei zu groß ({mb:.0f} MB) — GitHub API Limit: 50 MB")
                    return
                gh.push(f"Manifests/{zip_name}", data, f"Add {zip_name}")
                done(True, f"✅  {zip_name} ({mb:.1f} MB) → Manifests/{zip_name}")
            except Exception as e:
                done(False, f"❌  {e}")
        self._w = Worker(_run)
        self._w.done.connect(lambda ok,msg: (self.push_zip_btn.setEnabled(True),
                                              self.zip_prog.setValue(100 if ok else 0),
                                              self._set_status(msg, "ok" if ok else "err")))
        self._w.start()

# ══════════════════════════════════════════════════════════════════════════════
# Page 6 — Icons Upload
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
# AssetsPage — game-page artwork (capsule / header / logo) → assets/<Folder>/
# ══════════════════════════════════════════════════════════════════════════════
class AssetsPage(QWidget):
    """Bulk-upload game artwork from a local `assets/` mirror to GitHub.

    Layout: top row = "Push ALL assets" big button (parallel upload, 6 workers).
    Bottom = per-game picker for individual `capsule.png` (Main Page Icon) +
    `header.jpg` (Download Page Icon) + `logo.png` overrides.
    """
    def __init__(self, main_win):
        super().__init__(); self.setObjectName("root"); self.mw = main_win
        lay = QVBoxLayout(self); lay.setContentsMargins(20,20,20,20); lay.setSpacing(14)

        # ── Header / hint card ──
        head = _card(); hv = QVBoxLayout(head); hv.setContentsMargins(20,18,20,18); hv.setSpacing(10)
        hv.addWidget(_lbl("GAME ASSETS  →  GITHUB", 10, C_TEXT2, True)); hv.addWidget(_sep())
        hv.addWidget(_lbl(
            f"Lokaler Ordner:  {ASSETS_DIR}",
            10, C_TEXT2, False))
        hv.addWidget(_lbl(
            "Erwartete Struktur:  assets/<SpielOrdner>/{capsule,header,logo}.{png,jpg,webp}",
            10, C_TEXT3, False))
        hv.addWidget(_lbl(
            "Wird auf GitHub unter dem GLEICHEN Pfad abgelegt — der Launcher zieht sie automatisch.",
            10, C_TEXT3, False))
        lay.addWidget(head)

        # ── Bulk upload card ──
        bulk = _card(); bv = QVBoxLayout(bulk); bv.setContentsMargins(20,18,20,18); bv.setSpacing(12)
        bv.addWidget(_lbl("ALLE ASSETS HOCHLADEN", 10, C_ACCENT, True))
        bv.addWidget(_sep())

        info_row = QHBoxLayout(); info_row.setSpacing(14)
        self.scan_lbl = _lbl("Noch nicht gescannt.", 11, C_TEXT2, False)
        self.scan_btn = _btn("Scannen", "#143a64"); self.scan_btn.setFixedWidth(130)
        _apply_std_icon(self.scan_btn, "SP_BrowserReload")
        info_row.addWidget(self.scan_lbl, 1); info_row.addWidget(self.scan_btn)
        bv.addLayout(info_row)

        # Worker count selector — lets the user dial up speed if the GitHub
        # API is happy, or back off if uploads start failing.
        wrk_row = QHBoxLayout(); wrk_row.setSpacing(10)
        self.workers_combo = QComboBox(); self.workers_combo.setMinimumHeight(34)
        self.workers_combo.addItems(["2 (langsam)", "4", "6 (Standard)", "8", "10", "12 (riskant)"])
        self.workers_combo.setCurrentIndex(2)
        wrk_row.addWidget(_field("Parallele Uploads", self.workers_combo))
        self.skip_existing_chk = QCheckBox("Bereits hochgeladene Dateien überspringen (schnell)")
        self.skip_existing_chk.setChecked(False)
        self.skip_existing_chk.setStyleSheet(f"color:{C_TEXT2};background:transparent;")
        wrk_row.addWidget(self.skip_existing_chk, 1)
        bv.addLayout(wrk_row)

        self.bulk_log = QPlainTextEdit(); self.bulk_log.setReadOnly(True); self.bulk_log.setMinimumHeight(180)
        bv.addWidget(self.bulk_log)
        self.bulk_prog = QProgressBar(); self.bulk_prog.setMaximumHeight(4); self.bulk_prog.setTextVisible(False)
        bv.addWidget(self.bulk_prog)

        push_row = QHBoxLayout(); push_row.setSpacing(10)
        self.push_all_btn = _btn("ALLE ASSETS pushen",
                                 f"qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {C_ACCENT},stop:1 {C_ACCT2})")
        self.push_all_btn.setMinimumHeight(46)
        _apply_std_icon(self.push_all_btn, "SP_DialogApplyButton")
        self.bat_btn = _btn("BAT erstellen", "#1a3a5a"); self.bat_btn.setFixedWidth(170)
        _apply_std_icon(self.bat_btn, "SP_FileIcon")
        self.bat_btn.setToolTip("Erzeugt upload_all_assets.bat — kann ohne diese App per Doppelklick gestartet werden.")
        push_row.addWidget(self.push_all_btn, 1); push_row.addWidget(self.bat_btn)
        bv.addLayout(push_row)

        self.bulk_status = _lbl("", 12, C_TEXT2, False); self.bulk_status.setWordWrap(True)
        bv.addWidget(self.bulk_status)
        lay.addWidget(bulk)

        # ── Per-game upload card ──
        per = _card(); pv = QVBoxLayout(per); pv.setContentsMargins(20,18,20,18); pv.setSpacing(12)
        pv.addWidget(_lbl("EINZELNES SPIEL  ·  Main Page Icon (capsule)  +  Download Page Icon (header)", 10, C_ACCENT, True))
        pv.addWidget(_sep())

        # Game folder name (e.g. "LEGO_Batman_Legacy_of_the_Dark_Knight").
        # You can type the real Steam name too; push normalizes it exactly
        # like the launcher.
        self.game_folder_in = _inp("z.B. LEGO® Batman™: Legacy of the Dark Knight  oder  LEGO_Batman_Legacy_of_the_Dark_Knight")
        pv.addWidget(_field("Spielordner", self.game_folder_in))

        # Capsule (Main Page Icon)
        cap_row = QHBoxLayout(); cap_row.setSpacing(10)
        self.cap_path = _inp("Keine Datei ausgewählt…"); self.cap_path.setReadOnly(True)
        self.cap_pick = _btn("capsule wählen", "#1a3a5a"); self.cap_pick.setFixedWidth(170)
        _apply_std_icon(self.cap_pick, "SP_DialogOpenButton")
        cap_row.addWidget(self.cap_path, 1); cap_row.addWidget(self.cap_pick)
        pv.addWidget(_field("MAIN PAGE ICON  (capsule)", self._wrap_row(cap_row)))

        # Header (Download Page Icon)
        hd_row = QHBoxLayout(); hd_row.setSpacing(10)
        self.hd_path = _inp("Keine Datei ausgewählt…"); self.hd_path.setReadOnly(True)
        self.hd_pick = _btn("header wählen", "#1a3a5a"); self.hd_pick.setFixedWidth(170)
        _apply_std_icon(self.hd_pick, "SP_DialogOpenButton")
        hd_row.addWidget(self.hd_path, 1); hd_row.addWidget(self.hd_pick)
        pv.addWidget(_field("DOWNLOAD PAGE ICON  (header)", self._wrap_row(hd_row)))

        # Logo (optional)
        lg_row = QHBoxLayout(); lg_row.setSpacing(10)
        self.lg_path = _inp("Optional — transparentes Logo überlagert das Banner"); self.lg_path.setReadOnly(True)
        self.lg_pick = _btn("logo wählen", "#1a3a5a"); self.lg_pick.setFixedWidth(170)
        _apply_std_icon(self.lg_pick, "SP_DialogOpenButton")
        lg_row.addWidget(self.lg_path, 1); lg_row.addWidget(self.lg_pick)
        pv.addWidget(_field("LOGO  (optional)", self._wrap_row(lg_row)))

        self.push_one_btn = _btn("Auswahl für dieses Spiel pushen", "#0d4878")
        self.push_one_btn.setMinimumHeight(46)
        _apply_std_icon(self.push_one_btn, "SP_DialogApplyButton")
        pv.addWidget(self.push_one_btn)

        self.one_status = _lbl("", 12, C_TEXT2, False); self.one_status.setWordWrap(True)
        pv.addWidget(self.one_status)
        lay.addWidget(per); lay.addStretch()

        # ── Wiring ──
        self._cap_file = ""
        self._hd_file  = ""
        self._lg_file  = ""
        self._scanned_pairs = []

        self.scan_btn.clicked.connect(self._scan)
        self.cap_pick.clicked.connect(lambda: self._pick_one("capsule"))
        self.hd_pick.clicked.connect(lambda: self._pick_one("header"))
        self.lg_pick.clicked.connect(lambda: self._pick_one("logo"))
        self.push_one_btn.clicked.connect(self._push_one)
        self.push_all_btn.clicked.connect(self._push_all)
        self.bat_btn.clicked.connect(self._make_bat)

        # Auto-scan on first show.
        QTimer.singleShot(150, self._scan)

    # — small helper to wrap a HBoxLayout in a QWidget so _field() can take it —
    def _wrap_row(self, hbox):
        w = QWidget(); w.setStyleSheet("background:transparent;")
        v = QVBoxLayout(w); v.setContentsMargins(0,0,0,0); v.setSpacing(0)
        v.addLayout(hbox)
        return w

    def _scan(self):
        pairs = collect_asset_files(ASSETS_DIR)
        self._scanned_pairs = pairs
        if not os.path.isdir(ASSETS_DIR):
            self.scan_lbl.setText(f"⚠  Ordner nicht gefunden: {ASSETS_DIR}")
            return
        if not pairs:
            self.scan_lbl.setText(f"Keine passenden Asset-Dateien in {ASSETS_DIR} gefunden.")
            return
        # Group by folder for the summary.
        folders = {}
        for _, repo in pairs:
            folder = repo.split('/', 2)[1] if repo.startswith("assets/") else repo
            folders.setdefault(folder, 0)
            folders[folder] += 1
        total_size = 0
        for local, _ in pairs:
            try: total_size += os.path.getsize(local)
            except Exception: pass
        mb = total_size / (1024 * 1024)
        self.scan_lbl.setText(
            f"📦  {len(pairs)} Dateien in {len(folders)} Spielordnern  ·  {mb:.1f} MB"
        )

    def _pick_one(self, kind):
        start_dir = ASSETS_DIR if os.path.isdir(ASSETS_DIR) else BASE
        path, _ = QFileDialog.getOpenFileName(
            self, f"{kind} wählen", start_dir,
            "Bilder (*.png *.jpg *.jpeg *.webp)"
        )
        if not path: return
        if kind == "capsule":
            self._cap_file = path; self.cap_path.setText(path)
        elif kind == "header":
            self._hd_file  = path; self.hd_path.setText(path)
        elif kind == "logo":
            self._lg_file  = path; self.lg_path.setText(path)
        # Auto-fill the game-folder field from the parent directory if empty.
        if not self.game_folder_in.text().strip():
            parent = os.path.basename(os.path.dirname(path))
            if parent and parent.lower() not in ("assets", "icons"):
                self.game_folder_in.setText(parent)

    def _push_one(self):
        folder_raw = self.game_folder_in.text().strip()
        folder = _asset_folder_name(folder_raw)
        if not folder:
            self.one_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.one_status.setText("Spielordner-Name fehlt.")
            return
        if not (self._cap_file or self._hd_file or self._lg_file):
            self.one_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.one_status.setText("Keine Datei ausgewählt.")
            return
        token = self.mw.get_token()
        if not token:
            self.one_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.one_status.setText("Token fehlt.")
            return

        # Build (local, repo) pairs — one per file picked. We always normalize
        # the repo filename to <kind>.<ext> so the launcher's predictable
        # `assets/<Folder>/capsule.<ext>` resolution works.
        pairs = []
        for kind, local in (("capsule", self._cap_file), ("header", self._hd_file), ("logo", self._lg_file)):
            if not local: continue
            ext = os.path.splitext(local)[1].lower()
            if ext not in ASSET_EXTS: ext = ".png"
            pairs.append((local, f"assets/{folder}/{kind}{ext}"))

        self.push_one_btn.setEnabled(False)
        self.one_status.setStyleSheet(f"color:{C_ACCENT};font-size:12px;background:transparent;")
        self.one_status.setText(f"Pushe {len(pairs)} Datei(en) für {folder}...")

        def _run(log, done, prog):
            try:
                pushed, skipped, errors = push_batch_parallel(
                    token, pairs, log, prog,
                    skip_existing=False, max_workers=min(4, len(pairs))
                )
                done(errors == 0,
                     f"✅  {folder}: {pushed} gepusht, {skipped} übersprungen, {errors} Fehler")
            except Exception as e:
                done(False, f"❌  {e}")

        self._w_one = Worker(_run)
        self._w_one.log.connect(lambda t: None)  # quiet for single-game push
        self._w_one.done.connect(self._on_one_done)
        self._w_one.start()

    def _on_one_done(self, ok, msg):
        self.push_one_btn.setEnabled(True)
        self.one_status.setStyleSheet(f"color:{C_OK if ok else C_ERR};font-size:12px;background:transparent;")
        self.one_status.setText(msg)

    def _push_all(self):
        if not self._scanned_pairs:
            self._scan()
        pairs = list(self._scanned_pairs)
        if not pairs:
            self.bulk_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.bulk_status.setText("Keine Dateien zum Hochladen — wurde bereits gescannt?")
            return
        token = self.mw.get_token()
        if not token:
            self.bulk_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.bulk_status.setText("Token fehlt.")
            return

        worker_text = self.workers_combo.currentText()
        m = re.match(r'(\d+)', worker_text)
        workers = int(m.group(1)) if m else 6

        skip = self.skip_existing_chk.isChecked()
        self.bulk_log.clear()
        self.bulk_prog.setValue(0)
        self.push_all_btn.setEnabled(False)
        self.bulk_status.setStyleSheet(f"color:{C_ACCENT};font-size:12px;background:transparent;")
        self.bulk_status.setText(f"Pushe {len(pairs)} Dateien mit {workers} parallelen Uploads...")

        start = time.time()
        def _run(log, done, prog):
            try:
                pushed, skipped, errors = push_batch_parallel(
                    token, pairs, log, prog,
                    skip_existing=skip, max_workers=workers,
                )
                elapsed = time.time() - start
                done(errors == 0,
                     f"✅  Fertig in {elapsed:.1f}s  —  {pushed} gepusht, {skipped} übersprungen, {errors} Fehler")
            except Exception as e:
                done(False, f"❌  {e}")

        self._w_all = Worker(_run)
        self._w_all.log.connect(self._append_log)
        self._w_all.prog.connect(self.bulk_prog.setValue)
        self._w_all.done.connect(self._on_all_done)
        self._w_all.start()

    def _append_log(self, line):
        self.bulk_log.appendPlainText(line)
        # Auto-scroll
        sb = self.bulk_log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_all_done(self, ok, msg):
        self.push_all_btn.setEnabled(True)
        self.bulk_status.setStyleSheet(f"color:{C_OK if ok else C_ERR};font-size:12px;background:transparent;")
        self.bulk_status.setText(msg)

    def _make_bat(self):
        """Generate a self-contained Windows BAT that uploads everything in
        the assets/ folder via a tiny inline Python uploader. Runs without
        needing this GUI — handy for shipping to other devs.
        """
        token = self.mw.get_token() or TOKEN
        if not token:
            self.bulk_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.bulk_status.setText("Token fehlt — kann BAT nicht ohne Token erzeugen.")
            return
        out_path = os.path.join(BASE, "upload_all_assets.bat")
        py_path  = os.path.join(BASE, "upload_all_assets.py")

        py = f"""# Auto-generated by gu_github_pusher.py — do not hand-edit.
# Uploads every file under ./assets/ to {OWNER}/{REPO}@{BRANCH} in parallel.
import os, sys, base64, time, json, urllib.request, urllib.error, urllib.parse, threading
from concurrent.futures import ThreadPoolExecutor, as_completed

OWNER  = {OWNER!r}
REPO   = {REPO!r}
BRANCH = {BRANCH!r}
TOKEN  = {token!r}
WORKERS = 6
ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
EXTS = (".png", ".webp", ".jpg", ".jpeg")
KIND_ALIASES = {{
    "capsule": "capsule", "cover": "capsule", "poster": "capsule", "portrait": "capsule", "main": "capsule",
    "header": "header", "banner": "header", "hero": "header", "wide": "header",
    "logo": "logo", "icon": "icon",
}}
API   = f"https://api.github.com/repos/{{OWNER}}/{{REPO}}"

def _hdrs(extra=None):
    h = {{"Authorization": f"token {{TOKEN}}",
         "Accept": "application/vnd.github.v3+json",
         "User-Agent": "TheDarkTides-AssetPusher/1.0",
         "Content-Type": "application/json",
         "Connection": "close"}}
    if extra: h.update(extra)
    return h

def _req(url, data=None, method=None, timeout=60):
    req_kw = {{}}
    if method: req_kw["method"] = method
    last = None
    for attempt in range(5):
        if attempt: time.sleep(min(2 ** attempt, 16))
        try:
            req = urllib.request.Request(url, data, _hdrs(), **req_kw)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise
        except (OSError, urllib.error.URLError) as e:
            last = e
            continue
    raise RuntimeError(f"5 retries failed: {{last}}")

def get_sha(path):
    url = f"{{API}}/contents/{{urllib.parse.quote(path, safe='/')}}?ref={{BRANCH}}"
    try:
        return json.loads(_req(url)).get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise

def push_file(repo_path, local_path, sha=None):
    with open(local_path, "rb") as f:
        body = {{"message": f"Upload {{os.path.basename(repo_path)}}",
                "content": base64.b64encode(f.read()).decode(),
                "branch": BRANCH}}
        if sha: body["sha"] = sha
    url = f"{{API}}/contents/{{urllib.parse.quote(repo_path, safe='/')}}"
    _req(url, data=json.dumps(body).encode(), method="PUT", timeout=120)

def collect():
    out = []
    if not os.path.isdir(ASSETS_DIR): return out
    for folder in sorted(os.listdir(ASSETS_DIR)):
        sub = os.path.join(ASSETS_DIR, folder)
        if not os.path.isdir(sub): continue
        for fn in sorted(os.listdir(sub)):
            stem, ext = os.path.splitext(fn)
            if ext.lower() not in EXTS: continue
            kind = KIND_ALIASES.get(stem.lower())
            if not kind: continue
            out.append((os.path.join(sub, fn), f"assets/{{folder}}/{{kind}}{{ext.lower()}}"))
    return out

def main():
    pairs = collect()
    if not pairs:
        print(f"No assets in {{ASSETS_DIR}}")
        return 1
    print(f"Found {{len(pairs)}} files. Uploading with {{WORKERS}} workers...")
    lock = threading.Lock()
    pushed = skipped = errors = 0
    def _one(lr):
        local, repo = lr
        try:
            sha = get_sha(repo)
            push_file(repo, local, sha=sha)
            return ("ok", repo, None)
        except Exception as e:
            return ("err", repo, str(e))
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {{ex.submit(_one, lr): lr for lr in pairs}}
        for f in as_completed(futs):
            r, repo, err = f.result()
            with lock:
                nonlocal_pushed = None  # placeholder
                if r == "ok":
                    pushed += 1; print(f"  OK  {{repo}}")
                else:
                    errors += 1; print(f"  ERR {{repo}}: {{err}}")
    print(f"Done. {{pushed}} pushed, {{errors}} errors.")
    return 0 if errors == 0 else 2

if __name__ == "__main__":
    sys.exit(main())
"""
        # Strip the broken nonlocal_pushed line that lints would flag — it was
        # a leftover from an earlier version. Easier to just remove it here.
        py = py.replace("                nonlocal_pushed = None  # placeholder\n", "")

        bat = f"""@echo off
REM Auto-generated by gu_github_pusher.py
REM Uploads everything under .\\assets\\ to GitHub in parallel.
setlocal
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
    echo Python is not on PATH. Install Python 3.x and try again.
    pause
    exit /b 1
)
python "%~dp0upload_all_assets.py"
echo.
pause
"""
        try:
            with open(py_path, "w", encoding="utf-8") as f:
                f.write(py)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(bat)
            self.bulk_status.setStyleSheet(f"color:{C_OK};font-size:12px;background:transparent;")
            self.bulk_status.setText(
                f"✅  Erstellt:\n  {out_path}\n  {py_path}\nDoppelklick auf die .bat startet den Upload."
            )
        except Exception as e:
            self.bulk_status.setStyleSheet(f"color:{C_ERR};font-size:12px;background:transparent;")
            self.bulk_status.setText(f"❌  Fehler beim Erstellen: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# CmdsRepairPage — rebuild cmds.json from the Manifests/* folders on GitHub
# ══════════════════════════════════════════════════════════════════════════════
class CmdsRepairPage(QWidget):
    """One-click cmds.json reconstructor.

    The story: when games are pushed with old versions of the pusher (or by
    hand), their cmds.json entries can end up missing, malformed, or wiped.
    The launcher then shows "No download data found for this game" — even
    though the manifest files are right there on GitHub.

    This page walks every `Manifests/<folder>/` on the repo, downloads the
    .manifest + .key file *names* (not the bodies — we only need the names
    for the depot-id / manifest-id parsing), runs `analyze_folder` over them
    locally, and produces a fresh cmds.json. Two modes:

      • "Merge"   — only fill in missing or empty entries; keep manually
                    crafted multi-build entries (`builds: [...]`) untouched.
      • "Replace" — wipe cmds.json and rebuild from scratch. Use this if you
                    suspect existing entries are corrupted.

    The result is written back to GitHub via the same `gh.put_json("cmds.json")`
    path that the rest of the pusher uses, which transparently encrypts to
    `data/d.bin` thanks to ENCRYPTED_PATHS.
    """
    def __init__(self, main_win):
        super().__init__(); self.setObjectName("root"); self.mw = main_win
        lay = QVBoxLayout(self); lay.setContentsMargins(20,20,20,20); lay.setSpacing(14)

        # Header card
        head = _card(); hv = QVBoxLayout(head); hv.setContentsMargins(20,18,20,18); hv.setSpacing(8)
        hv.addWidget(_lbl("CMDS.JSON  ·  AUTO-REPARATUR", 10, C_TEXT2, True)); hv.addWidget(_sep())
        hv.addWidget(_lbl("Liest alle Manifests/-Ordner aus GitHub, parst die .manifest/.key Dateinamen "
                          "und generiert daraus einen sauberen cmds.json-Eintrag pro Spiel.", 11, C_TEXT2, False))
        hv.addWidget(_lbl("→ behebt 'No download data found' Fehler im Launcher für alle Spiele auf einmal.",
                          10, C_ACCENT, False))
        lay.addWidget(head)

        # Mode picker + scan card
        scan = _card(); sv = QVBoxLayout(scan); sv.setContentsMargins(20,18,20,18); sv.setSpacing(12)
        sv.addWidget(_lbl("MODUS WÄHLEN", 10, C_TEXT2, True)); sv.addWidget(_sep())

        mode_row = QHBoxLayout(); mode_row.setSpacing(20)
        self.mode_merge   = QRadioButton("Merge   (sicher — füllt nur Fehlendes)")
        self.mode_replace = QRadioButton("Replace (alles neu — überschreibt vorhandene Einträge)")
        self.mode_merge.setChecked(True)
        for r in (self.mode_merge, self.mode_replace):
            r.setStyleSheet(f"color:{C_TEXT};font-size:12px;font-weight:600;background:transparent;padding:4px 0;")
            mode_row.addWidget(r)
        mode_row.addStretch()
        sv.addLayout(mode_row)

        # Status / progress
        self.scan_status = _lbl("Bereit. Klicke 'Scannen' um den Repo-Status zu prüfen.", 11, C_TEXT2, False)
        self.scan_status.setWordWrap(True)
        sv.addWidget(self.scan_status)
        self.scan_prog = QProgressBar(); self.scan_prog.setMaximumHeight(4); self.scan_prog.setTextVisible(False)
        sv.addWidget(self.scan_prog)

        # Buttons
        btn_row = QHBoxLayout(); btn_row.setSpacing(10)
        self.scan_btn  = _btn("🔍  Scannen (Trockenlauf)", "#143a64")
        self.scan_btn.setMinimumHeight(40); _apply_std_icon(self.scan_btn, "SP_BrowserReload")
        self.scan_btn.setToolTip("Liest die Repo-Struktur und zeigt was sich ändern würde — schreibt nichts.")
        self.repair_btn = _btn("🔧  cmds.json reparieren",
                               f"qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1a7fe8,stop:1 #5a28c8)")
        self.repair_btn.setMinimumHeight(40); _apply_std_icon(self.repair_btn, "SP_DialogApplyButton")
        self.repair_btn.setToolTip("Generiert cmds.json neu und lädt ihn (verschlüsselt) zu GitHub hoch.")
        self.repair_btn.setEnabled(False)
        btn_row.addWidget(self.scan_btn)
        btn_row.addWidget(self.repair_btn, 1)
        sv.addLayout(btn_row)

        # Manifest Version + Depot-Metadata Bulk-Resolver: separates Button damit man
        # nicht aus Versehen die ganze cmds.json überschreibt nur weil man
        # Manifest Versions / Größen / Namen nachpflegen will. Läuft komplett über
        # GitHub (keine lokalen Manifests nötig), verwendet steamcmd.net
        # pro Spiel:
        #   • Manifest Version (mit Depot-Match-Validierung)
        #   • Depot-Namen ("EA SPORTS FC 26 - English" statt "Depot 2")
        #   • Depot-Größen (echte Bytes statt "TBD GB" / falscher Wert)
        sv.addWidget(_sep())
        sv.addWidget(_lbl("DEPOT-METADATA + BUILD-IDs AUTO-RESOLVE", 10, C_TEXT2, True))
        bid_btn_row = QHBoxLayout(); bid_btn_row.setSpacing(10)
        self.bid_bulk_btn = _btn("🛰  Depot-Namen + Größen + Manifest Versions holen", "#143a64")
        self.bid_bulk_btn.setMinimumHeight(40)
        self.bid_bulk_btn.setToolTip(
            "Geht jeden Eintrag in cmds.json durch und holt von steamcmd.net:\n"
            "• Echte Depot-Namen (statt 'Depot 1', 'Depot 2')\n"
            "• Echte Depot-Größen in Bytes (löst 'EA FC 26: 300 MB' Bug)\n"
            "• Total game size (sum der max_sizes — was wirklich auf der Platte landet)\n"
            "• Manifest Version (mit Depot-Manifest-Match-Validierung)\n"
            "\n"
            "Depot-Namen + Größen werden IMMER aktualisiert (Steam ist die Wahrheit).\n"
            "Manifest Version bleibt erhalten falls schon gesetzt — außer Force-Checkbox angekreuzt."
        )
        self.bid_bulk_force_chk = QCheckBox("Auch existierende Manifest Versions neu prüfen (erzwingt Re-Lookup)")
        self.bid_bulk_force_chk.setStyleSheet(
            f"color:{C_TEXT2};font-size:11px;background:transparent;padding:0;"
        )
        bid_btn_row.addWidget(self.bid_bulk_btn, 1)
        sv.addLayout(bid_btn_row)
        sv.addWidget(self.bid_bulk_force_chk)
        lay.addWidget(scan)

        # Log card
        log_card = _card(); lv = QVBoxLayout(log_card); lv.setContentsMargins(20,18,20,18); lv.setSpacing(8)
        lv.addWidget(_lbl("LOG", 10, C_TEXT2, True)); lv.addWidget(_sep())
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(280)
        self.log_view.setStyleSheet(
            f"background:{C_BG};color:{C_TEXT2};border:1px solid {C_BORDER};"
            "border-radius:6px;font-family:Consolas,monospace;font-size:11px;padding:8px;"
        )
        lv.addWidget(self.log_view)
        lay.addWidget(log_card, 1)

        # Cached scan result so 'Repair' can run without re-scanning.
        self._last_scan = None

        self.scan_btn.clicked.connect(self._do_scan)
        self.repair_btn.clicked.connect(self._do_repair)
        self.bid_bulk_btn.clicked.connect(self._do_bulk_buildids)

    # ── Bulk Depot-Meta + Manifest Version Resolver ─────────────────────────────
    def _do_bulk_buildids(self):
        token = self.mw.get_token()
        if not token:
            self._set_status("❌  Kein Token.", C_ERR); return
        force = self.bid_bulk_force_chk.isChecked()
        self.bid_bulk_btn.setEnabled(False)
        self.scan_btn.setEnabled(False)
        self.repair_btn.setEnabled(False)
        self.scan_prog.setValue(0)
        self._set_status("⏳  Lade cmds.json und hole Steam-Metadata…", C_ACCENT)
        self._log("=" * 60)
        self._log("Depot-Meta + Manifest Version Bulk-Resolver gestartet")
        self._log(f"Modus: {'Force-Re-Lookup für Manifest Versions' if force else 'Manifest Versions nur fehlende, Depot-Meta immer'}")
        self._log("=" * 60)

        # Pre-Scan: welche lokalen Manifest-Ordner haben wir? Wird pro Spiel
        # genutzt um manifest_buildids.json / .acf zu lesen falls vorhanden.
        local_folders = {}
        if os.path.isdir(MANIFESTS_DIR):
            for folder in os.listdir(MANIFESTS_DIR):
                full = os.path.join(MANIFESTS_DIR, folder)
                if not os.path.isdir(full): continue
                key = re.sub(r"\s+Manifests and Keys$", "", folder, flags=re.IGNORECASE).strip().lower()
                local_folders[key] = full

        def _run(log, done, prog):
            try:
                gh = GitHub(token, OWNER, REPO, BRANCH)
                log("→ Lade cmds.json…")
                cm, sha_cm = gh.get_json("cmds.json")
                if not isinstance(cm, dict):
                    done(False, "cmds.json ist kein Dict-Object — abbrechen.")
                    return
                total = len(cm)
                log(f"  ✅ {total} Einträge geladen")
                prog(5)

                resolved_count = 0      # Manifest Versions gesetzt
                meta_count = 0          # Spiele bei denen Depot-Namen/Größen geupdated wurden
                names_total = 0         # gesamtzahl umgenamter Depots
                sizes_total = 0         # gesamtzahl gefixter Depot-Größen
                skipped_have = 0
                skipped_no_appid = 0
                skipped_no_depots = 0
                missed = []  # spiele bei denen weder lokal noch steamcmd Build-ID liefert
                changed = False

                for i, (name, entry) in enumerate(list(cm.items())):
                    prog(5 + int(90 * i / max(total, 1)))
                    if not isinstance(entry, dict):
                        continue

                    depots = entry.get("depots") or []
                    if not depots:
                        # Multi-Build-Spiele haben depots in builds[*]
                        builds = entry.get("builds") or []
                        if isinstance(builds, list) and builds:
                            target = next((b for b in builds if isinstance(b, dict) and b.get("is_latest")), None)
                            if not target and isinstance(builds[0], dict):
                                target = builds[0]
                            if isinstance(target, dict):
                                depots = target.get("depots") or []
                    if not depots:
                        skipped_no_depots += 1
                        log(f"  ⊘ {name}: keine Depots im Eintrag")
                        continue

                    # AppID raten — aus dem ersten Depot oder dem appid-Feld.
                    appid = str(entry.get("appid") or "").strip()
                    if not appid:
                        for d in depots:
                            if isinstance(d, dict) and d.get("app"):
                                appid = str(d.get("app")).strip(); break
                    if not appid or not appid.isdigit():
                        skipped_no_appid += 1
                        log(f"  ⊘ {name}: keine numerische AppID")
                        continue

                    existing_bid = str(entry.get("build_id") or entry.get("buildid") or "").strip()

                    # ── 1. Depot-Namen + Größen IMMER von steamcmd holen ──
                    # (Steam ist die Wahrheit — alte Werte können falsch sein)
                    try:
                        depot_meta = steamcmd_depot_metadata_multi(depots, appid)
                    except Exception:
                        depot_meta = {}
                    if depot_meta:
                        renamed, sized = apply_depot_metadata_to_entry(entry, depot_meta)
                        if renamed > 0 or sized > 0:
                            meta_count += 1
                            names_total += renamed
                            sizes_total += sized
                            changed = True
                            total_gb = entry.get("size_gb")
                            extra = f" · Total {total_gb} GB" if total_gb else ""
                            log(f"  📛 {name}: {renamed} Namen, {sized} Größen{extra}")

                    # ── 2. Manifest Version (nur wenn fehlt oder Force) ──
                    if existing_bid and not force:
                        skipped_have += 1
                    else:
                        # Layer 1: steamcmd ZUERST (live + manifest-verifiziert).
                        # Überschreibt stale lokale/manuelle Manifest Versions (007-Bug:
                        # manuell 23388781, echt 23430993). Nur wenn steamcmd
                        # nicht matchen kann → lokale Metadaten als Fallback.
                        bid, src = "", ""
                        try:
                            bid, src = steamcmd_resolve_buildid(appid, depots)
                        except Exception:
                            bid, src = "", ""

                        # Layer 2: lokaler Manifests-Ordner falls steamcmd leer.
                        if not bid:
                            local_path = local_folders.get(name.lower()) or local_folders.get(
                                re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
                            )
                            if local_path:
                                try:
                                    bid, src = resolve_build_id_full(
                                        local_path, appid, depots, allow_steamcmd=False
                                    )
                                except Exception:
                                    bid, src = "", ""

                        if bid:
                            old = existing_bid
                            apply_buildid_to_cmds_entry(entry, bid, source=src)
                            resolved_count += 1
                            changed = True
                            if old and old != bid:
                                log(f"  🔄 {name}: Manifest Version {old} → {bid}  ·  {src}")
                            else:
                                marker = "🆕" if not old else "✓"
                                log(f"  {marker} {name}: Manifest Version = {bid}  ·  {src}")
                        else:
                            missed.append(name)

                    # Rate-Limit-Schutz: kurze Pause zwischen steamcmd-Calls.
                    # Wir machen pro Spiel ein bis zwei Calls (depot_metadata
                    # + ggf. resolve_buildid), aber beide nutzen denselben
                    # appinfo-Cache → effektiv nur 1 Request pro Spiel.
                    time.sleep(0.2)

                if not changed:
                    log("→ Keine Änderungen.")
                    done(True, f"Fertig. Nichts zu ändern. "
                              f"(Manifest Versions vorhanden: {skipped_have}, keine AppID: {skipped_no_appid}, "
                              f"keine Depots: {skipped_no_depots})")
                    return

                log(f"→ Schreibe cmds.json mit {meta_count} Meta-Updates + {resolved_count} neuen Manifest Versions…")
                gh.put_json("cmds.json", cm, sha_cm,
                            f"Auto-Resolver: {names_total} Depot-Namen, {sizes_total} Größen, "
                            f"{resolved_count} Manifest Versions aktualisiert")
                prog(100)
                if missed:
                    log("  Ohne Manifest Version (manuell prüfen — nicht-public-branch?):")
                    for n in missed[:20]:
                        log(f"    • {n}")
                    if len(missed) > 20:
                        log(f"    … + {len(missed) - 20} weitere")
                done(True, f"✅  Fertig: {meta_count} Spiele mit Steam-Meta aktualisiert "
                          f"({names_total} Namen, {sizes_total} Größen), "
                          f"{resolved_count} neue Manifest Versions. "
                          f"(Manifest Versions behalten: {skipped_have}, "
                          f"ohne AppID: {skipped_no_appid}, "
                          f"ohne Depots: {skipped_no_depots})")
            except urllib.error.HTTPError as e:
                done(False, f"GitHub HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
            except Exception as e:
                done(False, f"Fehler: {e}")

        self._bid_w = Worker(_run)
        self._bid_w.log.connect(self._log)
        self._bid_w.prog.connect(self.scan_prog.setValue)
        self._bid_w.done.connect(self._on_bulk_buildids_done)
        self._bid_w.start()

    def _on_bulk_buildids_done(self, ok, msg):
        self.bid_bulk_btn.setEnabled(True)
        self.scan_btn.setEnabled(True)
        # repair_btn nur freigeben falls wir vorher gescannt hatten
        self.repair_btn.setEnabled(self._last_scan is not None)
        self._set_status(("✅  " if ok else "❌  ") + msg, C_OK if ok else C_ERR)

    # ── Logging helpers ────────────────────────────────────────────────────
    def _log(self, line):
        self.log_view.appendPlainText(line)
        sb = self.log_view.verticalScrollBar(); sb.setValue(sb.maximum())

    def _set_status(self, text, color=None):
        self.scan_status.setText(text)
        if color:
            self.scan_status.setStyleSheet(f"color:{color};background:transparent;font-size:11px;")

    # ── Scan: walk Manifests/ on GitHub via the Git Trees API ──────────────
    @staticmethod
    def _list_manifest_files(token):
        """Return {folder_name: [list of filenames]} for everything under
        Manifests/<folder>/<file>. Uses the Git Trees API in one request,
        which is the only way to reliably enumerate folders with >1000
        files — the Contents API silently truncates.
        """
        api = f"https://api.github.com/repos/{OWNER}/{REPO}"
        # Resolve the branch tip commit SHA.
        url = f"{api}/git/refs/heads/{BRANCH}"
        req = urllib.request.Request(url, headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "TheDarkTides-Pusher/2.0",
        })
        with urllib.request.urlopen(req, timeout=30) as r:
            head_sha = json.loads(r.read())["object"]["sha"]
        # Recursive tree.
        url = f"{api}/git/trees/{head_sha}?recursive=1"
        req = urllib.request.Request(url, headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "TheDarkTides-Pusher/2.0",
        })
        with urllib.request.urlopen(req, timeout=60) as r:
            tree = json.loads(r.read())
        if tree.get("truncated"):
            # Big repo — but we'll catch most files. Caller can warn.
            pass
        result = {}
        for item in tree.get("tree", []):
            if item.get("type") != "blob":
                continue
            path = item.get("path", "")
            if not path.startswith("Manifests/"):
                continue
            # Manifests/<folder>/<file>
            parts = path.split("/", 2)
            if len(parts) < 3:
                continue
            folder, fname = parts[1], parts[2]
            # Ignore nested subfolders — depot files live one level deep.
            if "/" in fname:
                continue
            if not (fname.endswith(".manifest") or fname.endswith(".key") or fname.endswith(".lua")):
                continue
            result.setdefault(folder, []).append(fname)
        return result

    @staticmethod
    def _build_entry_from_filenames(folder, filenames):
        """Pure-name version of analyze_folder — operates on filename strings
        only, no disk access. Used after pulling the tree from GitHub."""
        manifests, keys, lua_apps = [], [], []
        for fn in sorted(filenames):
            if fn.endswith(".manifest"):
                p = parse_manifest_filename(fn)
                if p: manifests.append(p)
            elif fn.endswith(".key"):
                p = parse_key_filename(fn)
                if p: keys.append(p)
            elif fn.endswith(".lua"):
                stem = os.path.splitext(fn)[0].strip()
                if stem.isdigit():
                    lua_apps.append(stem)
        if not manifests:
            return None
        default_key = keys[0]["key_file"] if keys else (f"{lua_apps[0]}.lua" if lua_apps else "")
        lua_appid = lua_apps[0] if lua_apps else ""
        depots = []
        for i, mf in enumerate(manifests):
            best = next((k for k in keys if mf["depot"].startswith(k["app"][:5])),
                        keys[0] if keys else None)
            entry = {"app":  best["app"] if best else (lua_appid or mf["depot"]),
                     "depot": mf["depot"],
                     "manifest": mf["manifest"],
                     "mf": mf["mf"],
                     "label": "Base Game" if i == 0 else f"Pack {i}"}
            if best: entry["key"] = best["key_file"]
            depots.append(entry)
        # SteamDB-style depot names (language/DLC packs) instead of "Pack N".
        apply_steam_depot_labels(depots)
        # Game name = folder minus standard suffix.
        game = folder.replace(" Manifests and Keys", "").strip() or folder
        # Key by AppID (from the .key/.lua) instead of the game-name folder.
        _aid = (default_key.rsplit(".", 1)[0] if default_key else "") or lua_appid
        _mf = f"Manifests/{_aid}" if str(_aid).isdigit() else f"Manifests/{folder}"
        return {
            "game": game,
            "manifest_folder": _mf,
            "key_file": default_key,
            "depots":   depots,
        }

    def _do_scan(self):
        token = self.mw.get_token()
        if not token:
            self._set_status("❌  Kein GitHub-Token gesetzt.", C_ERR)
            return
        self.scan_btn.setEnabled(False); self.repair_btn.setEnabled(False)
        self.log_view.clear()
        self._set_status("⏳  Scanne Manifests/ auf GitHub …", C_ACCENT)
        self.scan_prog.setValue(10)

        def _run(log, done, prog):
            try:
                log("→ Lade Repo-Tree …")
                folders = CmdsRepairPage._list_manifest_files(token)
                prog(40)
                if not folders:
                    done(False, "Keine Manifests/-Ordner gefunden.")
                    return
                log(f"  {len(folders)} Manifest-Ordner gefunden.")

                # Build proposed entries.
                generated = {}
                missing_files = []
                for folder, fnames in sorted(folders.items()):
                    entry = CmdsRepairPage._build_entry_from_filenames(folder, fnames)
                    if entry is None:
                        missing_files.append(folder)
                        continue
                    generated[entry["game"]] = entry
                prog(60)
                log(f"  {len(generated)} Spiele mit gültigen Manifests, "
                    f"{len(missing_files)} Ordner ohne .manifest-Dateien:")
                for f in missing_files[:8]:
                    log(f"    ⚠ {f}")
                if len(missing_files) > 8:
                    log(f"    … und {len(missing_files) - 8} weitere.")

                # Read existing cmds.json so we can do a sensible diff.
                log("→ Lade aktuelles cmds.json (verschlüsselt) …")
                gh = GitHub(token, OWNER, REPO, BRANCH)
                try:
                    existing, _ = gh.get_json("cmds.json")
                except Exception as e:
                    log(f"  cmds.json nicht lesbar ({e}) — wird neu erstellt.")
                    existing = {}
                if not isinstance(existing, dict):
                    existing = {}
                prog(85)

                will_add     = [g for g in generated if g not in existing]
                will_overwrite_ok = []  # entries with empty/missing depots in existing
                will_overwrite_force = []
                for g, new_entry in generated.items():
                    if g in existing:
                        old = existing[g] or {}
                        old_depots = old.get("depots") or []
                        # Multi-build games (with `builds`) are skipped in
                        # merge mode — we don't want to clobber a manually
                        # curated multi-build entry.
                        if old.get("builds"):
                            continue
                        if not old_depots:
                            will_overwrite_ok.append(g)
                        else:
                            will_overwrite_force.append(g)

                self._last_scan = {
                    "generated": generated,
                    "existing":  existing,
                    "will_add":  will_add,
                    "will_overwrite_ok": will_overwrite_ok,
                    "will_overwrite_force": will_overwrite_force,
                }
                log("")
                log(f"  ➕  Neu hinzugefügt:                 {len(will_add)}")
                log(f"  🔧  Repariert (war leer):            {len(will_overwrite_ok)}")
                log(f"  ⚠   Würde überschrieben (Replace):  {len(will_overwrite_force)}")
                if will_add[:10]:
                    log("    Neu:")
                    for g in will_add[:10]: log(f"      + {g}")
                if will_overwrite_ok[:10]:
                    log("    Repariert:")
                    for g in will_overwrite_ok[:10]: log(f"      ~ {g}")
                prog(100)
                done(True, f"Scan ok. Bereit zum Reparieren ({len(generated)} Spiele).")
            except urllib.error.HTTPError as e:
                done(False, f"GitHub HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
            except Exception as e:
                done(False, f"Fehler: {e}")

        self._scan_w = Worker(_run)
        self._scan_w.log.connect(self._log)
        self._scan_w.prog.connect(self.scan_prog.setValue)
        self._scan_w.done.connect(self._on_scan_done)
        self._scan_w.start()

    def _on_scan_done(self, ok, msg):
        self.scan_btn.setEnabled(True)
        self._set_status(("✅  " if ok else "❌  ") + msg, C_OK if ok else C_ERR)
        self.repair_btn.setEnabled(ok and self._last_scan is not None)

    # ── Repair: write the merged/replaced cmds.json back ──────────────────
    def _do_repair(self):
        if not self._last_scan:
            self._set_status("Erst scannen.", C_ERR)
            return
        token = self.mw.get_token()
        if not token:
            self._set_status("❌  Kein Token.", C_ERR); return

        replace = self.mode_replace.isChecked()
        if replace:
            ask = QMessageBox.question(
                self, "Replace?",
                "Im Replace-Modus werden ALLE existierenden cmds.json-Einträge mit "
                "den frisch generierten überschrieben.\n\n"
                "Manuell gepflegte multi-build Einträge gehen verloren.\n\n"
                "Wirklich fortfahren?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ask != QMessageBox.StandardButton.Yes:
                return

        self.scan_btn.setEnabled(False); self.repair_btn.setEnabled(False)
        self._set_status("⏳  Schreibe cmds.json (verschlüsselt) …", C_ACCENT)
        self.scan_prog.setValue(10)

        scan = self._last_scan
        def _run(log, done, prog):
            try:
                gh = GitHub(token, OWNER, REPO, BRANCH)
                if replace:
                    new_cm = dict(scan["generated"])
                    log(f"→ Replace: {len(new_cm)} Einträge")
                else:
                    # Merge: start from existing, add generated entries
                    # for games that are missing or have empty depots.
                    new_cm = dict(scan["existing"])
                    for g in scan["will_add"]:
                        new_cm[g] = scan["generated"][g]
                    for g in scan["will_overwrite_ok"]:
                        new_cm[g] = scan["generated"][g]
                    log(f"→ Merge: {len(scan['will_add'])} neu, "
                        f"{len(scan['will_overwrite_ok'])} repariert")
                prog(40)
                # The old cmds.json SHA isn't passed because the encrypted-
                # path handler re-resolves data/d.bin's SHA inside put_json.
                gh.put_json("cmds.json", new_cm, None,
                            "Auto-repair: regenerate cmds.json from Manifests/")
                prog(95)
                log(f"  ✅ data/d.bin (encrypted cmds.json) gepusht.")
                prog(100)
                done(True, f"cmds.json repariert — {len(new_cm)} Einträge geschrieben.")
            except Exception as e:
                done(False, f"Fehler: {e}")

        self._rep_w = Worker(_run)
        self._rep_w.log.connect(self._log)
        self._rep_w.prog.connect(self.scan_prog.setValue)
        self._rep_w.done.connect(self._on_repair_done)
        self._rep_w.start()

    def _on_repair_done(self, ok, msg):
        self.scan_btn.setEnabled(True)
        self.repair_btn.setEnabled(ok)
        self._set_status(("✅  " if ok else "❌  ") + msg, C_OK if ok else C_ERR)


# ══════════════════════════════════════════════════════════════════════════════
# IconsPage
# ══════════════════════════════════════════════════════════════════════════════
class IconsPage(QWidget):
    def __init__(self, main_win):
        super().__init__(); self.setObjectName("root"); self.mw = main_win
        lay = QVBoxLayout(self); lay.setContentsMargins(20,20,20,20); lay.setSpacing(14)

        card = _card(); v = QVBoxLayout(card); v.setContentsMargins(20,18,20,18); v.setSpacing(14)
        v.addWidget(_lbl("ICONS / THUMBNAILS → GITHUB", 10, C_TEXT2, True)); v.addWidget(_sep())
        self._files = []
        self.info = QLabel("")
        self.info.setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;")
        v.addWidget(self.info)

        pack_row = QHBoxLayout(); pack_row.setSpacing(10)
        self.pack_combo = QComboBox(); self.pack_combo.setMinimumHeight(38)
        self.pack_combo.addItems(list(ICON_PACK_TARGETS.keys()))
        self.pack_hint = QLabel("")
        self.pack_hint.setStyleSheet(f"color:{C_TEXT2};font-size:10px;background:transparent;")
        pack_row.addWidget(_field("Icon Pack", self.pack_combo))
        pack_row.addWidget(self.pack_hint, 1)
        v.addLayout(pack_row)

        pr = QHBoxLayout(); pr.setSpacing(10)
        self.ico_path = _inp("Keine Dateien ausgewählt…"); self.ico_path.setReadOnly(True)
        self.ico_pick = _btn("Dateien waehlen", "#1a3a5a"); self.ico_pick.setFixedWidth(170)
        _apply_std_icon(self.ico_pick, "SP_DialogOpenButton")
        pr.addWidget(self.ico_path); pr.addWidget(self.ico_pick); v.addLayout(pr)

        self.ico_list = QPlainTextEdit(); self.ico_list.setReadOnly(True); self.ico_list.setMaximumHeight(120)
        v.addWidget(self.ico_list)
        self.ico_prog = QProgressBar(); self.ico_prog.setMaximumHeight(4); self.ico_prog.setTextVisible(False); self.ico_prog.setValue(0)
        v.addWidget(self.ico_prog)
        self.push_ico_btn = _btn("Icon Pack zu GitHub pushen", "#0d4878")
        self.push_ico_btn.setMinimumHeight(46)
        _apply_std_icon(self.push_ico_btn, "SP_DialogApplyButton")
        v.addWidget(self.push_ico_btn)
        self.ico_status = QLabel(""); self.ico_status.setWordWrap(True)
        self.ico_status.setStyleSheet(f"color:{C_TEXT2};font-size:12px;background:transparent;")
        v.addWidget(self.ico_status)
        lay.addWidget(card); lay.addStretch()

        self.ico_pick.clicked.connect(self._pick)
        self.push_ico_btn.clicked.connect(self._push)
        self.pack_combo.currentTextChanged.connect(self._update_pack_hint)
        self._update_pack_hint()

    def _target_folder(self):
        return ICON_PACK_TARGETS.get(self.pack_combo.currentText(), "Icons")

    def _update_pack_hint(self):
        folder = self._target_folder()
        self.info.setText(f"Bilder auswaehlen -> werden unter {folder}/{{dateiname}} gepusht")
        self.pack_hint.setText(f"Zielordner: {folder} | ideal fuer Launcher-Varianten")

    def _pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Icons wählen", ICONS_DIR,
                                                 "Bilder (*.png *.jpg *.jpeg *.webp)")
        if paths:
            self._files = paths
            self.ico_path.setText(f"{len(paths)} Datei(en) ausgewaehlt -> {self._target_folder()}")
            self.ico_list.setPlainText("\n".join(os.path.basename(p) for p in paths))

    def _push(self):
        if not self._files: self.ico_status.setText("Keine Dateien ausgewaehlt"); return
        pat = self.mw.get_token()
        if not pat: self.ico_status.setText("Token fehlt"); return
        self.push_ico_btn.setEnabled(False); self.ico_prog.setValue(0)
        self.ico_status.setStyleSheet(f"color:{C_ACCENT};font-size:12px;background:transparent;")
        target_folder = self._target_folder()
        self.ico_status.setText(f"Pushe {target_folder}...")
        files = list(self._files)
        def _run(log, done, prog):
            try:
                pairs = [(p, f"{target_folder}/{os.path.basename(p)}") for p in files]
                pushed, skipped, errors = push_batch_parallel(pat, pairs, log, prog, skip_existing=False)
                done(True, f"✅  {target_folder}: {pushed} gepusht, {skipped} übersprungen, {errors} Fehler")
            except Exception as e:
                done(False, f"❌  {e}")
        self._w = Worker(_run)
        self._w.log.connect(lambda t: None)
        self._w.prog.connect(self.ico_prog.setValue)
        self._w.done.connect(lambda ok,msg: (self.push_ico_btn.setEnabled(True),
                                              self.ico_status.setStyleSheet(f"color:{C_OK if ok else C_ERR};font-size:12px;background:transparent;"),
                                              self.ico_status.setText(msg)))
        self._w.start()

# ══════════════════════════════════════════════════════════════════════════════
# Main Window
# ══════════════════════════════════════════════════════════════════════════════
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("The Dark Tides — GitHub Pusher")
        self.resize(1150, 780)
        self.setMinimumSize(900, 600)
        self.setStyleSheet(APP_QSS)
        app_icon = _window_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self._gh = None; self._scan = None; self._worker = None
        self._build()
        QTimer.singleShot(300, self._auto_connect)

    # ── Layout ──────────────────────────────────────────────────────────────
    def _build(self):
        root = QWidget(); root.setObjectName("root"); self.setCentralWidget(root)
        main = QVBoxLayout(root); main.setContentsMargins(0,0,0,0); main.setSpacing(0)

        # ─ Header ─
        hdr = QFrame(); hdr.setStyleSheet(f"QFrame{{background:#060c1a;border-bottom:1px solid {C_BORDER};}}")
        hdr.setFixedHeight(58)
        hl = QHBoxLayout(hdr); hl.setContentsMargins(18,0,18,0); hl.setSpacing(16)
        logo = QLabel("THE DARK TIDES"); logo.setStyleSheet(f"color:{C_ACCENT};font-size:15px;font-weight:900;letter-spacing:1px;background:transparent;")
        sub  = QLabel("GitHub Pusher"); sub.setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;")
        hl.addWidget(logo); hl.addWidget(sub); hl.addStretch()
        hl.addWidget(QLabel("Token:").setStyleSheet if False else QLabel("Token:"))
        hl.itemAt(hl.count()-1).widget().setStyleSheet(f"color:{C_TEXT2};font-size:11px;background:transparent;")
        self.tok_in = QLineEdit(TOKEN); self.tok_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.tok_in.setFixedWidth(240); self.tok_in.setFixedHeight(34)
        self.tok_in.setStyleSheet(f"background:{C_CARD2};border:1px solid {C_BORDER};border-radius:8px;color:{C_TEXT};padding:6px 10px;font-size:12px;font-family:Consolas;")
        self.conn_btn = _btn("Verbinden", "#083868"); self.conn_btn.setFixedHeight(34)
        _apply_std_icon(self.conn_btn, "SP_DialogApplyButton")
        self.status_lbl = QLabel("⬤  Nicht verbunden")
        self.status_lbl.setStyleSheet(f"color:{C_ERR};font-size:11px;font-weight:700;background:transparent;")
        hl.addWidget(self.tok_in); hl.addWidget(self.conn_btn); hl.addWidget(self.status_lbl)
        main.addWidget(hdr)

        # ─ Body ─
        body = QWidget(); bl = QHBoxLayout(body); bl.setContentsMargins(0,0,0,0); bl.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setFixedWidth(170)
        sidebar.setStyleSheet(f"QFrame{{background:#060b18;border-right:1px solid {C_BORDER};}}")
        sv = QVBoxLayout(sidebar); sv.setContentsMargins(10,12,10,12); sv.setSpacing(4)
        self._nav_btns = []
        nav_items = [
            ("SP_DesktopIcon", "Spiele"),
            ("SP_FileDialogInfoView", "Spiel Info"),
            ("SP_ComputerIcon", "Anforderungen"),
            ("SP_DirIcon", "DLCs"),
            ("SP_FileDialogDetailedView", "Versionen"),
            ("SP_DialogOpenButton", "ZIP Upload"),
            ("SP_BrowserReload", "cmds.json Reparatur"),
            ("SP_FileIcon", "Icons"),
            ("SP_DriveDVDIcon", "Game Assets"),
        ]
        for i,(icon,label) in enumerate(nav_items):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setStyleSheet(self._nav_style(False))
            b.setFixedHeight(40)
            b.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            _apply_std_icon(b, icon)
            b.clicked.connect(lambda chk, idx=i: self._nav(idx))
            sv.addWidget(b); self._nav_btns.append(b)
        sv.addStretch()
        # Add a brand-new game from just a Steam App ID: auto-fills Steam
        # metadata + Hubcap manifests/keys, then you pick a cover and 1-click push.
        self.add_appid_btn = _btn("➕ Spiel via AppID", "#0d6b3a")
        self.add_appid_btn.setFixedHeight(40)
        self.add_appid_btn.setToolTip(
            "Neues Spiel nur per App ID: Steam-Metadaten + Hubcap-Manifests werden "
            "automatisch geladen. Danach Cover wählen und '⚡ Update + GitHub Push'.")
        self.add_appid_btn.clicked.connect(self._add_by_appid)
        sv.addWidget(self.add_appid_btn)
        # Push button in sidebar
        self.push_game_btn = _btn("Push Game", f"qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1a7fe8,stop:1 #5a28c8)")
        self.push_game_btn.setFixedHeight(44)
        _apply_std_icon(self.push_game_btn, "SP_DialogApplyButton")
        self.push_game_btn.setToolTip("Pusht Spieldaten (Game Info + Requirements + DLCs + Versionen) zu GitHub")
        self.push_game_btn.clicked.connect(self._push_game)
        sv.addWidget(self.push_game_btn)
        self.delete_game_btn = _btn("Spiel loeschen", "#6e1623")
        self.delete_game_btn.setFixedHeight(40)
        _apply_std_icon(self.delete_game_btn, "SP_TrashIcon")
        self.delete_game_btn.setToolTip("Entfernt das geladene Spiel aus games.json, game_data.json, dlc_data.json und cmds.json")
        self.delete_game_btn.clicked.connect(self._delete_game)
        sv.addWidget(self.delete_game_btn)
        bl.addWidget(sidebar)

        # Pages stack
        self.stack = QStackedWidget()
        self.pg_dash  = GamesListPage(self)
        self.pg_info  = GameInfoPage()
        self.pg_reqs  = RequirementsPage()
        self.pg_dlcs  = DLCsPage()
        self.pg_vers  = VersionsPage()
        self.pg_zip   = ZipUploadPage(self)
        self.pg_cmds  = CmdsRepairPage(self)
        self.pg_icons = IconsPage(self)
        self.pg_assets = AssetsPage(self)
        for pg in [self.pg_dash, self.pg_info, self.pg_reqs, self.pg_dlcs, self.pg_vers, self.pg_zip, self.pg_cmds, self.pg_icons, self.pg_assets]:
            self.stack.addWidget(pg)
        self.pg_info._main_win = self  # back-reference for auto-fill propagation
        self.pg_info.name.textChanged.connect(lambda *_: self._sync_game_actions())
        # Let the Versions page's "Steam History laden" button know which appid
        # to query — read it from the (auto-filled) preview field.
        self.pg_vers.set_appid_provider(lambda: self.pg_info.appid.text().strip())
        bl.addWidget(self.stack)
        main.addWidget(body)

        # Push status bar at bottom
        self.push_status = QLabel("")
        self.push_status.setFixedHeight(28)
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_TEXT2};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
        main.addWidget(self.push_status)

        self.conn_btn.clicked.connect(self._connect)
        self._loaded_game_name = ""
        self._nav(0)
        self._sync_game_actions()

        # Wire Steam auto-fill → fill requirements + DLCs (instant after done signal)
        self.pg_info.steam_btn.clicked.connect(lambda: None)  # handled via _on_steam

    def _sync_game_actions(self):
        current_name = self.pg_info.name.text().strip() if hasattr(self, "pg_info") else ""
        can_delete = bool(self._gh and self._loaded_game_name and current_name == self._loaded_game_name)
        self.delete_game_btn.setEnabled(can_delete)
        if can_delete:
            self.delete_game_btn.setToolTip("Entfernt das geladene Spiel aus games.json, game_data.json, dlc_data.json und cmds.json")
        else:
            self.delete_game_btn.setToolTip("Zum Löschen zuerst ein bestehendes Spiel aus der Liste laden")

    def _nav_style(self, active):
        if active:
            return f"QPushButton{{background:rgba(26,127,232,.15);border:1px solid rgba(26,127,232,.3);border-radius:8px;color:{C_TEXT};padding:8px 10px;font-size:12px;font-weight:600;text-align:left;}}QPushButton:hover{{background:rgba(26,127,232,.2);}}"
        return f"QPushButton{{background:transparent;border:1px solid transparent;border-radius:8px;color:{C_TEXT2};padding:8px 10px;font-size:12px;font-weight:500;text-align:left;}}QPushButton:hover{{background:rgba(255,255,255,.04);color:{C_TEXT};}}"

    def _nav(self, idx):
        self.stack.setCurrentIndex(idx)
        for i,b in enumerate(self._nav_btns):
            b.setChecked(i==idx); b.setStyleSheet(self._nav_style(i==idx))

    # ── Token / Connect ──────────────────────────────────────────────────────
    def get_token(self):
        return self.tok_in.text().strip()

    def _auto_connect(self):
        if self.tok_in.text().strip(): self._connect()

    def _connect(self):
        pat = self.get_token()
        if not pat: return
        self.conn_btn.setEnabled(False); self.status_lbl.setText("⬤  Verbinde…")
        self.status_lbl.setStyleSheet(f"color:{C_WARN};font-size:11px;font-weight:700;background:transparent;")
        def _run(log, done, prog):
            gh = GitHub(pat, OWNER, REPO, BRANCH)
            ok, msg = gh.test_token()
            done(ok, msg)
        self._worker = Worker(_run)
        self._worker.done.connect(self._on_connect)
        self._worker.start()

    def _on_connect(self, ok, msg):
        self.conn_btn.setEnabled(True)
        if ok:
            self._gh = GitHub(self.get_token(), OWNER, REPO, BRANCH)
            self.status_lbl.setText(f"⬤  {msg}")
            self.status_lbl.setStyleSheet(f"color:{C_OK};font-size:11px;font-weight:700;background:transparent;")
            self._sync_game_actions()
            QTimer.singleShot(200, self._load_games_list)  # auto-load on connect
        else:
            self._gh = None
            self.status_lbl.setText(f"⬤  {msg}")
            self.status_lbl.setStyleSheet(f"color:{C_ERR};font-size:11px;font-weight:700;background:transparent;")
            self._sync_game_actions()

    # ── Game Manager ─────────────────────────────────────────────────────────
    def _load_games_list(self):
        pat = self.get_token()
        if not pat: return
        self.pg_dash.set_status("Lade…", C_WARN)
        self.pg_dash.set_progress(0)
        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                prog(20)
                games, _ = gh.get_json("games.json")
                prog(60)
                try: cmds, _ = gh.get_json("cmds.json")
                except: cmds = {}
                prog(100)
                done(True, json.dumps({"games": games, "cmds": cmds}))
            except Exception as e:
                done(False, str(e))
        w = Worker(_run)
        w.log.connect(self.pg_dash.append_log)
        w.prog.connect(self.pg_dash.set_progress)
        w.done.connect(self._on_games_list)
        w.start(); self._worker = w

    def _on_games_list(self, ok, msg):
        if not ok:
            self.pg_dash.set_status(f"Fehler: {msg}", C_ERR)
            return
        data = json.loads(msg)
        self._games_data  = data["games"]
        self._cmds_data   = data["cmds"]
        self.pg_dash.populate(data["games"], data["cmds"])

    def _save_games_order(self, ordered_games):
        pat = self.get_token()
        if not pat:
            self.pg_dash.set_status("Token fehlt", C_ERR)
            self.pg_dash.order_failed()
            return
        self.pg_dash.set_status("Speichere Reihenfolge...", C_WARN)
        self.pg_dash.set_progress(0)

        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                prog(15)
                remote_games, sha_g = gh.get_json("games.json")
                prog(45)
                name_to_game = {
                    str(g.get("name", "")).strip(): dict(g)
                    for g in remote_games
                    if str(g.get("name", "")).strip()
                }
                new_games = []
                seen = set()
                for idx, game in enumerate(ordered_games or []):
                    name = str(game.get("name", "")).strip()
                    if not name or name in seen or name not in name_to_game:
                        continue
                    entry = dict(name_to_game[name])
                    is_coming = str(entry.get("url", "")).strip().lower() in ("coming_soon", "coming soon", "coming-soon") or bool(entry.get("coming_soon"))
                    entry["coming_soon"] = is_coming
                    entry["url"] = "coming_soon" if is_coming else "steam_depot"
                    entry.pop("sort_order", None)
                    entry.pop("comingSoon", None)
                    entry.pop("newly_added", None)
                    entry.pop("is_new", None)
                    new_games.append(entry)
                    seen.add(name)
                for g in remote_games:
                    name = str(g.get("name", "")).strip()
                    if not name or name in seen:
                        continue
                    entry = dict(g)
                    entry.pop("sort_order", None)
                    entry.pop("newly_added", None)
                    entry.pop("comingSoon", None)
                    new_games.append(entry)
                prog(80)
                new_games = _sort_games_for_launcher(new_games)
                gh.put_json("games.json", new_games, sha_g, "Reorder games.json")
                prog(100)
                done(True, json.dumps(new_games))
            except Exception as e:
                done(False, str(e))

        w = Worker(_run)
        w.log.connect(self.pg_dash.append_log)
        w.prog.connect(self.pg_dash.set_progress)
        w.done.connect(self._on_save_games_order)
        w.start()
        self._worker = w

    def _on_save_games_order(self, ok, msg):
        if not ok:
            self.pg_dash.set_status(f"Fehler: {msg}", C_ERR)
            self.pg_dash.order_failed()
            return
        self._games_data = json.loads(msg)
        self.pg_dash.order_saved(self._games_data)

    def _add_by_appid(self):
        """Add a new game from just an App ID: auto Steam metadata + Hubcap
        manifests/keys. The two existing async fills do the work; the user then
        picks a cover and clicks the 1-click '⚡ Update + GitHub Push'."""
        appid, ok = QInputDialog.getText(
            self, "Spiel via AppID",
            "Steam App ID des neuen Spiels:", QLineEdit.EchoMode.Normal, "")
        if not ok:
            return
        appid = appid.strip()
        if not appid.isdigit():
            QMessageBox.warning(self, "App ID ungültig", "Bitte eine numerische Steam App ID eingeben.")
            return
        self._new_game()
        self.pg_info.steam_id.setText(appid)
        try:
            self.pg_info.appid.setText(appid)
        except Exception:
            pass
        self._nav(1)
        # Kick off both auto-fills (each runs in its own worker thread).
        try:
            self.pg_info._do_steam()
        except Exception:
            pass
        self.pg_info._fetch_hubcap(False)
        QMessageBox.information(
            self, "Spiel via AppID",
            "Lade Steam-Metadaten + Hubcap-Manifests…\n\n"
            "Wenn fertig: ein Cover/Logo wählen und '⚡ Update + GitHub Push' klicken.")

    def _new_game(self):
        """Clear all form pages and navigate to Game Info for a new game."""
        self._loaded_game_name = ""
        self.pg_info._steam_data = {}
        self.pg_info._manifests_path = ""
        self.pg_info._logo_path = ""
        self.pg_info._image_name = ""
        self.pg_info.steam_id.clear()
        self.pg_info.mf_lbl.setText("Noch nichts ausgewählt…")
        self.pg_info.logo_lbl.setText("Noch nichts ausgewählt…")
        self.pg_info.mf_info.setText("")
        self.pg_info.size.clear()
        for w in [self.pg_info.name, self.pg_info.appid, self.pg_info.dev,
                  self.pg_info.pub, self.pg_info.release, self.pg_info.genres,
                  self.pg_info.rating, self.pg_info.atr, self.pg_info.tag1,
                  self.pg_info.tag2, self.pg_info.tag3, self.pg_info.tag4,
                  self.pg_info.quote]: w.clear()
        self.pg_info.desc.clear()

        # ── Reset Coming Soon / NEW / version / release-hint / artwork ──
        # Earlier versions of this method left these widgets in whatever
        # state the previous game had. The result was that switching to a
        # "new game" inherited the previous game's flags — most often
        # "Coming Soon" stayed checked, so the new game got pushed marked
        # Coming Soon by accident. Clearing them here makes "New Game" a
        # genuinely clean slate.
        try:
            if hasattr(self.pg_info, "coming_soon_chk"):
                self.pg_info.coming_soon_chk.blockSignals(True)
                self.pg_info.coming_soon_chk.setChecked(False)
                self.pg_info.coming_soon_chk.blockSignals(False)
            if hasattr(self.pg_info, "is_new_chk"):
                self.pg_info.is_new_chk.blockSignals(True)
                self.pg_info.is_new_chk.setChecked(False)
                self.pg_info.is_new_chk.blockSignals(False)
        except Exception:
            pass
        # Optional setter widgets — only present in newer GameInfoPage builds.
        for setter_name, default in (
            ("set_version",      ""),
            ("set_release_hint", ""),
            ("set_capsule_path", ""),
            ("set_header_path",  ""),
        ):
            try:
                fn = getattr(self.pg_info, setter_name, None)
                if callable(fn):
                    fn(default)
            except Exception:
                pass

        self.pg_info._set_status("App ID eingeben → Auto-Fill befüllt alles automatisch")
        self.pg_dlcs.clear_all()
        self.pg_vers.fill([])
        self._sync_game_actions()
        self._nav(1)

    def _load_game(self, name):
        """Load all data for an existing game into the form pages."""
        pat = self.get_token()
        if not pat: return
        self.push_status.setText(f"⏳  Lade '{name}'…")
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_ACCENT};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                prog(15)
                try: gd, _ = gh.get_json("game_data.json")
                except: gd = {}
                prog(40)
                try: dd, _ = gh.get_json("dlc_data.json")
                except: dd = {}
                prog(65)
                try: cm, _ = gh.get_json("cmds.json")
                except: cm = {}
                prog(90)
                # Find appid from games list
                appid = ""
                image = ""
                size = ""
                for g in getattr(self, "_games_data", []):
                    if g.get("name") == name:
                        appid = str(g.get("appid",""))
                        image = str(g.get("image","") or "")
                        size = g.get("size","")
                        break
                # Defensiv-Layer: ein neu vom Manifest-Manager gepushtes Spiel
                # kann in game_data.json / dlc_data.json / cmds.json entweder
                # gar nicht vorhanden sein ODER mit `null` als Wert (passiert
                # wenn der Push-Vorgang abgebrochen ist). `cm[name]` kann auch
                # eine Liste oder ein String sein wenn das Schema nicht passt.
                # Ohne diese Härtung crasht `_on_game_loaded` mit AttributeError.
                gd_entry = gd.get(name)
                dd_entry = dd.get(name)
                cm_entry = cm.get(name)
                if not isinstance(gd_entry, dict): gd_entry = {}
                if not isinstance(dd_entry, list): dd_entry = []
                cm_build_id = ""
                if isinstance(cm_entry, dict):
                    cm_builds = cm_entry.get("builds") or []
                    if not isinstance(cm_builds, list): cm_builds = []
                    # Manifest Version aus cmds.json mitnehmen, damit das neue
                    # GameInfoPage-Feld beim Laden befüllt werden kann.
                    cm_build_id = str(
                        cm_entry.get("build_id")
                        or cm_entry.get("buildid")
                        or ""
                    ).strip()
                else:
                    cm_builds = []
                result = {
                    "game_data": gd_entry,
                    "dlcs":      dd_entry,
                    "builds":    cm_builds,
                    "appid":     appid,
                    "image":     image,
                    "size":      size,
                    "build_id":  cm_build_id,
                }
                prog(100)
                done(True, json.dumps(result))
            except Exception as e:
                done(False, str(e))
        w = Worker(_run)
        w.done.connect(lambda ok, msg: self._on_game_loaded(ok, msg, name))
        w.start(); self._worker = w

    def _on_game_loaded(self, ok, msg, name):
        if not ok:
            self.push_status.setText(f"❌  Laden fehlgeschlagen: {msg}")
            self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_ERR};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
            return
        try:
            d = json.loads(msg)
        except Exception as e:
            self.push_status.setText(f"❌  Ungültige Antwort vom Loader: {e}")
            self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_ERR};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
            return

        # Härtung gegen kaputte / unvollständige GitHub-Daten:
        # game_data.json kann für ein neu vom Manifest-Manager gepushtes
        # Spiel entweder fehlen (Key nicht vorhanden) oder explizit `null`
        # haben. Beides darf den Pusher nicht crashen.
        gd     = d.get("game_data") or {}
        dlcs   = d.get("dlcs") or []
        builds = d.get("builds") or []
        appid  = d.get("appid") or ""
        if not isinstance(gd, dict):     gd = {}
        if not isinstance(dlcs, list):   dlcs = []
        if not isinstance(builds, list): builds = []

        def sv(w, v):
            if not v: return
            if isinstance(w, QTextEdit): w.setPlainText(str(v))
            else: w.setText(str(v))

        # ── GameInfoPage ──
        pi = self.pg_info
        pi._steam_data = {}; pi._manifests_path = ""; pi._logo_path = ""; pi._image_name = ""

        # Reset the Coming Soon + NEW checkboxes so we start from a known
        # state, then re-set them based on what's in the loaded game's
        # entry. Without this, switching from a Coming Soon game to a
        # released one would leave the Coming Soon flag checked and the
        # next save would overwrite the released game with coming_soon=true.
        # Block signals so toggling the checkboxes doesn't fire the
        # "Coming Soon turns off NEW" mutual-exclusion handler.
        try:
            if hasattr(pi, "coming_soon_chk"):
                pi.coming_soon_chk.blockSignals(True)
                pi.coming_soon_chk.setChecked(False)
                pi.coming_soon_chk.blockSignals(False)
            if hasattr(pi, "is_new_chk"):
                pi.is_new_chk.blockSignals(True)
                pi.is_new_chk.setChecked(False)
                pi.is_new_chk.blockSignals(False)
        except Exception:
            pass

        # Find the games.json entry for this game so we can read the
        # coming_soon + is_new flags. _games_data is the master list loaded
        # by the connect/refresh flow.
        loaded_game_entry = {}
        for g in getattr(self, "_games_data", []):
            if g.get("name") == name:
                loaded_game_entry = g
                break

        # Re-apply the coming_soon flag. Tolerate both the explicit boolean
        # AND the legacy "url == coming_soon" convention used by older pushes.
        is_coming_loaded = bool(loaded_game_entry.get("coming_soon")) or \
            str(loaded_game_entry.get("url", "")).strip().lower() in (
                "coming_soon", "coming soon", "coming-soon"
            )
        # Re-apply the is_new flag. The launcher also auto-derives a
        # "fresh" badge from addedAt timestamps but the manual pin lives
        # in is_new — that's what the checkbox should reflect.
        is_new_loaded = bool(loaded_game_entry.get("is_new"))

        try:
            if is_coming_loaded and hasattr(pi, "coming_soon_chk"):
                pi.coming_soon_chk.blockSignals(True)
                pi.coming_soon_chk.setChecked(True)
                pi.coming_soon_chk.blockSignals(False)
            if is_new_loaded and not is_coming_loaded and hasattr(pi, "is_new_chk"):
                # Coming Soon and NEW are mutually exclusive in the UI
                # (a Coming Soon game can't also be NEW). If both flags
                # were set in the data, Coming Soon wins.
                pi.is_new_chk.blockSignals(True)
                pi.is_new_chk.setChecked(True)
                pi.is_new_chk.blockSignals(False)
        except Exception:
            pass

        # Optional getters — populate version + release-hint + artwork
        # paths if newer GameInfoPage builds support them.
        for setter_name, value in (
            ("set_version",      str(loaded_game_entry.get("version", "")) ),
            ("set_release_hint", str(loaded_game_entry.get("release_hint", "")) ),
            ("set_capsule_path", str(loaded_game_entry.get("capsule_path", "")) ),
            ("set_header_path",  str(loaded_game_entry.get("header_path", "")) ),
            # Manifest Version kommt aus dem Loader-Result (Quelle: cmds.json), nicht
            # aus loaded_game_entry. Direkt aus d ziehen.
            ("set_build_id",     str(d.get("build_id", "")) ),
        ):
            try:
                fn = getattr(pi, setter_name, None)
                if callable(fn):
                    fn(value)
            except Exception:
                pass

        # Hilfsfunktion: holt einen String-Feldwert aus dem game_data-Dict
        # und macht aus None/Liste-mit-Dicts/Zahl immer einen sauberen String.
        # Steam liefert genres z.B. als List of Dicts [{"id":1,"description":"Action"}],
        # ältere Daten haben es als String "Action, Adventure" oder als List of Strings.
        def _str_field(*keys):
            for k in keys:
                v = gd.get(k)
                if v is None or v == "":
                    continue
                if isinstance(v, list):
                    parts = []
                    for item in v:
                        if isinstance(item, dict):
                            parts.append(str(item.get("description") or item.get("name") or "").strip())
                        else:
                            parts.append(str(item).strip())
                    parts = [p for p in parts if p]
                    if parts:
                        return ", ".join(parts)
                else:
                    return str(v)
            return ""

        def _tag(idx):
            tags = gd.get("tags")
            if not isinstance(tags, list):
                return ""
            if idx < len(tags):
                return str(tags[idx] or "")
            return ""

        sv(pi.name,    name)
        sv(pi.appid,   appid)
        sv(pi.steam_id, appid)
        sv(pi.dev,     _str_field("developer"))
        sv(pi.pub,     _str_field("publisher"))
        sv(pi.release, _str_field("release", "release_date"))
        sv(pi.genres,  _str_field("genres", "genre"))
        sv(pi.rating,  _str_field("rating", "steam_rating"))
        sv(pi.atr,     _str_field("atr"))
        sv(pi.desc,    _str_field("desc", "description", "short_description"))
        sv(pi.size,    str(gd.get("size") or d.get("size") or ""))
        sv(pi.tag1,    _tag(0))
        sv(pi.tag2,    _tag(1))
        sv(pi.tag3,    _tag(2))
        sv(pi.tag4,    _tag(3))
        sv(pi.quote,   _str_field("quote"))
        img = d.get("image","") or gd.get("image","") or gd.get("img","")
        if img:
            pi._image_name = img
            pi.logo_lbl.setText(img)
        else:
            pi.logo_lbl.setText("Noch nichts ausgewählt…")
        self._loaded_game_name = name
        self._sync_game_actions()
        pi._set_status(f"✅  '{name}' geladen — Daten bearbeiten und dann '🚀 Push Game' klicken.", "ok")

        # ── Requirements ──
        # min_req / rec_req können None oder ein Nicht-Dict sein (z.B. wenn
        # game_data.json von einem alten Push-Format kommt) — gegen .items()
        # auf None absichern.
        min_r = gd.get("min_req") or {}
        rec_r = gd.get("rec_req") or {}
        if not isinstance(min_r, dict): min_r = {}
        if not isinstance(rec_r, dict): rec_r = {}
        req_map = {}
        for k,v in min_r.items(): req_map[f"min_{k}"] = v
        for k,v in rec_r.items(): req_map[f"rec_{k}"] = v
        if req_map: self.pg_reqs.fill(req_map)

        # ── DLCs ──
        if dlcs: self.pg_dlcs.fill(dlcs)
        else: self.pg_dlcs.clear_all()

        # ── Versions ──
        self.pg_vers.fill(builds)

        self.push_status.setText(f"✅  '{name}' geladen")
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_OK};font-size:11px;padding:0 16px;font-weight:600;border-top:1px solid {C_BORDER};")
        self._nav(1)  # go to Game Info page

    # ── Bulk Steam fill ──────────────────────────────────────────────────────
    def _steam_fill_all(self):
        pat = self.get_token()
        if not pat:
            QMessageBox.warning(self, "Token fehlt", "Zuerst verbinden.")
            return
        games = getattr(self, "_games_data", [])
        if not games:
            QMessageBox.warning(self, "Keine Spiele", "Erst 🔄 Laden klicken.")
            return
        self.pg_dash.steam_all_btn.setEnabled(False)
        self.pg_dash.set_status("⏳  Fetche Steam Daten…", C_WARN)

        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                try: gd, sha_gd = gh.get_json("game_data.json")
                except: gd, sha_gd = {}, None
                updated = 0
                total   = len(games)
                for i, g in enumerate(games):
                    name  = g.get("name","")
                    appid = str(g.get("appid",""))
                    entry = gd.get(name, {})
                    # Skip if already has all key fields
                    if entry.get("developer") and entry.get("publisher") and entry.get("release"):
                        prog(int((i+1)/total*90)); continue
                    query = appid if appid else name
                    log(f"  🔍 {name}  ({query})")
                    try:
                        sd = steam_lookup(query)
                        if not gd.get(name): gd[name] = {}
                        e = gd[name]
                        if sd.get("developer"):   e["developer"]   = sd["developer"]
                        if sd.get("publisher"):   e["publisher"]   = sd["publisher"]
                        if sd.get("release"):     e["release"]     = sd["release"]
                        if sd.get("genres"):      e["genres"]      = [x.strip() for x in sd["genres"].split(",") if x.strip()]
                        if sd.get("desc") and not e.get("desc"): e["desc"] = sd["desc"]
                        req = {}
                        if sd.get("min_os") or sd.get("min_cpu"):
                            req["min_req"] = {k.replace("min_",""):v for k,v in sd.items() if k.startswith("min_") and v}
                        if sd.get("rec_os") or sd.get("rec_cpu"):
                            req["rec_req"] = {k.replace("rec_",""):v for k,v in sd.items() if k.startswith("rec_") and v}
                        if req: e.update(req)
                        updated += 1
                        log(f"    ✅ {name}  —  {sd.get('developer','')} / {sd.get('publisher','')}")
                    except Exception as se:
                        log(f"    ⚠ {name}: {se}")
                    prog(int((i+1)/total*90))
                    time.sleep(0.5)   # rate limit
                # Push updated game_data.json
                log(f"\n  ☁  Pushe game_data.json ({updated} aktualisiert)…")
                gh.put_json("game_data.json", gd, sha_gd, f"Bulk Steam fill: {updated} games updated")
                prog(100)
                done(True, f"✅  {updated}/{total} Spiele aktualisiert")
            except Exception as e:
                done(False, f"❌  {e}")

        w = Worker(_run)
        w.log.connect(self.pg_dash.append_log)
        w.prog.connect(self.pg_dash.set_progress)
        def _on_done(ok, msg):
            self.pg_dash.steam_all_btn.setEnabled(True)
            self.pg_dash.set_status(msg, C_OK if ok else C_ERR)
            self.pg_dash.append_log(msg)
        w.done.connect(_on_done)
        w.start(); self._worker = w
        self._nav(0)  # show log

    # ── Steam data propagation ───────────────────────────────────────────────
    def _apply_steam_data(self):
        reqs = self.pg_info.get_steam_reqs()
        if any(reqs.values()):
            self.pg_reqs.fill(reqs)
        dlcs = self.pg_info.get_steam_dlcs()
        if dlcs:
            self.pg_dlcs.fill(dlcs)

    # ── Dashboard actions ────────────────────────────────────────────────────
    def _log(self, text):
        self.pg_dash.append_log(text)

    def _run_worker(self, fn):
        if self._worker and self._worker.isRunning(): return
        self._worker = Worker(fn)
        self._worker.log.connect(self._log)
        self._worker.prog.connect(self.pg_dash.set_progress)
        self._worker.start()

    def _do_scan(self):
        self._log("═"*52 + "\n🔍 Scanne lokale Dateien…")
        def fn(log, done, prog):
            self._scan = scan_local(log)
            done(True, "Scan abgeschlossen")
        self._run_worker(fn)

    def _do_gen_cmds(self):
        self._log("═"*52 + "\n📋 Generiere cmds.json…")
        def fn(log, done, prog):
            build_cmds_json(log); done(True, "cmds.json fertig")
        self._run_worker(fn)

    def _do_gen_games(self):
        self._log("═"*52 + "\n🎮 Generiere games.json…")
        def fn(log, done, prog):
            if not self._scan:
                self._scan = scan_local(log)
            cmds_path = os.path.join(BASE, "cmds.json")
            cmds = {}
            if os.path.exists(cmds_path):
                with open(cmds_path, encoding="utf-8") as f: cmds = json.load(f)
            if not cmds: cmds = build_cmds_json(log)
            available_icons = set()
            if os.path.isdir(ICONS_DIR):
                available_icons = {f for f in os.listdir(ICONS_DIR) if f.lower().endswith((".png",".jpg",".jpeg",".webp"))}
            games = []
            for key, gd in cmds.items():
                dname = _KNOWN_DISPLAY.get(key,(gd.get("game",key),))[0]
                img   = _KNOWN_DISPLAY.get(key,("",""))[1]
                appid = _first_appid_from_cmd_entry(gd)
                steam_img = _steam_library_image(appid)
                if img not in available_icons:
                    nc = key.lower().replace(" ","").replace("'","").replace(":","")
                    for ic in available_icons:
                        s = ic.lower().replace(".png","").replace("_","").replace("-","").replace(" ","")
                        if nc.startswith(s[:6]) or s in nc: img=ic; break
                size = _game_size_gb_from_cmd_entry(gd, key)
                is_coming = not gd.get("depots")
                games.append({"name":dname,"url":"steam_depot" if not is_coming else "coming_soon",
                               "coming_soon":is_coming,
                               "image":steam_img or img,"appid":appid,
                               "size":size,"build_id":str(gd.get("build_id",""))})
            games = _sort_games_for_launcher(games)
            out = os.path.join(BASE,"games.json")
            with open(out,"w",encoding="utf-8") as f: json.dump(games,f,indent=2,ensure_ascii=False)
            log(f"  ✅ games.json — {len(games)} Spiele → {out}")
            done(True, f"games.json fertig ({len(games)} Spiele)")
        self._run_worker(fn)

    def _do_push_all(self):
        if not self._gh: return
        self._log("═"*52 + "\n☁ Pushe alles…")
        skip = self.pg_dash.chk_skip.isChecked()
        def fn(log, done, prog):
            if not self._scan: self._scan = scan_local(log)
            sc = self._scan
            files = (sc.get("manifests",[]) + sc.get("icons",[]) +
                     sc.get("icons_2k",[]) + sc.get("icons_4k",[]))
            if sc.get("cmds_json"): files.append((sc["cmds_json"],"cmds.json"))
            if sc.get("games_json"): files.append((sc["games_json"],"games.json"))
            p,s,e = push_batch_parallel(self._gh.token, files, log, prog, skip)
            done(True, f"Fertig — {p} gepusht, {s} übersprungen, {e} Fehler")
        self._run_worker(fn)

    def _do_push_mani(self):
        if not self._gh: return
        self._log("═"*52 + "\n📦 Pushe Manifests…")
        skip = self.pg_dash.chk_skip.isChecked()
        def fn(log, done, prog):
            if not self._scan: self._scan = scan_local(log)
            files = self._scan.get("manifests",[])
            p,s,e = push_batch_parallel(self._gh.token, files, log, prog, skip)
            done(True, f"Fertig — {p} gepusht, {s} übersprungen, {e} Fehler")
        self._run_worker(fn)

    def _do_push_icons(self):
        if not self._gh: return
        self._log("═"*52 + "\n🖼 Pushe Icons…")
        skip = self.pg_dash.chk_skip.isChecked()
        def fn(log, done, prog):
            if not self._scan: self._scan = scan_local(log)
            files = (self._scan.get("icons",[]) + self._scan.get("icons_2k",[]) +
                     self._scan.get("icons_4k",[]) + self._scan.get("icons_original",[]))
            p,s,e = push_batch_parallel(self._gh.token, files, log, prog, skip)
            done(True, f"Fertig — {p} gepusht, {s} übersprungen, {e} Fehler")
        self._run_worker(fn)

    # ── Push Game to GitHub ──────────────────────────────────────────────────
    def _push_game(self):
        pat = self.get_token()
        if not pat:
            QMessageBox.warning(self, "Token fehlt", "Bitte zuerst GitHub Token eingeben und verbinden.")
            return
        info = self.pg_info.get_data()
        if not info["name"]:
            self._nav(1)
            QMessageBox.warning(self, "Name fehlt", "Steam App ID eingeben und Auto-Fill klicken!")
            return
        if not info["image"] and not str(info.get("appid", "")).strip().isdigit():
            self._nav(1)
            QMessageBox.warning(self, "Bild fehlt", "Bitte eine Steam App ID eingeben oder ein Cover auswählen.")
            return
        self.push_game_btn.setEnabled(False)
        self.delete_game_btn.setEnabled(False)
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_ACCENT};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
        self.push_status.setText(f"⏳  Pushe '{info['name']}' zu GitHub…")
        reqs             = self.pg_reqs.get_data()
        dlcs             = self.pg_dlcs.get_data()
        versions         = self.pg_vers.get_data(info["name"])
        manifests_path   = self.pg_info.get_manifests_path()
        logo_path        = self.pg_info.get_logo_path()
        image_name       = info["image"].strip() or _steam_library_image(info["appid"])
        if info["image"].strip() and logo_path and os.path.isfile(logo_path):
            image_name = _repo_icon_name(info["name"], logo_path)
            self.pg_info._image_name = image_name
        try:
            size_value = float(info["size"]) if str(info["size"]).strip() else None
        except Exception:
            size_value = None

        # Pull the new GameInfoPage state (Coming Soon / NEW / version / release-hint
        # / capsule / header). Defensive getattr() so the older flow keeps working
        # even if the user is on a build of GameInfoPage that doesn't have these.
        is_coming     = bool(getattr(self.pg_info, "is_coming_soon",  lambda: False)())
        marked_new    = bool(getattr(self.pg_info, "is_marked_new",   lambda: False)())
        version_text  = str(getattr(self.pg_info, "get_version",      lambda: "")())
        release_hint  = str(getattr(self.pg_info, "get_release_hint", lambda: "")())
        capsule_path  = str(getattr(self.pg_info, "get_capsule_path", lambda: "")())
        header_path   = str(getattr(self.pg_info, "get_header_path",  lambda: "")())
        # Manueller Manifest Version-Override aus dem neuen Eingabefeld. Wenn leer
        # gelassen, fällt der Push auf den Auto-Scan in analyze_folder zurück
        # (so funktioniert die alte Bulk-Logik unverändert weiter).
        manual_build_id = str(getattr(self.pg_info, "get_build_id", lambda: "")()).strip()
        if manual_build_id and not re.fullmatch(r"\d+", manual_build_id):
            QMessageBox.warning(self, "Manifest Version ungültig",
                f"Die Steam Manifest Version muss aus reinen Ziffern bestehen.\n"
                f"'{manual_build_id}' wird ignoriert.")
            manual_build_id = ""

        # Build payload
        asset_folder = _asset_folder_name(info["name"])
        game_entry = {
            "name":  info["name"],
            # When Coming Soon is on, we set url to "coming_soon" so older
            # launcher builds (which only check the url field, not the boolean)
            # also recognize it. New builds read the explicit `coming_soon: bool`.
            "url":   "coming_soon" if is_coming else "steam_depot",
            "image": image_name,
            "appid": info["appid"],
            "asset_folder": asset_folder,
            "coming_soon": is_coming,
        }
        if marked_new:
            # Manual NEW pin — overrides the launcher's automatic 14-day window.
            game_entry["is_new"] = True
        # addedAt should ONLY get set when this is a fresh entry — not
        # every time the user re-saves a game to fix a typo. Otherwise the
        # NEW-badge 14-day auto-expiration in the launcher would reset on
        # every push, leaving old games permanently flagged as NEW.
        existing_added_at = None
        for g in getattr(self, "_games_data", []):
            if g.get("name") == info["name"]:
                existing_added_at = g.get("addedAt") or g.get("added_at")
                break
        if existing_added_at:
            try:
                game_entry["addedAt"] = int(existing_added_at)
            except (ValueError, TypeError):
                game_entry["addedAt"] = int(time.time() * 1000)
        else:
            # Fresh entry — stamp now.
            game_entry["addedAt"] = int(time.time() * 1000)
        if size_value is not None:
            game_entry["size"] = size_value
        game_data = {
            "name":      info["name"],
            "developer": info["developer"],
            "publisher": info["publisher"],
            "release":   info["release"],
            "genres":    [g.strip() for g in info["genres"].split(",") if g.strip()],
            "rating":    info["rating"],
            "atr":       info["atr"],
            "desc":      info["desc"],
            "tags":      [t for t in [info["tag1"],info["tag2"],info["tag3"],info["tag4"]] if t],
            "quote":     info["quote"],
            "appid":     info["appid"],
            **reqs,
        }
        # Optional version / release-date hint. Only emit them if the user
        # actually filled them in — empty strings would clutter game_data.json.
        if version_text:
            game_data["version"] = version_text
        if release_hint:
            game_data["release_date"] = release_hint
        name = info["name"]
        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                prog(5)
                # ── Logo push ──
                if logo_path and os.path.isfile(logo_path):
                    with open(logo_path, "rb") as f: logo_data = f.read()
                    gh.push(f"Icons/{image_name}", logo_data, f"Add logo {image_name}")
                    log(f"  ✅ Icons/{image_name}"); prog(15)
                # ── Manifests push (per-file, NOT zipped) ──
                # The launcher reads individual .manifest/.key files from
                # Manifests/<folder>/<file> on GitHub. Pushing a single .zip
                # would be useless because the launcher can't unpack it.
                # We preserve the original folder name (including any
                # "Manifests and Keys" suffix) so cmds.json's manifest_folder
                # entry points at the correct directory.
                src_dir = None  # also referenced later for cmds.json depot derivation
                if manifests_path:
                    folder_name = None
                    if os.path.isfile(manifests_path) and manifests_path.lower().endswith(".zip"):
                        # The user picked a .zip — extract it to a temp dir
                        # and push the individual files. The folder name is
                        # taken from the zip's stem.
                        import tempfile, zipfile
                        zip_stem = os.path.splitext(os.path.basename(manifests_path))[0]
                        # If the user named the zip "<Game>" (without the
                        # suffix), add "Manifests and Keys" so the layout on
                        # GitHub matches what the launcher expects when no
                        # explicit manifest_folder is set.
                        if "Manifests and Keys" not in zip_stem:
                            folder_name = f"{zip_stem} Manifests and Keys"
                        else:
                            folder_name = zip_stem
                        tmp_dir = tempfile.mkdtemp(prefix="gu_mf_")
                        with zipfile.ZipFile(manifests_path, "r") as zf:
                            zf.extractall(tmp_dir)
                        # If the zip contained a single subfolder, dive into it.
                        entries = [e for e in os.listdir(tmp_dir)]
                        if len(entries) == 1 and os.path.isdir(os.path.join(tmp_dir, entries[0])):
                            src_dir = os.path.join(tmp_dir, entries[0])
                        else:
                            src_dir = tmp_dir
                    elif os.path.isdir(manifests_path):
                        # User picked the folder directly — keep its name
                        # exactly as it is on disk so the suffix is preserved.
                        folder_name = os.path.basename(manifests_path.rstrip("/\\"))
                        src_dir = manifests_path

                    if src_dir and folder_name:
                        # AppID-key the remote folder: read the <appid>.key/.lua in
                        # the folder and push to Manifests/<AppID> instead of the
                        # game name. Falls back to the folder name if no key found.
                        _rf = remote_manifest_folder(src_dir, folder_name)
                        _stem = _rf.split("/", 1)[1]
                        # Collect launcher files plus build metadata in the folder.
                        # include_lua=True so the .lua ships alongside .manifest/.key —
                        # the app's downloader can read depot keys straight from it
                        # (manifest + lua), matching the CSF/Hubcap layout.
                        files_to_push = []
                        for fn in sorted(os.listdir(src_dir)):
                            if not _is_bundle_metadata_file(fn, include_lua=True):
                                continue
                            local = os.path.join(src_dir, fn)
                            repo  = f"{_rf}/{fn}"
                            files_to_push.append((local, repo))
                        if files_to_push:
                            local_names = {os.path.basename(local) for local, _ in files_to_push}
                            try:
                                remote = gh.list_folder_files(_rf)
                                stale = [
                                    info for fname, info in sorted(remote.items())
                                    if _is_bundle_metadata_file(fname, include_lua=True)
                                    and fname not in local_names
                                ]
                                if stale:
                                    log(f"  🧹 Entferne {len(stale)} alte Manifest/Key/Lua Dateien aus {_rf}/")
                                    removed = 0
                                    for info in stale:
                                        if gh.delete_path(info["path"], sha=info.get("sha"), msg=f"Remove stale manifest bundle file for {name}"):
                                            removed += 1
                                    log(f"  ✅ Alte Bundle-Dateien gelöscht: {removed}")
                            except Exception as e:
                                log(f"  ⚠ Remote-Cleanup übersprungen: {e}")
                            log(f"  📦  {len(files_to_push)} Manifest/Key/Build Dateien → {_rf}/")
                            pushed, skipped, errors = push_batch_parallel(
                                pat, files_to_push, log, None,
                                skip_existing=False, max_workers=6
                            )
                            log(f"  ✅ Manifests gepusht: {pushed} OK, {skipped} übersprungen, {errors} Fehler")
                        else:
                            log(f"  ⚠ Keine .manifest/.key Dateien in {src_dir}")
                        # Remember the folder name so cmds.json gets the right path.
                        manifests_folder_pushed = _stem
                        prog(28)
                    else:
                        manifests_folder_pushed = None
                else:
                    manifests_folder_pushed = None

                # ── Per-game artwork push ─────────────────────────────────
                # If the user picked explicit Main Page Icon (capsule),
                # Download Page Icon (header), and/or logo artwork, upload them
                # to the same path scheme the launcher reads:
                #     assets/<Game_With_Underscores>/{capsule,header,logo}.<ext>
                asset_folder = game_entry.get("asset_folder") or _asset_folder_name(name)  # e.g. "Crimson_Desert"
                asset_pairs = []
                for kind, src in (("capsule", capsule_path), ("header", header_path), ("logo", logo_path)):
                    if not src or not os.path.isfile(src):
                        continue
                    ext = os.path.splitext(src)[1].lower()
                    if ext not in ASSET_EXTS:
                        ext = ".png"
                    asset_pairs.append((src, f"assets/{asset_folder}/{kind}{ext}"))
                if not asset_pairs:
                    asset_pairs = collect_single_game_assets(ASSETS_DIR, name)
                if asset_pairs:
                    pushed, skipped, errors = push_batch_parallel(
                        pat, asset_pairs, log, None,
                        skip_existing=False, max_workers=min(4, len(asset_pairs))
                    )
                    log(f"  ✅ Assets gepusht: {pushed} OK, {skipped} übersprungen, {errors} Fehler")
                    prog(35)

                # ── games.json ──
                try: games, sha_g = gh.get_json("games.json")
                except: games, sha_g = [], None
                new_key = _game_dedupe_key(game_entry)
                existing_index = next((i for i, g in enumerate(games)
                                       if g.get("name") == name or _game_dedupe_key(g) == new_key), None)
                existing_game = games[existing_index] if existing_index is not None else {}
                merged_game = dict(existing_game or {})
                for key, value in game_entry.items():
                    if key in ("image", "appid") and not value:
                        continue
                    if key == "size" and value in (None, "", 0) and merged_game.get("size"):
                        continue
                    merged_game[key] = value
                if existing_index is None:
                    merged_game["addedAt"] = int(time.time() * 1000)
                else:
                    previous_added = _game_added_at_ms(existing_game) or _game_added_at_ms(merged_game)
                    if previous_added:
                        merged_game["addedAt"] = previous_added
                merged_game.pop("added_at", None)
                merged_game.pop("newly_added", None)
                games = [dict(g) for g in games
                         if g.get("name") != name and _game_dedupe_key(g) != new_key]
                for entry in games:
                    entry.pop("newly_added", None)
                    entry.pop("sort_order", None)
                games.append(merged_game)
                games = _sort_games_for_launcher(games)
                gh.put_json("games.json", games, sha_g, f"Add {name} to games.json")
                log(f"  ✅ games.json"); prog(45)
                # ── game_data.json ──
                try: gd, sha_gd = gh.get_json("game_data.json")
                except: gd, sha_gd = {}, None
                gd[name] = {k:v for k,v in game_data.items() if k!="name"}
                gh.put_json("game_data.json", gd, sha_gd, f"Add {name} to game_data.json")
                log(f"  ✅ game_data.json"); prog(65)
                # ── dlc_data.json ──
                try: dd, sha_dd = gh.get_json("dlc_data.json")
                except: dd, sha_dd = {}, None
                if dlcs: dd[name] = dlcs
                else: dd.pop(name, None)
                gh.put_json("dlc_data.json", dd, sha_dd, f"Add {name} DLCs")
                log(f"  ✅ dlc_data.json"); prog(80)
                # ── cmds.json ──────────────────────────────────────────────
                # The launcher's getDownloadProfile() reads this to know which
                # manifest IDs + depot keys to feed the native engine. If a game
                # has no entry here, the launcher shows
                #     "No download data found for this game in cmds.json."
                # Three cases to handle:
                #   1) User edited the Versions tab → write a `builds` block
                #      with one entry per version (multi-build games).
                #   2) User pushed manifests but didn't fill in versions →
                #      analyze the just-pushed folder and write a `depots`
                #      block (the simple single-build path that the launcher
                #      also accepts).
                #   3) User pushed neither manifests nor versions (e.g. only
                #      cosmetic update like description / capsule) → keep the
                #      existing cmds entry intact instead of deleting it.
                try: cm, sha_cm = gh.get_json("cmds.json")
                except: cm, sha_cm = {}, None
                if versions:
                    # Path 1 — explicit versions list.
                    cm[name] = {"game":name, "builds":[
                        {"label":v.get("label"),"type":v["type"],"number":v["number"],
                         "size":v.get("size",0),"is_latest":v.get("is_latest",False),
                         "manifest_folder":v["manifest_folder"]} for v in versions
                    ]}
                elif manifests_folder_pushed and src_dir:
                    # Path 2 — auto-derive depots from the manifest files we
                    # just pushed. analyze_folder already does the parsing so
                    # the on-GitHub format matches what build_cmds_json
                    # produces in bulk-mode.
                    derived = analyze_folder(src_dir, manifests_folder_pushed)
                    if derived and derived.get("depots"):
                        cm[name] = {
                            "game": name,
                            "manifest_folder": f"Manifests/{manifests_folder_pushed}",
                            "key_file": derived.get("key_file", ""),
                            "depots":   derived["depots"],
                        }
                        # analyze_folder schreibt build_id-Felder direkt in
                        # `derived` wenn es lokal eine exakte Quelle findet.
                        # Diese Felder MÜSSEN in den Launcher-Format-Felder
                        # gesetzt werden (build_id_source, build_id_exact,
                        # per-depot target_buildid). apply_buildid_to_cmds_entry
                        # macht genau das in einem Rutsch.
                        exact_build_id = str(derived.get("build_id") or derived.get("buildid") or "").strip()
                        if exact_build_id:
                            apply_buildid_to_cmds_entry(cm[name], exact_build_id, source="analyze_folder")
                            log(f"  ↳ cmds.json: {len(derived['depots'])} depots + Manifest Version {exact_build_id} (lokal)")
                        else:
                            log(f"  ↳ cmds.json: {len(derived['depots'])} depots aus Manifests abgeleitet")
                    elif name not in cm:
                        # No depots and no existing entry — write at least a
                        # stub so the launcher doesn't 404 on this game.
                        cm[name] = {
                            "game": name,
                            "manifest_folder": f"Manifests/{manifests_folder_pushed}",
                            "depots": [],
                        }
                # Path 3 (else): leave whatever's already there in `cm` alone.

                # ── Auto-Resolver Fallback ────────────────────────────────
                # Falls KEINE manuelle Manifest Version vom GameInfoPage-Feld gesetzt
                # ist UND wir nach den obigen Pfaden noch keinen build_id in
                # cm[name] haben, versuchen wir noch steamcmd.net als
                # letzten Fallback. ZUSÄTZLICH ziehen wir IMMER die echten
                # Depot-Namen und -Größen von steamcmd, damit:
                #   • cmds.json[name].depots[i].label = "EA SPORTS FC 26 - Englisch"
                #     statt "Depot 2"
                #   • cmds.json[name].depots[i].size = echter Byte-Wert
                #     (für EA FC 26 / Total War Warhammer III die richtige
                #     Größe statt "300 MB" oder "TBD GB")
                if isinstance(cm.get(name), dict):
                    has_bid = bool(str(cm[name].get("build_id") or cm[name].get("buildid") or "").strip())
                    depots_for_resolve = cm[name].get("depots") or []
                    appid_for_resolve = ""
                    for d in depots_for_resolve:
                        if isinstance(d, dict) and d.get("app"):
                            appid_for_resolve = str(d.get("app")).strip(); break
                    if not appid_for_resolve:
                        appid_for_resolve = info.get("appid", "")

                    if appid_for_resolve and depots_for_resolve:
                        # IMMER Depot-Metadaten holen — Namen + Größen
                        try:
                            depot_meta = steamcmd_depot_metadata_multi(depots_for_resolve, appid_for_resolve)
                        except Exception:
                            depot_meta = {}
                        if depot_meta:
                            renamed, sized = apply_depot_metadata_to_entry(cm[name], depot_meta)
                            total_gb = cm[name].get("size_gb")
                            log(f"  ↳ cmds.json: {renamed} Depot-Namen + {sized} Größen von Steam"
                                + (f" (Total: {total_gb} GB)" if total_gb else ""))

                        # ── Manifest Version auflösen — steamcmd AUTORITATIV ──────────
                        # Priorität:
                        #   1. steamcmd (live, manifest-verifiziert) — GEWINNT
                        #      immer wenn es matchen kann, auch über stale lokale
                        #      ODER manuell gesetzte Werte. (007-Fix: manuell
                        #      23388781 → steamcmd 23430993, Manifest passt zu public.)
                        #   2. manueller Wert vom Feld — nur wenn steamcmd NICHT
                        #      matchen kann (Manifest weicht vom public-branch ab).
                        #   3. bereits in cm[name] vorhandener Wert — behalten.
                        old_bid = str(cm[name].get("build_id") or cm[name].get("buildid") or "").strip()
                        try:
                            auto_bid, auto_src = steamcmd_resolve_buildid(appid_for_resolve, depots_for_resolve)
                        except Exception:
                            auto_bid, auto_src = "", ""
                        if auto_bid:
                            apply_buildid_to_cmds_entry(cm[name], auto_bid, source=auto_src)
                            if old_bid and old_bid != auto_bid:
                                log(f"  ↳ cmds.json: Manifest Version {old_bid} → {auto_bid} (steamcmd, autoritativ)")
                            else:
                                log(f"  ↳ cmds.json: Manifest Version {auto_bid} (steamcmd public-Match)")
                        elif manual_build_id:
                            apply_buildid_to_cmds_entry(cm[name], manual_build_id, source="manual")
                            log(f"  ↳ cmds.json: Manifest Version {manual_build_id} (manuell — steamcmd kein public-Match)")
                        elif old_bid:
                            log(f"  ↳ cmds.json: Manifest Version {old_bid} behalten (steamcmd kein Match, kein manueller Wert)")
                        else:
                            log(f"  ↳ cmds.json: kein Manifest Version auflösbar")

                # ── Manueller Manifest Version-Fallback wenn kein appid/depots ─────
                # Spiel ohne Depots (z.B. Coming-Soon-Stub) aber mit manuellem
                # Manifest Version-Feld → trotzdem setzen.
                if manual_build_id and not (isinstance(cm.get(name), dict) and (cm[name].get("depots") or cm[name].get("builds"))):
                    if name not in cm or not isinstance(cm.get(name), dict):
                        cm[name] = {"game": name, "depots": []}
                    if not str(cm[name].get("build_id") or "").strip():
                        apply_buildid_to_cmds_entry(cm[name], manual_build_id, source="manual")
                        log(f"  ↳ cmds.json: Manifest Version = {manual_build_id} (manuell, kein Depot-Match möglich)")

                gh.put_json("cmds.json", cm, sha_cm, f"Sync {name} builds")
                log(f"  ✅ cmds.json"); prog(95)
                prog(100)
                parts = ["games.json", "game_data.json", "dlc_data.json", "cmds.json"]
                if manifests_folder_pushed:
                    parts.insert(0, f"Manifests/{manifests_folder_pushed}/")
                if logo_path: parts.insert(0, "Logo")
                done(True, f"✅  '{name}' gepusht!  ({', '.join(parts)})")
            except Exception as e:
                done(False, f"❌  Fehler: {e}")

        self._worker = Worker(_run)
        self._worker.log.connect(self._log)
        self._worker.prog.connect(self.pg_dash.set_progress)
        self._worker.done.connect(self._on_push_game)
        self._worker.start()
        self._nav(0)  # switch to dashboard to show log

    def _delete_game(self):
        pat = self.get_token()
        if not pat:
            QMessageBox.warning(self, "Token fehlt", "Bitte zuerst GitHub Token eingeben und verbinden.")
            return
        info = self.pg_info.get_data()
        name = info.get("name", "").strip()
        if not name:
            self._nav(1)
            QMessageBox.warning(self, "Kein Spiel geladen", "Lade zuerst ein Spiel, das du entfernen möchtest.")
            return
        ask = QMessageBox.question(
            self,
            "Spiel löschen",
            f"Soll '{name}' wirklich aus dem Launcher entfernt werden?\n\n"
            "Entfernt Daten aus games.json, game_data.json, dlc_data.json und cmds.json.\n"
            "Falls vorhanden, wird auch das Logo in Icons gelöscht.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ask != QMessageBox.StandardButton.Yes:
            return
        self.push_game_btn.setEnabled(False)
        self.delete_game_btn.setEnabled(False)
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{C_ACCENT};font-size:11px;padding:0 16px;border-top:1px solid {C_BORDER};")
        self.push_status.setText(f"⏳  Lösche '{name}' aus GitHub…")

        def _run(log, done, prog):
            try:
                gh = GitHub(pat, OWNER, REPO, BRANCH)
                prog(8)
                try:
                    games, sha_g = gh.get_json("games.json")
                except Exception:
                    games, sha_g = [], None
                removed = next((g for g in games if g.get("name") == name), None)
                image_name = os.path.basename(str((removed or {}).get("image", "")).replace("\\", "/"))
                games = [g for g in games if g.get("name") != name]
                gh.put_json("games.json", games, sha_g, f"Delete {name} from games.json")
                log("  ✅ games.json"); prog(30)

                try:
                    gd, sha_gd = gh.get_json("game_data.json")
                except Exception:
                    gd, sha_gd = {}, None
                gd.pop(name, None)
                gh.put_json("game_data.json", gd, sha_gd, f"Delete {name} from game_data.json")
                log("  ✅ game_data.json"); prog(50)

                try:
                    dd, sha_dd = gh.get_json("dlc_data.json")
                except Exception:
                    dd, sha_dd = {}, None
                dd.pop(name, None)
                gh.put_json("dlc_data.json", dd, sha_dd, f"Delete {name} from dlc_data.json")
                log("  ✅ dlc_data.json"); prog(68)

                try:
                    cm, sha_cm = gh.get_json("cmds.json")
                except Exception:
                    cm, sha_cm = {}, None
                cm.pop(name, None)
                gh.put_json("cmds.json", cm, sha_cm, f"Delete {name} from cmds.json")
                log("  ✅ cmds.json"); prog(86)

                if image_name:
                    try:
                        if gh.delete_path(f"Icons/{image_name}", msg=f"Delete logo {image_name}"):
                            log(f"  ✅ Icons/{image_name}")
                    except Exception as img_err:
                        log(f"  ⚠ Logo nicht gelöscht: {img_err}")
                prog(100)
                done(True, f"✅  '{name}' wurde aus den Launcher-Daten entfernt.")
            except Exception as e:
                done(False, f"❌  Fehler: {e}")

        self._worker = Worker(_run)
        self._worker.log.connect(self._log)
        self._worker.prog.connect(self.pg_dash.set_progress)
        self._worker.done.connect(self._on_delete_game)
        self._worker.start()
        self._nav(0)

    def _on_delete_game(self, ok, msg):
        self.push_game_btn.setEnabled(True)
        color = C_OK if ok else C_ERR
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{color};font-size:11px;padding:0 16px;font-weight:600;border-top:1px solid {C_BORDER};")
        self.push_status.setText(msg)
        self._log(msg)
        if ok:
            self._loaded_game_name = ""
            self._new_game()
            self._nav(0)
            QTimer.singleShot(150, self._load_games_list)
        else:
            self._sync_game_actions()

    def _on_push_game(self, ok, msg):
        self.push_game_btn.setEnabled(True)
        color = C_OK if ok else C_ERR
        self.push_status.setStyleSheet(f"background:{C_CARD};color:{color};font-size:11px;padding:0 16px;font-weight:600;border-top:1px solid {C_BORDER};")
        self.push_status.setText(msg)
        self._log(msg)
        if ok:
            self._loaded_game_name = self.pg_info.name.text().strip()
            self._sync_game_actions()
            QTimer.singleShot(150, self._load_games_list)
        else:
            self._sync_game_actions()


# ══════════════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
