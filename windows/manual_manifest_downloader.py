#!/usr/bin/env python3
"""Simple public-build downloader for manually supplied Steam manifest IDs.

No third-party Python packages are required. The program creates a small build
definition and delegates manifest parsing, downloading, resume and verify to
the native ``steam_dl.exe`` shipped with The Dark Tides.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


ROOT = Path(__file__).resolve().parent
APPDATA = Path(os.environ.get("APPDATA", Path.home())) / "TheDarkTides"
MANUAL_ROOT = APPDATA / "BuildArchive" / "manual"
CONFIG_ROOT = APPDATA / "config"
LOCAL_ARCHIVE = APPDATA / "BuildArchive" / "local-build-catalog.json"
PUBLIC_CATALOGS = [
    CONFIG_ROOT / "public-build-catalog.json",
    ROOT / "ui" / "public-build-catalog.json",
]
CMDS_FILES = [
    CONFIG_ROOT / "cmds.json",
    ROOT / "cmds.json",
]
LONG_ID = re.compile(r"\d{11,20}")
DEPOT_LINK = re.compile(r"steamdb\.info/depot/(\d+)", re.I)


def find_program(*names: str) -> Path | None:
    candidates: list[Path] = []
    for name in names:
        candidates.extend(
            [
                ROOT / name,
                ROOT / "tools" / "steam_dl" / "build" / name,
                ROOT / "target" / "release" / name,
                ROOT / "target" / "debug" / name,
            ]
        )
    return next((path for path in candidates if path.is_file()), None)


def parse_manifest_lines(text: str) -> list[dict]:
    """Accept direct rows and copied SteamDB manifest-change links.

    Supported examples:
      1971874 4538940269685036647 Base game
      1971874=4538940269685036647
      https://steamdb.info/depot/1971874/...  old → new
    """
    depots: dict[str, dict] = {}
    errors: list[str] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        link = DEPOT_LINK.search(line)
        all_numbers = re.findall(r"\d+", line)
        manifest_ids: list[str] = []
        for value in LONG_ID.findall(line):
            if value not in manifest_ids:
                manifest_ids.append(value)
        depot_id = link.group(1) if link else ""
        if not depot_id:
            short = [value for value in all_numbers if 1 <= len(value) <= 10]
            depot_id = short[0] if short else ""
        if not depot_id or not manifest_ids:
            errors.append(f"Line {number}: expected Depot ID and Manifest ID")
            continue
        manifest_id = manifest_ids[-1]  # SteamDB “old → new”: use the new ID.
        cleaned = line
        for value in [depot_id, *manifest_ids]:
            cleaned = cleaned.replace(value, " ")
        cleaned = re.sub(r"https?://\S+", " ", cleaned)
        cleaned = re.sub(r"[\[\]()=|:;,\-–—›→]+", " ", cleaned)
        name = " ".join(cleaned.split()).strip() or f"Depot {depot_id}"
        if "manifest id changed" in name.lower() or "changeid" in name.lower():
            name = f"Depot {depot_id}"
        depots[depot_id] = {
            "depot_id": depot_id,
            "manifest_id": manifest_id,
            "name": name,
            "required": True,
        }
    if errors:
        raise ValueError("\n".join(errors))
    if not depots:
        raise ValueError("No valid Depot/Manifest rows were found.")
    return list(depots.values())


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def numeric(value: object) -> str:
    text = str(value or "").strip()
    return text if text.isdigit() else ""


def clean_game_name(value: object, fallback: str) -> str:
    name = str(value or fallback).replace("\ufffd", "").strip()
    return re.sub(r"\s{2,}", " ", name) or fallback


def prefer_game_name(current: str, candidate: object, app_id: str) -> str:
    incoming = clean_game_name(candidate, f"Steam App {app_id}")
    current = clean_game_name(current, f"Steam App {app_id}")
    if incoming.startswith("Steam App ") and not current.startswith("Steam App "):
        return current
    return incoming


def app_id_from_cmd(row: dict) -> str:
    app_id = numeric(row.get("appid") or row.get("app_id"))
    if app_id:
        return app_id
    key_stem = Path(str(row.get("key_file") or "")).stem
    if key_stem.isdigit():
        return key_stem
    for depot in row.get("depots", []):
        if isinstance(depot, dict):
            app_id = numeric(depot.get("app") or depot.get("appid"))
            if app_id:
                return app_id
    return ""


def merge_depot(target: dict[str, dict], depot: dict, *, exact: bool) -> None:
    depot_id = numeric(depot.get("depot_id") or depot.get("depot"))
    if not depot_id:
        return
    manifest_id = numeric(depot.get("manifest_id") or depot.get("manifest"))
    old = target.get(depot_id, {})
    target[depot_id] = {
        **old,
        "depot_id": depot_id,
        "manifest_id": manifest_id if exact and manifest_id else old.get("manifest_id", ""),
        "name": str(
            depot.get("name")
            or depot.get("label")
            or old.get("name")
            or f"Depot {depot_id}"
        ),
        "required": bool(depot.get("required", old.get("required", True))),
        "size_bytes": int(
            depot.get("size_bytes")
            or depot.get("size")
            or old.get("size_bytes")
            or 0
        ),
        "available": bool(depot.get("available", old.get("available", False))),
        "raw_path": str(depot.get("raw_path") or old.get("raw_path") or ""),
        "archive_path": str(depot.get("archive_path") or old.get("archive_path") or ""),
        "manifest_sha256": str(
            depot.get("manifest_sha256") or old.get("manifest_sha256") or ""
        ),
        "archive_sha256": str(
            depot.get("archive_sha256") or old.get("archive_sha256") or ""
        ),
        "archive_size_bytes": int(
            depot.get("archive_size_bytes")
            or old.get("archive_size_bytes")
            or 0
        ),
    }


def find_key_file(app_id: str, game: dict | None = None) -> str:
    filename = f"{app_id}.key"
    candidates: list[Path] = []
    if game:
        key_file = str(game.get("key_file") or filename)
        manifest_folder = str(game.get("manifest_folder") or "").replace("/", os.sep)
        if manifest_folder:
            candidates.extend(
                [
                    ROOT / manifest_folder / key_file,
                    ROOT / "HubcapManifests" / Path(manifest_folder).name / key_file,
                ]
            )
    candidates.extend(
        [
            APPDATA / "Manifests" / filename,
            CONFIG_ROOT / filename,
        ]
    )
    hubcap = ROOT / "HubcapManifests"
    if hubcap.is_dir():
        candidates.extend(hubcap.glob(f"*/{filename}"))
    return str(next((path for path in candidates if path.is_file()), ""))


def build_sort_key(build: dict) -> int:
    return int(numeric(build.get("build_id")) or 0)


def load_game_catalog() -> dict[str, dict]:
    """Merge launcher games, signed public metadata and the private archive."""
    games: dict[str, dict] = {}

    cmds: dict = {}
    for path in CMDS_FILES:
        value = read_json(path)
        if value:
            cmds = value
            break
    for fallback_name, row in cmds.items():
        if not isinstance(row, dict):
            continue
        app_id = app_id_from_cmd(row)
        if not app_id:
            continue
        name = clean_game_name(
            row.get("game") or fallback_name,
            f"Steam App {app_id}",
        )
        game = games.setdefault(
            app_id,
            {
                "app_id": app_id,
                "name": name,
                "builds": {},
                "base_depots": {},
                "required_depots": set(),
                "cmd": row,
            },
        )
        if game["name"].startswith("Steam App ") or "\ufffd" in game["name"]:
            game["name"] = name
        game["cmd"] = row
        for depot in row.get("depots", []):
            if not isinstance(depot, dict):
                continue
            merge_depot(game["base_depots"], depot, exact=False)
            depot_id = numeric(depot.get("depot"))
            if depot_id:
                game["required_depots"].add(depot_id)
            build_id = numeric(
                depot.get("buildid")
                or depot.get("target_buildid")
                or row.get("build_id")
                or row.get("buildid")
            )
            if build_id:
                build = game["builds"].setdefault(
                    build_id,
                    {
                        "build_id": build_id,
                        "title": "Current Public Build",
                        "date": "",
                        "status": "unchecked",
                        "source": "cmds",
                        "depots": {},
                    },
                )
                merge_depot(build["depots"], depot, exact=True)

    public_catalog = {}
    for path in PUBLIC_CATALOGS:
        value = read_json(path)
        if value.get("apps"):
            public_catalog = value
            break
    for app_id, app in public_catalog.get("apps", {}).items():
        if not isinstance(app, dict) or not app_id.isdigit():
            continue
        game = games.setdefault(
            app_id,
            {
                "app_id": app_id,
                "name": clean_game_name(app.get("name"), f"Steam App {app_id}"),
                "builds": {},
                "base_depots": {},
                "required_depots": set(),
                "cmd": {},
            },
        )
        if app.get("name"):
            game["name"] = prefer_game_name(game["name"], app["name"], app_id)
        game["required_depots"].update(map(str, app.get("required_depots", [])))
        for row in app.get("builds", []):
            if not isinstance(row, dict) or row.get("source") == "history-miner":
                continue
            build_id = numeric(row.get("build_id"))
            if not build_id:
                continue
            build = game["builds"].setdefault(
                build_id,
                {
                    "build_id": build_id,
                    "title": "Public Build",
                    "date": "",
                    "status": "unchecked",
                    "source": "public-catalog",
                    "depots": {},
                },
            )
            for field in ("title", "date", "status", "reason", "source", "time_utc"):
                if row.get(field):
                    build[field] = row[field]
            for depot in row.get("depots", []):
                if isinstance(depot, dict):
                    merge_depot(build["depots"], depot, exact=True)
                    merge_depot(game["base_depots"], depot, exact=False)

    local = read_json(LOCAL_ARCHIVE)
    for app_id, app in local.get("games", {}).items():
        if not isinstance(app, dict) or not app_id.isdigit():
            continue
        game = games.setdefault(
            app_id,
            {
                "app_id": app_id,
                "name": clean_game_name(app.get("name"), f"Steam App {app_id}"),
                "builds": {},
                "base_depots": {},
                "required_depots": set(),
                "cmd": {},
            },
        )
        if app.get("name"):
            game["name"] = prefer_game_name(game["name"], app["name"], app_id)
        game["required_depots"].update(map(str, app.get("required_depots", [])))
        for row in app.get("builds", []):
            if not isinstance(row, dict):
                continue
            build_id = numeric(row.get("build_id"))
            if not build_id:
                continue
            build = game["builds"].setdefault(
                build_id,
                {
                    "build_id": build_id,
                    "title": "Public Build",
                    "date": "",
                    "status": "unchecked",
                    "source": "local-archive",
                    "depots": {},
                },
            )
            # Local verified metadata wins over remote/unchecked metadata.
            for field in (
                "title",
                "date",
                "status",
                "reason",
                "source",
                "time_utc",
                "notes",
            ):
                if row.get(field):
                    build[field] = row[field]
            for depot in row.get("depots", []):
                if isinstance(depot, dict):
                    merge_depot(build["depots"], depot, exact=True)
                    merge_depot(game["base_depots"], depot, exact=False)

    for app_id, game in games.items():
        for depot_id in game["required_depots"]:
            game["base_depots"].setdefault(
                depot_id,
                {
                    "depot_id": depot_id,
                    "manifest_id": "",
                    "name": f"Depot {depot_id}",
                    "required": True,
                    "size_bytes": 0,
                },
            )
        game["key_path"] = find_key_file(app_id, game.get("cmd"))
        game["build_list"] = sorted(
            game["builds"].values(), key=build_sort_key, reverse=True
        )
    return games


class ManualManifestDownloader(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Tides Manual Manifest Downloader")
        self.geometry("920x720")
        self.minsize(780, 620)
        self.configure(bg="#050b15")
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.running: subprocess.Popen[str] | None = None
        self.catalog: dict[str, dict] = {}
        self.game_labels: dict[str, str] = {}
        self.build_labels: dict[str, str] = {}
        self.catalog_stamp: tuple[float, float, float] = (0.0, 0.0, 0.0)

        self.game_choice = tk.StringVar()
        self.build_choice = tk.StringVar()
        self.app_id = tk.StringVar()
        self.build_id = tk.StringVar()
        self.game_name = tk.StringVar()
        self.key_path = tk.StringVar()
        self.output_path = tk.StringVar()
        self.definition_path = tk.StringVar()
        self.catalog_summary = tk.StringVar(value="Loading games and Build IDs…")
        self.status = tk.StringVar(value="Ready")

        self._style()
        self._build_ui()
        self.reload_catalog(preserve=False)
        self.after(100, self._drain_events)
        self.after(2000, self._watch_catalog)

    def _style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background="#081426", foreground="#eaf3ff")
        style.configure("TFrame", background="#081426")
        style.configure("Card.TFrame", background="#0b192d")
        style.configure("TLabel", background="#081426", foreground="#aabbd2")
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 18), foreground="#f2f7ff")
        style.configure("TEntry", fieldbackground="#06101f", foreground="#eef6ff", bordercolor="#244b7d")
        style.configure(
            "TCombobox",
            fieldbackground="#06101f",
            background="#12345e",
            foreground="#eef6ff",
            arrowcolor="#8dbdff",
            bordercolor="#244b7d",
        )
        style.configure("TButton", background="#12345e", foreground="#eef6ff", padding=(12, 8))
        style.map("TButton", background=[("active", "#1d5595")])
        style.configure("Accent.TButton", background="#2464aa", font=("Segoe UI Semibold", 9))

    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=18)
        outer.pack(fill="both", expand=True)
        heading = ttk.Frame(outer)
        heading.pack(fill="x")
        ttk.Label(heading, text="Manual Manifest Downloader", style="Title.TLabel").pack(
            side="left"
        )
        ttk.Label(heading, textvariable=self.catalog_summary).pack(
            side="right", padx=(12, 0)
        )
        ttk.Label(
            outer,
            text="Enter a real public Build ID and all Depot → Manifest mappings. "
            "The .key decrypts data; it does not contain historical IDs.",
        ).pack(anchor="w", pady=(3, 15))

        form = ttk.Frame(outer, style="Card.TFrame", padding=14)
        form.pack(fill="x")
        for column in range(4):
            form.columnconfigure(column, weight=1 if column in (1, 3) else 0)

        ttk.Label(form, text="Game").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        self.game_combo = ttk.Combobox(
            form,
            textvariable=self.game_choice,
            state="readonly",
            height=24,
        )
        self.game_combo.grid(row=0, column=1, columnspan=3, sticky="ew", pady=5)
        self.game_combo.bind("<<ComboboxSelected>>", self.on_game_selected)

        ttk.Label(form, text="Known public build").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=5
        )
        self.build_combo = ttk.Combobox(
            form,
            textvariable=self.build_choice,
            state="normal",
            height=25,
        )
        self.build_combo.grid(row=1, column=1, columnspan=3, sticky="ew", pady=5)
        self.build_combo.bind("<<ComboboxSelected>>", self.on_build_selected)
        self.build_combo.bind("<Return>", self.on_build_selected)
        self.build_combo.bind("<FocusOut>", self.on_build_selected)

        ttk.Label(form, text="App ID").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(form, textvariable=self.app_id, state="readonly").grid(
            row=2, column=1, sticky="ew", pady=5
        )
        ttk.Label(form, text="Game name").grid(
            row=2, column=2, sticky="w", padx=(12, 8), pady=5
        )
        ttk.Entry(form, textvariable=self.game_name).grid(
            row=2, column=3, sticky="ew", pady=5
        )

        ttk.Label(form, text=".key file").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(form, textvariable=self.key_path).grid(row=3, column=1, columnspan=2, sticky="ew", pady=5)
        ttk.Button(form, text="Browse", command=self.pick_key).grid(row=3, column=3, sticky="ew", padx=(8, 0), pady=5)

        ttk.Label(form, text="Install folder").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(form, textvariable=self.output_path).grid(row=4, column=1, columnspan=2, sticky="ew", pady=5)
        ttk.Button(form, text="Browse", command=self.pick_output).grid(row=4, column=3, sticky="ew", padx=(8, 0), pady=5)

        editor_card = ttk.Frame(outer, style="Card.TFrame", padding=14)
        editor_card.pack(fill="both", expand=True, pady=12)
        ttk.Label(
            editor_card,
            text="Manifest IDs for the selected build — fill every required empty field",
        ).pack(anchor="w")
        self.build_info = ttk.Label(
            editor_card,
            text="Choose a game and build above.",
        )
        self.build_info.pack(anchor="w", pady=(3, 0))
        self.rows = tk.Text(
            editor_card,
            height=13,
            bg="#040c18",
            fg="#dfeeff",
            insertbackground="#77adf2",
            selectbackground="#174d87",
            relief="flat",
            font=("Cascadia Mono", 10),
            padx=11,
            pady=9,
            undo=True,
        )
        self.rows.pack(fill="both", expand=True, pady=(7, 8))
        self.rows.insert(
            "1.0",
            "# Examples:\n"
            "# 1971872 8552604172369068290 Base bootstrap\n"
            "# 1971874=4538940269685036647 Base game data\n"
            "# Or paste a SteamDB line containing /depot/1971874/ and old → new IDs\n",
        )

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x")
        actions = [
            ("Refresh Build IDs", self.refresh_build_ids, "TButton"),
            ("Resolve Latest", self.resolve_latest, "TButton"),
            ("Load JSON", self.load_json, "TButton"),
            ("Save JSON", self.save_json, "TButton"),
            ("Probe + Archive", self.probe, "Accent.TButton"),
            ("Download Old Build", self.download, "Accent.TButton"),
            ("Verify / Repair", self.verify, "TButton"),
            ("Save in Launcher Archive", self.import_to_archive, "TButton"),
            ("Stop", self.stop, "TButton"),
        ]
        for column in range(5):
            buttons.columnconfigure(column, weight=1)
        for index, (text, command, style) in enumerate(actions):
            ttk.Button(buttons, text=text, command=command, style=style).grid(
                row=index // 5,
                column=index % 5,
                sticky="ew",
                padx=(0 if index % 5 == 0 else 5, 0),
                pady=(0, 5),
            )

        ttk.Label(outer, textvariable=self.status).pack(anchor="w", pady=(11, 4))
        self.log = tk.Text(
            outer,
            height=8,
            bg="#020711",
            fg="#91aed0",
            insertbackground="#fff",
            relief="flat",
            font=("Cascadia Mono", 9),
            state="disabled",
            padx=9,
            pady=7,
        )
        self.log.pack(fill="x")

    @staticmethod
    def _field(parent: ttk.Frame, row: int, title: str, variable: tk.StringVar) -> None:
        ttk.Label(parent, text=title).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(parent, textvariable=variable).grid(row=row, column=1, columnspan=3, sticky="ew", pady=5)

    def reload_catalog(self, preserve: bool = True) -> None:
        previous_app = self.app_id.get().strip() if preserve else ""
        previous_build = self.build_id.get().strip() if preserve else ""
        self.catalog = load_game_catalog()
        self.game_labels = {
            f"{game['name']}  ·  App {app_id}": app_id
            for app_id, game in sorted(
                self.catalog.items(), key=lambda item: item[1]["name"].casefold()
            )
        }
        labels = list(self.game_labels)
        self.game_combo["values"] = labels
        selected_label = next(
            (label for label, app_id in self.game_labels.items() if app_id == previous_app),
            labels[0] if labels else "",
        )
        self.game_choice.set(selected_label)
        if selected_label:
            self.on_game_selected(preferred_build=previous_build)
        self.catalog_stamp = self._catalog_mtimes()
        build_count = sum(len(game["build_list"]) for game in self.catalog.values())
        self.catalog_summary.set(
            f"{len(self.catalog)} games  ·  {build_count} known Build IDs"
        )
        self._append(
            f"Loaded {len(self.catalog)} games and "
            f"{build_count} known Build IDs."
        )

    @staticmethod
    def _catalog_mtimes() -> tuple[float, float, float]:
        return (
            LOCAL_ARCHIVE.stat().st_mtime if LOCAL_ARCHIVE.exists() else 0.0,
            max(
                (path.stat().st_mtime for path in PUBLIC_CATALOGS if path.exists()),
                default=0.0,
            ),
            max(
                (path.stat().st_mtime for path in CMDS_FILES if path.exists()),
                default=0.0,
            ),
        )

    def _watch_catalog(self) -> None:
        if self._catalog_mtimes() != self.catalog_stamp:
            self.reload_catalog(preserve=True)
            self.status.set("Build catalog updated automatically")
        self.after(2000, self._watch_catalog)

    def current_game(self) -> dict | None:
        return self.catalog.get(self.app_id.get().strip())

    def current_build(self) -> dict | None:
        game = self.current_game()
        if not game:
            return None
        return game["builds"].get(self.build_id.get().strip())

    @staticmethod
    def build_label(build: dict) -> str:
        pieces = [f"B{build['build_id']}"]
        if build.get("date"):
            pieces.append(str(build["date"]))
        if build.get("title"):
            pieces.append(str(build["title"]))
        pieces.append(str(build.get("status") or "unchecked").replace("_", " "))
        return "  ·  ".join(pieces)

    def on_game_selected(self, _event=None, preferred_build: str = "") -> None:
        app_id = self.game_labels.get(self.game_choice.get(), "")
        game = self.catalog.get(app_id)
        if not game:
            return
        self.app_id.set(app_id)
        self.game_name.set(game["name"])
        self.key_path.set(game.get("key_path", ""))
        self.build_labels = {
            self.build_label(build): build["build_id"] for build in game["build_list"]
        }
        labels = list(self.build_labels)
        self.build_combo["values"] = labels
        if not labels:
            self.build_choice.set("")
            self.build_id.set("")
            self.populate_manifest_rows(game, None)
            self.build_info.configure(
                text=(
                    "No captured Build ID yet · click Refresh Build IDs, "
                    "or type a real Build ID into the field above"
                )
            )
            return
        selected = next(
            (
                label
                for label, build_id in self.build_labels.items()
                if build_id == preferred_build
            ),
            labels[0] if labels else "",
        )
        self.build_choice.set(selected)
        self.on_build_selected()

    def on_build_selected(self, _event=None) -> None:
        raw = self.build_choice.get().strip()
        build_id = self.build_labels.get(raw, "")
        if not build_id:
            match = re.search(r"\bB?(\d{6,10})\b", raw)
            build_id = match.group(1) if match else ""
        if not build_id:
            self.build_id.set("")
            return
        self.build_id.set(build_id)
        game = self.current_game()
        build = game["builds"].get(build_id) if game else None
        if build:
            self.build_choice.set(self.build_label(build))
        self.populate_manifest_rows(game, build)

    def populate_manifest_rows(self, game: dict | None, build: dict | None) -> None:
        if not game:
            return
        exact_depots = dict(build.get("depots", {})) if build else {}
        if exact_depots:
            depots = exact_depots
            exact = True
        else:
            required = set(game.get("required_depots", set()))
            base = game.get("base_depots", {})
            selected_ids = required or set(base)
            depots = {
                depot_id: {**base.get(depot_id, {}), "manifest_id": ""}
                for depot_id in sorted(selected_ids, key=lambda value: int(value))
            }
            exact = False
        lines = []
        for depot_id in sorted(depots, key=lambda value: int(value)):
            depot = depots[depot_id]
            manifest_id = numeric(depot.get("manifest_id"))
            name = str(depot.get("name") or f"Depot {depot_id}")
            lines.append(f"{depot_id} {manifest_id} {name}".rstrip())
        self.rows.delete("1.0", "end")
        self.rows.insert("1.0", "\n".join(lines))
        known = sum(1 for depot in depots.values() if numeric(depot.get("manifest_id")))
        status = str(build.get("status") or "unchecked") if build else "new/manual"
        title = str(build.get("title") or "Public Build") if build else "Custom Build ID"
        build_text = (
            f"B{self.build_id.get()}"
            if self.build_id.get()
            else "Build ID not captured"
        )
        self.build_info.configure(
            text=(
                f"{title} · {build_text} · {status.replace('_', ' ')} · "
                f"{known}/{len(depots)} Manifest IDs known"
                + ("" if exact else " · fill the empty IDs from SteamDB")
            )
        )

    def pick_key(self) -> None:
        value = filedialog.askopenfilename(filetypes=[("Depot key", "*.key"), ("All files", "*.*")])
        if value:
            self.key_path.set(value)
            if not self.app_id.get():
                stem = Path(value).stem
                if stem.isdigit():
                    self.app_id.set(stem)

    def pick_output(self) -> None:
        value = filedialog.askdirectory()
        if value:
            self.output_path.set(value)

    def definition(self) -> dict:
        app_id, build_id = self.app_id.get().strip(), self.build_id.get().strip()
        if not app_id.isdigit() or not build_id.isdigit():
            raise ValueError("App ID and Build ID must contain digits only.")
        depots = parse_manifest_lines(self.rows.get("1.0", "end"))
        selected = self.current_build()
        known_depots = selected.get("depots", {}) if selected else {}
        key_folder = Path(self.key_path.get()).parent if self.key_path.get() else None
        for depot in depots:
            known = known_depots.get(depot["depot_id"], {})
            if numeric(known.get("manifest_id")) == depot["manifest_id"]:
                for field in (
                    "size_bytes",
                    "required",
                    "raw_path",
                    "archive_path",
                    "manifest_sha256",
                    "archive_sha256",
                    "archive_size_bytes",
                ):
                    if known.get(field) not in (None, ""):
                        depot[field] = known[field]
            if key_folder:
                local = key_folder / f"{depot['depot_id']}_{depot['manifest_id']}.manifest"
                if local.is_file():
                    depot["raw_path"] = str(local)
        return {
            "schema_version": 1,
            "app_id": app_id,
            "game_name": self.game_name.get().strip() or f"Steam App {app_id}",
            "build_id": build_id,
            "branch": "public",
            "date": str(selected.get("date") or "") if selected else "",
            "time_utc": str(selected.get("time_utc") or "") if selected else "",
            "title": str(selected.get("title") or f"Public Build B{build_id}")
            if selected
            else f"Public Build B{build_id}",
            "source": str(selected.get("source") or "manual-python-tool")
            if selected
            else "manual-python-tool",
            "depots": depots,
        }

    def write_definition(self) -> Path:
        value = self.definition()
        folder = MANUAL_ROOT / value["app_id"] / value["build_id"]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "build-definition.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
        temporary.replace(path)
        self.definition_path.set(str(path))
        return path

    def save_json(self) -> None:
        try:
            source = self.write_definition()
            target = filedialog.asksaveasfilename(
                defaultextension=".json",
                initialfile=f"{self.app_id.get()}_{self.build_id.get()}.json",
                filetypes=[("Build definition", "*.json")],
            )
            if target:
                Path(target).write_bytes(source.read_bytes())
                self._append(f"Saved: {target}")
        except Exception as error:
            messagebox.showerror("Cannot save", str(error))

    def load_json(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("Build definition", "*.json")])
        if not path:
            return
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8"))
            app_id = str(value.get("app_id", ""))
            build_id = str(value.get("build_id", ""))
            game_label = next(
                (label for label, aid in self.game_labels.items() if aid == app_id),
                "",
            )
            if game_label:
                self.game_choice.set(game_label)
                self.on_game_selected(preferred_build=build_id)
            else:
                self.app_id.set(app_id)
                self.build_id.set(build_id)
                self.game_name.set(str(value.get("game_name", "")))
            if build_id and not self.build_id.get():
                self.build_id.set(build_id)
                self.build_choice.set(f"B{build_id}")
            lines = [
                f"{depot['depot_id']} {depot['manifest_id']} {depot.get('name', '')}".strip()
                for depot in value.get("depots", [])
            ]
            self.rows.delete("1.0", "end")
            self.rows.insert("1.0", "\n".join(lines))
            self.definition_path.set(path)
            self._append(f"Loaded: {path}")
        except Exception as error:
            messagebox.showerror("Cannot load", str(error))

    def command_base(self) -> tuple[Path, Path]:
        steam_dl = find_program("steam_dl.exe")
        if not steam_dl:
            raise FileNotFoundError("steam_dl.exe was not found next to this tool.")
        key = Path(self.key_path.get().strip())
        if not key.is_file():
            raise FileNotFoundError("Select the matching .key file.")
        return steam_dl, key

    def run(
        self,
        command: list[str],
        label: str,
        *,
        reload_catalog: bool = False,
    ) -> None:
        if self.running and self.running.poll() is None:
            messagebox.showwarning("Busy", "Another operation is still running.")
            return
        self.status.set(label)
        self._append("$ " + subprocess.list2cmdline(command))

        def worker() -> None:
            startup = None
            if os.name == "nt":
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            try:
                self.running = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    startupinfo=startup,
                )
                assert self.running.stdout
                for line in self.running.stdout:
                    self.events.put(("log", line.rstrip()))
                code = self.running.wait()
                kind = "catalog" if code == 0 and reload_catalog else "done"
                self.events.put(
                    (kind, f"{label}: {'finished' if code == 0 else f'failed ({code})'}")
                )
            except Exception as error:
                self.events.put(("error", str(error)))
            finally:
                self.running = None

        threading.Thread(target=worker, daemon=True).start()

    def probe(self) -> None:
        try:
            steam_dl, key = self.command_base()
            definition = self.write_definition()
            manager = find_program("Tides Build Archive Manager.exe", "tides-build-archive-manager.exe")
            if manager:
                self._run_quiet([str(manager), "--import-definition", str(definition)], timeout=30)
                self.run(
                    [
                        str(manager), "--probe-app", self.app_id.get().strip(),
                        "--probe-build", self.build_id.get().strip(),
                    ],
                    "Probe + archive",
                )
            else:
                capture = definition.parent / "manifests"
                self.run(
                    [
                        str(steam_dl), "--build-definition", str(definition),
                        "--keys", str(key), "--probe-build", self.build_id.get().strip(),
                        "--capture-manifests", str(capture), "--json",
                    ],
                    "Probe + archive",
                )
        except Exception as error:
            messagebox.showerror("Cannot probe", str(error))

    def download(self, verify: bool = False) -> None:
        try:
            steam_dl, key = self.command_base()
            definition = self.write_definition()
            output = Path(self.output_path.get().strip())
            if not str(output):
                raise ValueError("Choose an install folder.")
            output.mkdir(parents=True, exist_ok=True)
            command = [
                str(steam_dl), "--build-definition", str(definition),
                "--keys", str(key), "--output", str(output), "--resume",
            ]
            if verify:
                command.append("--verify")
            self.run(command, "Verify / repair" if verify else "Download old build")
        except Exception as error:
            messagebox.showerror("Cannot start", str(error))

    def verify(self) -> None:
        self.download(True)

    def resolve_latest(self) -> None:
        try:
            steam_dl, key = self.command_base()
            app_id = self.app_id.get().strip()
            if not app_id.isdigit():
                raise ValueError("Enter the App ID first.")
            startup = None
            if os.name == "nt":
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            history = subprocess.run(
                [str(steam_dl), "--app", app_id, "--list-builds", "--json"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                startupinfo=startup,
                timeout=90,
            )
            build_ids = []
            for line in history.stdout.splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if item.get("event") == "build" and str(item.get("build_id", "")).isdigit():
                    build_ids.append(str(item["build_id"]))
            if build_ids:
                latest_build = max(build_ids, key=int)
                self.build_id.set(latest_build)
                self.build_choice.set(f"B{latest_build}  ·  Latest Public")

            result = subprocess.run(
                [str(steam_dl), "--app", app_id, "--list-depots", "--keys", str(key), "--json"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                startupinfo=startup,
                timeout=90,
            )
            rows = []
            for line in result.stdout.splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if item.get("event") == "depot":
                    rows.append(f"{item['depot_id']} {item['manifest_id']} Depot {item['depot_id']}")
            if not rows:
                raise RuntimeError(result.stderr.strip() or "Steam returned no depot manifests.")
            self.rows.delete("1.0", "end")
            self.rows.insert("1.0", "\n".join(rows))
            self.build_info.configure(
                text=f"Latest Public · B{self.build_id.get()} · {len(rows)}/{len(rows)} Manifest IDs known"
            )
            self._append(f"Resolved {len(rows)} latest public depots.")
        except Exception as error:
            messagebox.showerror("Latest lookup failed", str(error))

    def import_to_archive(self) -> None:
        try:
            definition = self.write_definition()
            manager = find_program("Tides Build Archive Manager.exe", "tides-build-archive-manager.exe")
            if not manager:
                raise FileNotFoundError("Tides Build Archive Manager.exe was not found.")
            self.run(
                [str(manager), "--import-definition", str(definition)],
                "Save in Launcher Archive",
                reload_catalog=True,
            )
        except Exception as error:
            messagebox.showerror("Cannot import", str(error))

    def refresh_build_ids(self) -> None:
        game = self.current_game()
        if not game:
            return messagebox.showerror("No game", "Choose a game first.")
        manager = find_program(
            "Tides Build Archive Manager.exe", "tides-build-archive-manager.exe"
        )
        if not manager:
            return messagebox.showerror(
                "Manager missing", "Tides Build Archive Manager.exe was not found."
            )
        if not self.key_path.get().strip():
            return messagebox.showerror(
                "Key missing",
                "No local .key file is available for this game, so Steam cannot resolve its depots.",
            )
        self.run(
            [
                str(manager),
                "--capture-app",
                game["app_id"],
                "--game-name",
                game["name"],
            ],
            "Refresh known Build IDs",
            reload_catalog=True,
        )

    def stop(self) -> None:
        if self.running and self.running.poll() is None:
            self.running.terminate()
            self.status.set("Stopping…")

    @staticmethod
    def _run_quiet(command: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        startup = None
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            startupinfo=startup,
            timeout=timeout,
        )
        if result.returncode:
            raise RuntimeError(result.stdout.strip() or result.stderr.strip() or "Command failed.")
        return result

    def _append(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_events(self) -> None:
        try:
            while True:
                kind, text = self.events.get_nowait()
                self._append(text)
                if kind == "catalog":
                    self.reload_catalog(preserve=True)
                    self.status.set(text)
                elif kind in {"done", "error"}:
                    self.status.set(text)
        except queue.Empty:
            pass
        self.after(100, self._drain_events)


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        raise SystemExit("Python 3.10 or newer is required.")
    MANUAL_ROOT.mkdir(parents=True, exist_ok=True)
    ManualManifestDownloader().mainloop()
