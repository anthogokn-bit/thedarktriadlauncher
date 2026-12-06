#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Steam Safe Metadata Organizer

Builds a local, sanitized metadata export for the configured game list.

It intentionally does not log in to Steam, dump depot keys, read key contents,
or upload .key/.manifest binaries. Optional GitHub upload only sends generated
.txt/.json/.acf metadata files.
"""

import base64
import json
import os
import time
import tkinter as tk
import urllib.error
import urllib.request
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, Iterable, List, Optional, Tuple


GAME_APP_IDS: Dict[str, str] = {
    "PRAGMATA": "3357650",
    "Assassins Creed Mirage": "3035570",
    "Assassins Creed Shadows": "3159330",
    "Atomic Heart": "668580",
    "Avatar Frontiers of Pandora": "2840770",
    "Black Myth Wukong": "2358720",
    "Borderlands 4": "1285190",
    "CODE VEIN II": "2362060",
    "Construction Simulator": "1273400",
    "Crimson Desert": "3321460",
    "DOOM The Dark Ages": "3017860",
    "Dead Space 2023": "1693980",
    "Demon Slayer Chronicles 2": "2928600",
    "Dragons Dogma 2": "2054970",
    "EA SPORTS FC 24": "2195250",
    "EA SPORTS FC 25": "2669320",
    "EA SPORTS FC 26": "3405690",
    "EA SPORTS Madden NFL 26": "3230400",
    "EA SPORTS WRC": "1849250",
    "F1 25": "3059520",
    "FINAL FANTASY XV": "637650",
    "Football Manager 26": "3551340",
    "GRID Legends": "1307710",
    "Hogwarts Legacy": "990080",
    "Jurassic World Evolution 2": "1244460",
    "Life is Strange Reunion": "2624870",
    "Like a Dragon Infinite Wealth": "2072450",
    "Mafia The Old Country": "1941540",
    "Marvels Midnight Suns": "368260",
    "Monster Hunter Wilds": "2246340",
    "Mortal Kombat 1": "1971870",
    "NBA 2K26": "3472040",
    "Need for Speed Unbound": "1846380",
    "Persona 3 Reload": "2161700",
    "Persona 4 Golden": "1113000",
    "Persona 5 Royal": "1687950",
    "Planet Coaster 2": "2688950",
    "Planet Zoo": "703080",
    "Prince of Persia The Lost Crown": "2751000",
    "Resident Evil Requiem": "3764200",
    "SONIC X SHADOW GENERATIONS": "2513280",
    "Sniper Elite Resistance": "2169200",
    "Sonic Frontiers": "1237320",
    "Star Wars Outlaws": "2842040",
    "Stellar Blade": "3489700",
    "Street Fighter 6": "1364780",
    "The First Berserker Khazan": "2680010",
    "Two Point Campus": "1649080",
    "Undisputed": "1451190",
    "WWE 2K26": "3717070",
    "Warhammer 40K Chaos Gate": "1611910",
    "Yakuza Kiwami 3": "3937550",
}

ALIASES = {
    "Dead Space 2023": "Dead Space",
    "Demon Slayer Chronicles 2": "Demon Slayer -Kimetsu no Yaiba- The Hinokami Chronicles 2",
    "FINAL FANTASY XV": "FINAL FANTASY XV WINDOWS EDITION",
    "Warhammer 40K Chaos Gate": "Warhammer 40,000 Chaos Gate - Daemonhunters",
    "Yakuza Kiwami 3": "Yakuza Kiwami 3 & Dark Ties",
}

SAFE_UPLOAD_SUFFIXES = {".txt", ".json", ".acf"}
NEVER_UPLOAD_SUFFIXES = {".key", ".manifest"}


def appdata_dir() -> Optional[Path]:
    value = os.environ.get("APPDATA")
    return Path(value) if value else None


def clean_name(value: str) -> str:
    invalid = '<>:"/\\|?*'
    cleaned = "".join(ch for ch in value if ch not in invalid).strip().rstrip(".")
    return " ".join(cleaned.split()) or "Game"


def steam_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def directory_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def first_non_empty(*values: object, default: str = "0") -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def steam_launcher_path() -> str:
    for candidate in [
        Path("C:/Program Files (x86)/Steam/steam.exe"),
        Path("C:/Program Files/Steam/steam.exe"),
    ]:
        if candidate.is_file():
            return str(candidate)
    return "C:/Program Files (x86)/Steam/steam.exe"


def config_candidates() -> List[Path]:
    paths = [
        Path.cwd() / "cmds.json",
        Path.cwd() / "config" / "cmds.json",
    ]
    appdata = appdata_dir()
    if appdata:
        paths.extend(
            [
                appdata / "TheDarkTides" / "config" / "cmds.json",
            ]
        )
    return paths


def manifest_roots() -> List[Path]:
    roots = [Path.cwd() / "Manifests"]
    appdata = appdata_dir()
    if appdata:
        roots.extend(
            [
                appdata / "TheDarkTides" / "Manifests",
            ]
        )
    return roots


def load_cmds() -> Tuple[Dict[str, dict], Optional[Path]]:
    for path in config_candidates():
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data, path
        except Exception:
            continue
    return {}, None


def profile_for(cmds: Dict[str, dict], game: str) -> Optional[dict]:
    return cmds.get(game) or cmds.get(ALIASES.get(game, ""))


def generate_acf(game: str, appid: str, depots: List[dict], install_root: Optional[Path] = None) -> str:
    now = str(int(time.time()))
    install_dir = clean_name(game)
    buildid = first_non_empty(*(dep.get("buildid") for dep in depots))
    target_buildid = first_non_empty(*(dep.get("target_buildid") for dep in depots), default=buildid)
    base_depot = str(int(appid) + 1) if appid.isdigit() else ""
    lines: List[str] = []
    size_total = 0
    valid_depots = [
        dep for dep in depots
        if str(dep.get("depot", "")).strip() and str(dep.get("manifest", "")).strip()
    ]
    install_size = directory_size(install_root / install_dir) if install_root else 0
    for dep in valid_depots:
        depot = str(dep.get("depot", "")).strip()
        manifest = str(dep.get("manifest", "")).strip()
        size = str(dep.get("size") or "0")
        try:
            depot_size = int(size)
        except ValueError:
            depot_size = 0
        if depot_size == 0 and len(valid_depots) == 1:
            depot_size = install_size
            size = str(depot_size)
        size_total += depot_size
        lines.append(f'  "{steam_escape(depot)}"\n')
        lines.append("  {\n")
        lines.append(f'   "manifest"\t\t"{steam_escape(manifest)}"\n')
        lines.append(f'   "size"\t\t"{steam_escape(size)}"\n')
        dlcappid = str(dep.get("dlcappid") or "").strip()
        if dlcappid:
            lines.append(f'   "dlcappid"\t\t"{steam_escape(dlcappid)}"\n')
        elif base_depot and depot != base_depot:
            lines.append(f'   "dlcappid"\t\t"{steam_escape(depot)}"\n')
        lines.append("  }\n")

    if not lines and appid.isdigit():
        depot = str(int(appid) + 1)
        lines = [
            f'  "{depot}"\n',
            "  {\n",
            '   "manifest"\t\t"0"\n',
            '   "size"\t\t"0"\n',
            "  }\n",
        ]

    if size_total == 0:
        size_total = install_size
    first_depot = depots[0].get("depot") if depots else (str(int(appid) + 1) if appid.isdigit() else "")
    return (
        '"AppState"\n'
        "{\n"
        f' "appid"\t\t"{steam_escape(appid)}"\n'
        ' "universe"\t\t"1"\n'
        f' "LauncherPath"\t\t"{steam_escape(steam_launcher_path())}"\n'
        f' "name"\t\t"{steam_escape(game)}"\n'
        ' "StateFlags"\t\t"4"\n'
        f' "installdir"\t\t"{steam_escape(install_dir)}"\n'
        f' "LastUpdated"\t\t"{now}"\n'
        f' "LastPlayed"\t\t"{now}"\n'
        f' "SizeOnDisk"\t\t"{size_total}"\n'
        ' "StagingSize"\t\t"0"\n'
        f' "buildid"\t\t"{steam_escape(buildid)}"\n'
        ' "LastOwner"\t\t"0"\n'
        ' "DownloadType"\t\t"1"\n'
        ' "UpdateResult"\t\t"0"\n'
        ' "BytesToDownload"\t\t"0"\n'
        ' "BytesDownloaded"\t\t"0"\n'
        ' "BytesToStage"\t\t"0"\n'
        ' "BytesStaged"\t\t"0"\n'
        f' "TargetBuildID"\t\t"{steam_escape(target_buildid)}"\n'
        ' "AutoUpdateBehavior"\t\t"0"\n'
        ' "AllowOtherDownloadsWhileRunning"\t\t"0"\n'
        ' "ScheduledAutoUpdate"\t\t"0"\n'
        ' "FullValidateAfterNextUpdate"\t\t"1"\n'
        ' "InstalledDepots"\n'
        " {\n"
        f"{''.join(lines)}"
        " }\n"
        ' "InstallScripts"\n'
        " {\n"
        f'  "{steam_escape(str(first_depot))}"\t\t"InstallerMessage_RunScript.vdf"\n'
        " }\n"
        ' "SharedDepots"\n'
        " {\n"
        '  "228989"\t\t"228980"\n'
        " }\n"
        ' "UserConfig"\n'
        " {\n"
        '  "language"\t\t"arabic"\n'
        " }\n"
        ' "MountedConfig"\n'
        " {\n"
        '  "language"\t\t"arabic"\n'
        " }\n"
        "}\n"
    )


def manifest_folder_files(profile: Optional[dict]) -> List[str]:
    if not profile:
        return []
    folder = str(profile.get("manifest_folder") or "").replace("\\", "/").strip("/")
    folder = folder.removeprefix("Manifests/").strip("/")
    names: List[str] = []
    for root in manifest_roots():
        path = root / folder if folder else root
        if path.is_dir():
            names.extend(sorted(p.name for p in path.iterdir() if p.is_file() and p.suffix.lower() == ".manifest"))
    return sorted(set(names))


def export_metadata(output_root: Path, log) -> Path:
    cmds, cmds_path = load_cmds()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    export_dir = output_root / f"steam_metadata_safe_{stamp}"
    games_dir = export_dir / "games"
    games_dir.mkdir(parents=True, exist_ok=True)

    sanitized: Dict[str, dict] = {}
    log(f"cmds.json: {cmds_path if cmds_path else 'not found, using app list only'}")

    for game, appid in GAME_APP_IDS.items():
        profile = profile_for(cmds, game) or {}
        depots = []
        for dep in profile.get("depots") or []:
            depots.append(
                {
                    "app": str(dep.get("app") or appid),
                    "depot": str(dep.get("depot") or ""),
                    "manifest": str(dep.get("manifest") or ""),
                    "mf": str(dep.get("mf") or ""),
                    "label": str(dep.get("label") or ""),
                    "size": str(dep.get("size") or "0"),
                    "dlcappid": str(dep.get("dlcappid") or ""),
                    "buildid": str(dep.get("buildid") or ""),
                    "target_buildid": str(dep.get("target_buildid") or ""),
                }
            )

        game_dir = games_dir / clean_name(game)
        game_dir.mkdir(parents=True, exist_ok=True)
        manifest_files = manifest_folder_files(profile)
        entry = {
            "game": game,
            "appid": appid,
            "manifest_folder": profile.get("manifest_folder", ""),
            "depots": depots,
            "manifest_files_found": manifest_files,
            "note": "Sanitized export: no Steam credentials, no depot keys, no .key contents.",
        }
        sanitized[game] = entry
        (game_dir / "manifest_index.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
        (game_dir / f"appmanifest_{appid}.acf").write_text(
            generate_acf(game, appid, depots),
            encoding="utf-8",
        )
        (game_dir / "README.txt").write_text(
            "\n".join(
                [
                    "The Dark Tides Safe Metadata",
                    "=============================",
                    "",
                    f"Game: {game}",
                    f"AppID: {appid}",
                    f"Depot entries: {len(depots)}",
                    f"Manifest filenames found locally: {len(manifest_files)}",
                    "",
                    "This export intentionally excludes depot keys and Steam login data.",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        log(f"OK {game}: {len(depots)} depots, {len(manifest_files)} manifest filenames")

    (export_dir / "cmds_sanitized.json").write_text(json.dumps(sanitized, indent=2), encoding="utf-8")
    (export_dir / "README.txt").write_text(
        "Safe Steam metadata export.\n"
        "No .key files, no key contents, no Steam credentials, no .manifest binaries are included.\n",
        encoding="utf-8",
    )
    return export_dir


def iter_uploadable_files(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in NEVER_UPLOAD_SUFFIXES:
            continue
        if suffix in SAFE_UPLOAD_SUFFIXES:
            yield path


def github_request(url: str, token: str, method: str = "GET", payload: Optional[dict] = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if payload is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub HTTP {exc.code}: {detail}") from exc


def upload_to_github(export_dir: Path, repo: str, branch: str, prefix: str, token: str, log) -> None:
    if "/" not in repo:
        raise ValueError("Repo must be owner/name")
    owner_repo = repo.strip().strip("/")
    branch = branch.strip() or "main"
    prefix = prefix.strip().strip("/")
    token = token.strip()
    if not token:
        raise ValueError("GitHub token missing")

    uploaded = 0
    for file_path in iter_uploadable_files(export_dir):
        rel = file_path.relative_to(export_dir).as_posix()
        remote_path = f"{prefix}/{rel}" if prefix else rel
        api = f"https://api.github.com/repos/{owner_repo}/contents/{remote_path}"
        sha = None
        try:
            existing = github_request(f"{api}?ref={branch}", token)
            sha = existing.get("sha")
        except Exception:
            sha = None
        payload = {
            "message": f"Safe metadata export: {rel}",
            "branch": branch,
            "content": base64.b64encode(file_path.read_bytes()).decode("ascii"),
        }
        if sha:
            payload["sha"] = sha
        github_request(api, token, method="PUT", payload=payload)
        uploaded += 1
        log(f"Uploaded {remote_path}")
    log(f"GitHub upload finished: {uploaded} sanitized files")


class SafeMetadataApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Steam Safe Metadata Organizer")
        self.root.geometry("860x620")
        self.output_var = tk.StringVar(value=str(Path.cwd() / "safe_exports"))
        self.upload_var = tk.BooleanVar(value=False)
        self.repo_var = tk.StringVar()
        self.branch_var = tk.StringVar(value="main")
        self.prefix_var = tk.StringVar(value="safe-steam-metadata")
        self.token_var = tk.StringVar()
        self._build_ui()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Steam Safe Metadata Organizer", font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Exports sanitized ACF/README/JSON metadata for the game list. No depot keys are read or uploaded.",
        ).pack(anchor="w", pady=(2, 12))

        path_row = ttk.Frame(outer)
        path_row.pack(fill="x", pady=4)
        ttk.Label(path_row, text="Output").pack(side="left")
        ttk.Entry(path_row, textvariable=self.output_var).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(path_row, text="Browse", command=self._browse).pack(side="left")

        upload_frame = ttk.LabelFrame(outer, text="Optional GitHub upload (sanitized files only)", padding=10)
        upload_frame.pack(fill="x", pady=8)
        ttk.Checkbutton(upload_frame, text="Upload after export", variable=self.upload_var).grid(row=0, column=0, sticky="w")
        ttk.Label(upload_frame, text="Repo owner/name").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(upload_frame, textvariable=self.repo_var, width=32).grid(row=1, column=1, sticky="ew", padx=8)
        ttk.Label(upload_frame, text="Branch").grid(row=1, column=2, sticky="w")
        ttk.Entry(upload_frame, textvariable=self.branch_var, width=10).grid(row=1, column=3, sticky="w", padx=8)
        ttk.Label(upload_frame, text="Path prefix").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(upload_frame, textvariable=self.prefix_var).grid(row=2, column=1, columnspan=3, sticky="ew", padx=8)
        ttk.Label(upload_frame, text="GitHub token").grid(row=3, column=0, sticky="w", pady=3)
        ttk.Entry(upload_frame, textvariable=self.token_var, show="*").grid(row=3, column=1, columnspan=3, sticky="ew", padx=8)
        upload_frame.columnconfigure(1, weight=1)

        ttk.Button(outer, text="Export metadata", command=self._run).pack(anchor="w", pady=8)
        self.log_box = tk.Text(outer, height=20, wrap="word")
        self.log_box.pack(fill="both", expand=True)

    def _browse(self) -> None:
        path = filedialog.askdirectory(title="Choose output folder")
        if path:
            self.output_var.set(path)

    def log(self, message: str) -> None:
        self.log_box.insert("end", message + "\n")
        self.log_box.see("end")
        self.root.update_idletasks()

    def _run(self) -> None:
        try:
            output = Path(self.output_var.get()).expanduser()
            output.mkdir(parents=True, exist_ok=True)
            export_dir = export_metadata(output, self.log)
            self.log(f"Export folder: {export_dir}")
            if self.upload_var.get():
                upload_to_github(
                    export_dir,
                    self.repo_var.get(),
                    self.branch_var.get(),
                    self.prefix_var.get(),
                    self.token_var.get(),
                    self.log,
                )
            messagebox.showinfo("Done", f"Export complete:\n{export_dir}")
        except Exception as exc:
            self.log(f"ERROR: {exc}")
            messagebox.showerror("Error", str(exc))


def main() -> None:
    root = tk.Tk()
    SafeMetadataApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
