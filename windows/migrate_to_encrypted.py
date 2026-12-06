"""
migrate_to_encrypted.py — One-shot repo encryption migration.

Wandelt das GitHub-Repo von Plaintext-JSONs auf verschlüsselte Payloads um:

  Vorher:                       Nachher:
    games.json         →          data/a.bin
    game_data.json     →          data/b.bin
    dlc_data.json      →          data/c.bin
    cmds.json          →          data/d.bin

Schritte (in dieser Reihenfolge):
  1) Existierende JSONs herunterladen und parsen
  2) Verschlüsselte Versionen unter `data/<x>.bin` hochladen
  3) Verifizieren dass die verschlüsselten Files lesbar sind
  4) Erst nach erfolgreicher Verifikation: die Original-JSONs löschen

Wenn irgendwas zwischendrin schiefgeht, brechen wir VOR dem Löschen ab.
Die Plaintext-JSONs bleiben dann erhalten.

Aufruf:
  python migrate_to_encrypted.py             # interaktiv
  python migrate_to_encrypted.py --dry-run   # nur zeigen, nichts tun
  python migrate_to_encrypted.py --yes       # alle Bestätigungen überspringen
  python migrate_to_encrypted.py --skip-delete  # encrypten + verifizieren, plaintext lassen

WARNUNG: Nach erfolgreicher Migration funktioniert dein Launcher NUR NOCH mit
einer Build die die crypto.rs eingebaut hat (Version 1.0.4+). Ältere Launcher-
Builds können die `data/*.bin` nicht entschlüsseln und sehen ein leeres Repo.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ── Config ──────────────────────────────────────────────────────────────────
OWNER  = "ZazaJr24"
REPO   = "Game-Files-UpdateR"
BRANCH = "main"
TOKEN  = os.environ.get("GITHUB_TOKEN", "")

PLAINTEXT_TO_ENCRYPTED = {
    "games.json":     "data/a.bin",
    "game_data.json": "data/b.bin",
    "dlc_data.json":  "data/c.bin",
    "cmds.json":      "data/d.bin",
}

API = f"https://api.github.com/repos/{OWNER}/{REPO}"

# ANSI colors
class S:
    OK = "\033[32m"; WARN = "\033[33m"; ERR = "\033[31m"
    DIM = "\033[2m"; BOLD = "\033[1m"; CYAN = "\033[36m"; RESET = "\033[0m"

if os.name == "nt":
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        for k in ("OK","WARN","ERR","DIM","BOLD","CYAN","RESET"):
            setattr(S, k, "")

def info(m):  print(f"{S.CYAN}ℹ{S.RESET}  {m}")
def good(m):  print(f"{S.OK}✓{S.RESET}  {m}")
def warn(m):  print(f"{S.WARN}⚠{S.RESET}  {m}")
def err(m):   print(f"{S.ERR}✗{S.RESET}  {m}")
def step(n, t, m): print(f"\n{S.BOLD}[{n}/{t}] {m}{S.RESET}")
def dim(m):   print(f"{S.DIM}{m}{S.RESET}")


# ── Pull encryption from the pusher to keep one source of truth for the key ─
def load_pusher_crypto():
    """Load encrypt_payload + decrypt_payload from gu_github_pusher.py so we
    use the exact same MASTER_KEY and AES implementation. The script must
    live in the same directory as gu_github_pusher.py."""
    here = Path(__file__).resolve().parent
    candidates = [
        here / "gu_github_pusher.py",
        here / "gu_github_pusher_v2.py",
        here.parent / "gu_github_pusher.py",
    ]
    for cand in candidates:
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("_pusher", cand)
            mod = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(mod)
            except SystemExit:
                # The pusher tries to launch a Qt app if run as __main__,
                # but importing it shouldn't trigger that. Catch just in case.
                pass
            if hasattr(mod, "encrypt_payload") and hasattr(mod, "decrypt_payload"):
                return mod.encrypt_payload, mod.decrypt_payload, str(cand)
    err("Konnte gu_github_pusher.py nicht finden. Lege das Migrations-Skript in den selben Ordner.")
    sys.exit(1)


# ── Tiny GitHub API client ──────────────────────────────────────────────────
def _hdrs(extra=None):
    h = {"Authorization": f"token {TOKEN}",
         "Accept":        "application/vnd.github.v3+json",
         "User-Agent":    "TheDarkTides-Encryptor/1.0",
         "Content-Type":  "application/json",
         "Connection":    "close"}
    if extra: h.update(extra)
    return h

def _req(url, data=None, method=None, timeout=60):
    last = None
    for attempt in range(5):
        if attempt: time.sleep(min(2 ** attempt, 16))
        try:
            kw = {"method": method} if method else {}
            req = urllib.request.Request(url, data, _hdrs(), **kw)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError:
            raise
        except (OSError, urllib.error.URLError) as e:
            last = e
    raise RuntimeError(f"5 retries failed: {last}")

def gh_get_file(repo_path):
    """Returns (content_str, sha) or (None, None) if missing."""
    import base64
    url = f"{API}/contents/{urllib.parse.quote(repo_path, safe='/')}?ref={BRANCH}"
    try:
        raw = _req(url)
        d = json.loads(raw)
        if d.get("encoding") == "base64" and d.get("content"):
            content = base64.b64decode(d["content"]).decode("utf-8")
        elif d.get("download_url"):
            content = _req(d["download_url"]).decode("utf-8")
        else:
            return None, None
        return content, d.get("sha")
    except urllib.error.HTTPError as e:
        if e.code == 404: return None, None
        raise

def gh_put_file(repo_path, content_str, sha, message):
    import base64
    body = {
        "message": message,
        "content": base64.b64encode(content_str.encode("utf-8")).decode("ascii"),
        "branch":  BRANCH,
    }
    if sha: body["sha"] = sha
    url = f"{API}/contents/{urllib.parse.quote(repo_path, safe='/')}"
    try:
        _req(url, data=json.dumps(body).encode(), method="PUT", timeout=60)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}")

def gh_delete_file(repo_path, sha, message):
    body = {"message": message, "sha": sha, "branch": BRANCH}
    url = f"{API}/contents/{urllib.parse.quote(repo_path, safe='/')}"
    try:
        _req(url, data=json.dumps(body).encode(), method="DELETE", timeout=30)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return  # already gone
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")


# ── Main ────────────────────────────────────────────────────────────────────
def main():
    p = argparse.ArgumentParser(description="Encrypt the repo's config files.")
    p.add_argument("--dry-run",     action="store_true", help="Zeigen was passiert, nichts ändern.")
    p.add_argument("--yes",         action="store_true", help="Bestätigungen überspringen.")
    p.add_argument("--skip-delete", action="store_true", help="Encrypten + verifizieren, plaintext-JSONs lassen.")
    args = p.parse_args()

    print(f"{S.BOLD}The Dark Tides — Repo-Encryption-Migration{S.RESET}")
    print(f"  Repo:  {OWNER}/{REPO}@{BRANCH}")
    if args.dry_run: warn("DRY RUN — auf GitHub passiert nichts.")

    encrypt_payload, decrypt_payload, src_path = load_pusher_crypto()
    info(f"Crypto geladen aus: {src_path}")

    # Quick self-test: encrypt and decrypt a probe payload.
    probe = '{"probe":true,"value":"αβγ déjà vu"}'
    if decrypt_payload(encrypt_payload(probe)) != probe:
        err("Crypto self-test fehlgeschlagen — Migration abgebrochen.")
        return 1
    good("Crypto self-test OK")

    # ── Step 1: download existing plaintext JSONs ──
    step(1, 4, "Lade Plaintext-JSONs herunter")
    sources = {}  # plaintext_path → (content, sha)
    for plain in PLAINTEXT_TO_ENCRYPTED:
        content, sha = gh_get_file(plain)
        if content is None:
            warn(f"  {plain} fehlt — überspringe.")
            continue
        try:
            json.loads(content)
        except Exception as e:
            err(f"  {plain} ist kein gültiges JSON: {e}")
            return 1
        sources[plain] = (content, sha)
        good(f"  {plain} ({len(content)} bytes, sha {sha[:7]})")
    if not sources:
        err("Keine der vier JSONs gefunden — gibt es im Repo nichts zum Migrieren?")
        return 1

    # ── Step 2: encrypt + upload ──
    step(2, 4, "Verschlüssele und lade nach data/<x>.bin hoch")
    if args.dry_run:
        for plain, (content, _) in sources.items():
            target = PLAINTEXT_TO_ENCRYPTED[plain]
            ct = encrypt_payload(content)
            info(f"  würde {plain} → {target} hochladen ({len(content)} → {len(ct)} bytes)")
    else:
        for plain, (content, _) in sources.items():
            target = PLAINTEXT_TO_ENCRYPTED[plain]
            ct = encrypt_payload(content)
            # Resolve the SHA of any existing target file so we overwrite
            # cleanly instead of getting a 422 on PUT.
            _, existing_sha = gh_get_file(target)
            try:
                gh_put_file(target, ct, existing_sha, f"migrate: encrypted {plain}")
            except Exception as e:
                err(f"  {target} upload fehlgeschlagen: {e}")
                return 2
            good(f"  {plain} → {target}  ({len(content)} → {len(ct)} bytes)")

    # ── Step 3: read the encrypted files back, decrypt, compare ──
    step(3, 4, "Verifiziere — entschlüsseln und vergleichen")
    if args.dry_run:
        info("DRY RUN — Verifikation übersprungen.")
    else:
        all_ok = True
        for plain, (orig, _) in sources.items():
            target = PLAINTEXT_TO_ENCRYPTED[plain]
            ct, _ = gh_get_file(target)
            if not ct:
                err(f"  {target} ließ sich nicht laden!")
                all_ok = False
                continue
            try:
                pt = decrypt_payload(ct)
            except Exception as e:
                err(f"  {target} Decrypt fehlgeschlagen: {e}")
                all_ok = False
                continue
            if pt.strip() != orig.strip():
                # JSON re-encoding may differ in whitespace; normalize and
                # compare as data structures instead.
                try:
                    if json.loads(pt) != json.loads(orig):
                        err(f"  {target} Inhalt unterschiedlich nach Decrypt!")
                        all_ok = False
                        continue
                except Exception:
                    err(f"  {target} unentschlüsselbar als JSON nach Decrypt")
                    all_ok = False
                    continue
            good(f"  {plain} ↔ {target}  matched")
        if not all_ok:
            err("Verifikation fehlgeschlagen — breche VOR dem Löschen ab.")
            err("Die alten Plaintext-JSONs sind noch da, der Launcher funktioniert weiter.")
            return 3

    # ── Step 4: delete the plaintext originals ──
    step(4, 4, "Lösche alte Plaintext-JSONs")
    if args.dry_run:
        info("DRY RUN — Plaintext-JSONs bleiben unverändert.")
    elif args.skip_delete:
        info("--skip-delete gesetzt — Plaintext-JSONs bleiben erhalten.")
    else:
        if not args.yes:
            print()
            warn(f"Im Begriff zu löschen:  {', '.join(sources.keys())}")
            print(f"  Tippe {S.BOLD}DELETE{S.RESET} ein zum Bestätigen, oder Enter zum Abbrechen: ", end="", flush=True)
            ans = input().strip()
            if ans != "DELETE":
                warn("Abgebrochen — Plaintext-JSONs bleiben.")
                return 0
        for plain, (_, sha) in sources.items():
            try:
                gh_delete_file(plain, sha, f"migrate: removed plaintext {plain}")
                good(f"  {plain} gelöscht")
            except Exception as e:
                err(f"  {plain} konnte nicht gelöscht werden: {e}")

    print()
    good(f"{S.BOLD}Migration abgeschlossen.{S.RESET}")
    info("Der neue Launcher (Build mit crypto.rs) liest jetzt die verschlüsselten Files.")
    info("Alte Launcher-Builds funktionieren ab jetzt nicht mehr — bitte alle Nutzer updaten.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        err("Abbruch durch Benutzer (Ctrl+C).")
        sys.exit(130)
