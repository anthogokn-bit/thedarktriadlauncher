@echo off
REM ─────────────────────────────────────────────────────────────────────────
REM  Generate manifest + lua for ALL catalog games via Hubcap.
REM  Resumes automatically: already-generated games (and duplicate app ids)
REM  are skipped, so just run this once a day until everything is done — the
REM  Hubcap API allows ~25 new manifests per day.
REM  The API key is read from the pusher's local secrets file (no key here).
REM ─────────────────────────────────────────────────────────────────────────
cd /d "%~dp0"
python tools\hubcap_batch.py --count 999
echo.
echo Done for today. Re-run tomorrow to continue where it stopped.
pause
