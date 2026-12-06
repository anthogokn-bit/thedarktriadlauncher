#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Game ACF Generator UI

Creates Steam appmanifest_*.acf files from the same app/depot/manifest data
the launcher uses. Pick a Steam library folder; output lands in steamapps/.
"""

import json
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional


APP_IDS: Dict[str, str] = {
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

DEPOT_META = {
    "PRAGMATA": {
        "3357651": {"size": "36816287661"},
        "3859920": {"size": "90058268", "dlcappid": "3859920"},
        "3859930": {"size": "298857949", "dlcappid": "3859930"},
    }
}

BUILTIN_PROFILES = {
    "PRAGMATA": {
        "game": "PRAGMATA",
        "depots": [
            {
                "app": "3357650",
                "depot": "3357651",
                "manifest": "2417499809052404547",
                "mf": "3357651_2417499809052404547.manifest",
                "label": "Base Game",
                "size": "36816287661",
                "buildid": "22357085",
            },
            {
                "app": "3357650",
                "depot": "3859920",
                "manifest": "4731286747379700304",
                "mf": "3859920_4731286747379700304.manifest",
                "label": "Pack 1",
                "size": "90058268",
                "dlcappid": "3859920",
                "buildid": "22357085",
            },
            {
                "app": "3357650",
                "depot": "3859930",
                "manifest": "6714427611547107917",
                "mf": "3859930_6714427611547107917.manifest",
                "label": "Pack 2",
                "size": "298857949",
                "dlcappid": "3859930",
                "buildid": "22357085",
            },
        ],
    }
}


def steam_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def safe_install_dir(game_name: str) -> str:
    invalid = '<>:"/\\|?*'
    cleaned = "".join(ch for ch in game_name if ch not in invalid).strip().rstrip(".")
    return " ".join(cleaned.split()) or "Game"


def default_library_dir() -> Path:
    return Path.home() / "Desktop" / "SteamLibrary"


def steamapps_dir_from_selection(path_text: str) -> Path:
    selected = Path(path_text).expanduser()
    name = selected.name.lower()
    if name == "common":
        return selected.parent
    if name == "steamapps":
        return selected
    return selected / "steamapps"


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


def steam_launcher_path(steamapps_dir: Path) -> str:
    candidates = []
    library_root = steamapps_dir.parent
    candidates.append(library_root / "steam.exe")
    candidates.append(Path("C:/Program Files (x86)/Steam/steam.exe"))
    candidates.append(Path("C:/Program Files/Steam/steam.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "C:/Program Files (x86)/Steam/steam.exe"


def config_candidates() -> List[Path]:
    appdata = os.environ.get("APPDATA")
    candidates = [
        Path.cwd() / "cmds.json",
        Path.cwd() / "config" / "cmds.json",
    ]
    if appdata:
        candidates.append(Path(appdata) / "TheDarkTides" / "config" / "cmds.json")
    return candidates


def load_cmd_profiles() -> Dict[str, dict]:
    for path in config_candidates():
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                merged = dict(BUILTIN_PROFILES)
                merged.update(data)
                print(f"Loaded depot profiles from {path}")
                return merged
        except Exception as exc:
            print(f"Could not read {path}: {exc}")
    return dict(BUILTIN_PROFILES)


class GameACFGeneratorUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Game ACF Generator")
        self.root.geometry("820x620")

        self.profiles = load_cmd_profiles()
        self.generated_count = 0
        self.failed_count = 0
        self.is_generating = False

        self.style = ttk.Style()
        self.style.theme_use("clam")
        self.style.configure("Treeview", rowheight=24)

        self.create_ui()

    def create_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill="both", expand=True)

        ttk.Label(outer, text="Game ACF Generator", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text="Erzeugt appmanifest_*.acf in steamapps/ mit AppID, DepotID und ManifestID.",
        ).pack(anchor="w", pady=(2, 12))

        path_frame = ttk.LabelFrame(outer, text="Steam Library Ordner", padding=10)
        path_frame.pack(fill="x")
        self.path_var = tk.StringVar(value=str(default_library_dir()))
        ttk.Entry(path_frame, textvariable=self.path_var).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(path_frame, text="Durchsuchen", command=self.select_output_path).pack(side="left")

        games_frame = ttk.LabelFrame(outer, text="Spiele", padding=10)
        games_frame.pack(fill="both", expand=True, pady=12)

        scrollbar = ttk.Scrollbar(games_frame)
        scrollbar.pack(side="right", fill="y")
        self.games_tree = ttk.Treeview(games_frame, columns=("appid", "depots"), yscrollcommand=scrollbar.set)
        self.games_tree.heading("#0", text="Spiel")
        self.games_tree.heading("appid", text="AppID")
        self.games_tree.heading("depots", text="Depots")
        self.games_tree.column("#0", width=430)
        self.games_tree.column("appid", width=120, anchor="center")
        self.games_tree.column("depots", width=80, anchor="center")
        self.games_tree.pack(fill="both", expand=True)
        scrollbar.config(command=self.games_tree.yview)
        self.games_tree.bind("<Double-1>", lambda _event: self.toggle_selected_rows())

        for game_name, appid in sorted(APP_IDS.items()):
            depots = self.profile_for(game_name).get("depots") or []
            self.games_tree.insert("", "end", text=f"[ ] {game_name}", values=(appid, len(depots)))

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(0, 12))
        ttk.Button(buttons, text="Alle auswaehlen", command=self.select_all_games).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Alle abwaehlen", command=self.deselect_all_games).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="ACF generieren", command=self.start_generation).pack(side="left")

        progress_frame = ttk.LabelFrame(outer, text="Status", padding=10)
        progress_frame.pack(fill="x")
        self.progress_var = tk.DoubleVar(value=0)
        ttk.Progressbar(progress_frame, variable=self.progress_var, maximum=100).pack(fill="x")
        self.status_label = ttk.Label(progress_frame, text="Bereit.")
        self.status_label.pack(anchor="w", pady=(8, 0))

    def profile_for(self, game_name: str) -> dict:
        return self.profiles.get(game_name) or self.profiles.get(ALIASES.get(game_name, "")) or {}

    def select_output_path(self) -> None:
        path = filedialog.askdirectory(title="Steam Library Ordner waehlen")
        if path:
            self.path_var.set(path)

    def set_all_checked(self, checked: bool) -> None:
        marker = "[x]" if checked else "[ ]"
        for item in self.games_tree.get_children():
            name = self.games_tree.item(item, "text")[4:]
            self.games_tree.item(item, text=f"{marker} {name}")

    def select_all_games(self) -> None:
        self.set_all_checked(True)

    def deselect_all_games(self) -> None:
        self.set_all_checked(False)

    def toggle_selected_rows(self) -> None:
        rows = self.games_tree.selection() or self.games_tree.get_children()
        for item in rows:
            text = self.games_tree.item(item, "text")
            checked = text.startswith("[x]")
            self.games_tree.item(item, text=("[ ] " if checked else "[x] ") + text[4:])

    def get_selected_games(self) -> Dict[str, str]:
        selected: Dict[str, str] = {}
        for item in self.games_tree.get_children():
            text = self.games_tree.item(item, "text")
            if text.startswith("[x]"):
                selected[text[4:]] = str(self.games_tree.item(item, "values")[0])
        return selected

    def installed_depots_for(self, game_name: str, appid: str) -> List[dict]:
        profile = self.profile_for(game_name)
        depots = profile.get("depots") or []
        installed = []
        base_depot = str(int(appid) + 1)
        depot_meta = DEPOT_META.get(game_name, {})
        for dep in depots:
            depot_id = str(dep.get("depot", "")).strip()
            manifest_id = str(dep.get("manifest", "")).strip()
            if depot_id and manifest_id:
                meta = dict(depot_meta.get(depot_id, {}))
                entry = {
                    "depot": depot_id,
                    "manifest": manifest_id,
                    "size": str(dep.get("size") or meta.get("size") or "0"),
                }
                buildid = str(dep.get("buildid") or meta.get("buildid") or "").strip()
                if buildid:
                    entry["buildid"] = buildid
                target_buildid = str(dep.get("target_buildid") or meta.get("target_buildid") or "").strip()
                if target_buildid:
                    entry["target_buildid"] = target_buildid
                dlcappid = str(dep.get("dlcappid") or meta.get("dlcappid") or "").strip()
                if dlcappid:
                    entry["dlcappid"] = dlcappid
                elif depot_id != base_depot:
                    entry["dlcappid"] = depot_id
                installed.append(entry)
        if installed:
            return installed
        return [{"depot": base_depot, "manifest": "0", "size": "0"}]

    def generate_acf_content(self, game_name: str, appid: str, steamapps_dir: Path) -> str:
        if not appid.isdigit():
            raise ValueError(f"Invalid AppID for {game_name}: {appid}")
        now = str(int(time.time()))
        install_dir = safe_install_dir(game_name)
        depots = self.installed_depots_for(game_name, appid)
        install_size = directory_size(steamapps_dir / "common" / install_dir)
        valid_depots = [dep for dep in depots if dep.get("depot") and dep.get("manifest")]
        size_total = 0
        for dep in valid_depots:
            raw_size = str(dep.get("size") or "").strip()
            try:
                depot_size = int(raw_size)
            except ValueError:
                depot_size = 0
            if depot_size == 0 and len(valid_depots) == 1:
                depot_size = install_size
                dep["size"] = str(depot_size)
            size_total += depot_size
        if size_total == 0:
            size_total = install_size
        size_on_disk = str(size_total)
        buildid = first_non_empty(*(dep.get("buildid") for dep in depots))
        target_buildid = first_non_empty(*(dep.get("target_buildid") for dep in depots), default=buildid)
        last_owner = "76561198315899824"
        language = "arabic"
        launcher_path = steam_launcher_path(steamapps_dir)
        depot_lines = []
        for dep in depots:
            block = (
                f'  "{steam_escape(dep["depot"])}"\n'
                "  {\n"
                f'   "manifest"\t\t"{steam_escape(dep["manifest"])}"\n'
                f'   "size"\t\t"{steam_escape(str(dep.get("size") or "0"))}"\n'
            )
            if dep.get("dlcappid"):
                block += f'   "dlcappid"\t\t"{steam_escape(str(dep["dlcappid"]))}"\n'
            block += "  }\n"
            depot_lines.append(block)
        depots_block = "".join(depot_lines)

        return (
            '"AppState"\n'
            "{\n"
            f' "appid"\t\t"{steam_escape(appid)}"\n'
            ' "universe"\t\t"1"\n'
            f' "LauncherPath"\t\t"{steam_escape(launcher_path)}"\n'
            f' "name"\t\t"{steam_escape(game_name)}"\n'
            ' "StateFlags"\t\t"4"\n'
            f' "installdir"\t\t"{steam_escape(install_dir)}"\n'
            f' "LastUpdated"\t\t"{now}"\n'
            f' "LastPlayed"\t\t"{now}"\n'
            f' "SizeOnDisk"\t\t"{size_on_disk}"\n'
            ' "StagingSize"\t\t"0"\n'
            f' "buildid"\t\t"{buildid}"\n'
            f' "LastOwner"\t\t"{last_owner}"\n'
            ' "DownloadType"\t\t"1"\n'
            ' "UpdateResult"\t\t"0"\n'
            ' "BytesToDownload"\t\t"0"\n'
            ' "BytesDownloaded"\t\t"0"\n'
            ' "BytesToStage"\t\t"0"\n'
            ' "BytesStaged"\t\t"0"\n'
            f' "TargetBuildID"\t\t"{target_buildid}"\n'
            ' "AutoUpdateBehavior"\t\t"0"\n'
            ' "AllowOtherDownloadsWhileRunning"\t\t"0"\n'
            ' "ScheduledAutoUpdate"\t\t"0"\n'
            ' "FullValidateAfterNextUpdate"\t\t"1"\n'
            ' "InstalledDepots"\n'
            " {\n"
            f"{depots_block}"
            " }\n"
            ' "InstallScripts"\n'
            " {\n"
            f'  "{steam_escape(depots[0]["depot"])}"\t\t"InstallerMessage_RunScript.vdf"\n'
            " }\n"
            ' "SharedDepots"\n'
            " {\n"
            '  "228989"\t\t"228980"\n'
            " }\n"
            ' "UserConfig"\n'
            " {\n"
            f'  "language"\t\t"{language}"\n'
            " }\n"
            ' "MountedConfig"\n'
            " {\n"
            f'  "language"\t\t"{language}"\n'
            " }\n"
            "}\n"
        )

    def generate_files(self) -> None:
        selected_games = self.get_selected_games()
        if not selected_games:
            messagebox.showwarning("Warnung", "Bitte mindestens ein Spiel auswaehlen.")
            self.is_generating = False
            return

        steamapps_dir = steamapps_dir_from_selection(self.path_var.get())
        try:
            steamapps_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Fehler", f"Kann Zielordner nicht erstellen:\n{exc}")
            self.is_generating = False
            return

        self.generated_count = 0
        self.failed_count = 0
        total = len(selected_games)

        for idx, (game_name, appid) in enumerate(selected_games.items(), 1):
            try:
                self.status_label.config(text=f"Generiere {game_name}...")
                content = self.generate_acf_content(game_name, appid, steamapps_dir)
                target = steamapps_dir / f"appmanifest_{appid}.acf"
                target.write_text(content, encoding="utf-8", newline="\n")
                self.generated_count += 1
            except Exception as exc:
                print(f"ACF failed for {game_name}: {exc}")
                self.failed_count += 1
            self.progress_var.set((idx / total) * 100)
            self.root.update_idletasks()

        self.status_label.config(
            text=f"Fertig: {self.generated_count} generiert, {self.failed_count} Fehler. Ziel: {steamapps_dir}"
        )
        messagebox.showinfo(
            "Fertig",
            f"{self.generated_count} ACF-Dateien generiert.\n"
            f"{self.failed_count} Fehler.\n\n"
            f"Gespeichert in:\n{steamapps_dir}",
        )
        self.is_generating = False

    def start_generation(self) -> None:
        if self.is_generating:
            return
        self.is_generating = True
        threading.Thread(target=self.generate_files, daemon=True).start()


def main() -> None:
    root = tk.Tk()
    GameACFGeneratorUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
