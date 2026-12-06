# The Dark Tides Launcher — Linux Build

Die **Download- und Verify-Engine ist nativ in Rust** (`src/native_engine/`) — kein
.NET, kein externer Prozess. Damit läuft der Kern (Spiele laden + verifizieren) auch
auf **Linux**. Ein Tauri-GUI-Build braucht aber WebKitGTK-Systembibliotheken, die es
nur auf Linux gibt — **von Windows aus lässt sich das nicht cross-compilen**. Darum
muss die Linux-Version *auf* Linux gebaut werden. Hier sind drei fertige Wege.

## Option A — GitHub Actions (am einfachsten, kein lokales Setup)

1. Repo zu GitHub pushen.
2. Tab **Actions → „Build Linux" → „Run workflow"** (oder einen Tag `v*` pushen).
3. Nach ~10–15 min unter **Artifacts** herunterladen: `the-dark-tides-linux`
   enthält das Binary, `*.AppImage` und `*.deb`.

Workflow: [.github/workflows/build-linux.yml](.github/workflows/build-linux.yml)

## Option B — Docker (lokal, ohne Linux-Rechner)

```bash
docker build -f Dockerfile.linux -t tdt-linux .
docker create --name tdt tdt-linux
docker cp tdt:/out ./dist-linux
docker rm tdt
```

Ergebnis in `./dist-linux/`.

## CachyOS / Arch (pacman) — natives Paket

Auf CachyOS oder anderem Arch ein richtiges `pacman`-Paket bauen — aus dem
Repo-Root (Ordner mit der `PKGBUILD`):

```bash
makepkg -si
```

Installiert `the-dark-tides-launcher` (im Menü als „The Dark Tides"). Zieht
`webkit2gtk-4.1`, `gtk3`, `libayatana-appindicator`, `librsvg`, `openssl`
automatisch als Abhängigkeiten. Siehe [PKGBUILD](PKGBUILD).

Schnell-Test ohne Paket: `./build-linux.sh` (erkennt `pacman` automatisch).

## Bazzite (Fedora-Atomic / immutable) — AppImage nutzen

Bazzite ist immutable — `dnf install` ins System geht nicht. Zwei Wege:

1. **AppImage** (empfohlen): aus Option A (GitHub Actions) oder Option B (Docker)
   holen, `chmod +x *.AppImage` und doppelklicken/starten. Braucht nur FUSE
   (auf Bazzite/Steam-Deck-Basis vorhanden). Läuft auch im Game-Mode.
2. **In einer distrobox bauen** (falls du selbst kompilieren willst):
   ```bash
   distrobox create -n tdt -i fedora:40
   distrobox enter tdt -- bash -c "cd /pfad/zum/repo && ./build-linux.sh"
   ```

## Option C — Direkt auf einem Linux-Rechner (oder WSL)

```bash
chmod +x build-linux.sh
./build-linux.sh
```

Das Skript installiert die Abhängigkeiten (Debian/Ubuntu via `apt`), Rust und die
Tauri CLI und baut alles nach `./dist-linux/`.

### Manuell (falls du es selbst steuern willst)

```bash
sudo apt-get update && sudo apt-get install -y \
  libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev \
  librsvg2-dev patchelf build-essential libssl-dev libxdo-dev curl wget file
cargo install tauri-cli --version "^2" --locked
cargo build --release --bin thedarktides-launcher      # rohes Binary
cargo tauri build --bundles appimage,deb               # AppImage + .deb
```

## Ergebnis

| Datei | Beschreibung |
|---|---|
| `thedarktides-launcher` | rohes ELF-Binary, braucht `libwebkit2gtk-4.1` zur Laufzeit |
| `*.AppImage` | portabel, ausführbar machen (`chmod +x`) und doppelklicken |
| `*.deb` | `sudo apt install ./*.deb` (Debian/Ubuntu) |

## Was auf Linux funktioniert / nicht

- ✅ **Spiele herunterladen + verifizieren** — über die native Rust-Engine
  (direkt vom Steam-CDN, Chunk-Adler32-Verify, Resume/Repair).
- ✅ Launcher-UI, Manifest-/Katalog-Anzeige.
- ⚠️ **Windows-only** (per `#[cfg(windows)]` auskompiliert, auf Linux inert):
  DNS-Verwaltung mit UAC und der `.bat`-Self-Updater. Download, Resume, Verify
  und öffentliche Build-Auswahl laufen auf beiden Plattformen nativ.

## Hinweis zum Cross-Build von Windows

Geht nicht praktikabel: `ring` (über rustls/reqwest) braucht beim Bauen einen
C-Compiler für das Linux-Target, und Tauri braucht GTK/WebKit-Systembibliotheken.
Beides ist auf einer Windows-Maschine nicht vorhanden → auf Linux/CI bauen.
