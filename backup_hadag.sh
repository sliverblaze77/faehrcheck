#!/bin/bash
#
# backup_hadag.sh — tägliche Sicherung der HADAG-Datenbank
# ---------------------------------------------------------
# * zieht mit `VACUUM INTO` eine konsistente, kompakte Kopie. Anders als
#   `.backup` beginnt VACUUM INTO nicht von vorn, wenn Tracker oder lokaler
#   Empfang währenddessen schreiben (bis 14.12.2026 hingen die Sicherungen
#   deshalb tagelang und stapelten sich).
# * flock verhindert, dass zwei Läufe gleichzeitig arbeiten; timeout bricht
#   einen Lauf nach MAX_DAUER ab.
# * prüft die Kopie (PRAGMA integrity_check) und komprimiert sie mit gzip
# * Rotation: tägliche Sicherungen KEEP_DAYS Tage, sonntags zusätzlich eine
#   Wochensicherung in woche/, die KEEP_WEEKS Wochen bleibt
# * räumt Teildateien abgebrochener Läufe auf
# * schreibt ein knappes Protokoll
#
# Aufruf automatisch per cron:
#   30 3 * * * /opt/hadag/backup_hadag.sh

set -euo pipefail

# ---- Konfiguration --------------------------------------------------------
DB="/opt/hadag/hadag_ais.sqlite"
BACKUP_DIR="/opt/hadag/backups"
WEEK_DIR="${BACKUP_DIR}/woche"
KEEP_DAYS=7
KEEP_WEEKS=4
MAX_DAUER=3h
LOG="/opt/hadag/backups/backup.log"
LOCK="/opt/hadag/backups/.backup.lock"
# ---------------------------------------------------------------------------

mkdir -p "$BACKUP_DIR" "$WEEK_DIR"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

exec 9>"$LOCK"
if ! flock -n 9; then
    log "ÜBERSPRUNGEN  vorheriger Lauf ist noch aktiv"
    exit 1
fi

STAMP="$(date +%Y%m%d_%H%M%S)"
TARGET="${BACKUP_DIR}/hadag_${STAMP}.sqlite"

# Teildatei bei Abbruch oder Fehler nicht liegen lassen
trap 'rm -f "$TARGET" "${TARGET}-journal"' EXIT

# 1. Konsistente Kopie ziehen
if ! ERR="$(timeout "$MAX_DAUER" sqlite3 -cmd '.timeout 120000' "$DB" "VACUUM INTO '${TARGET}'" 2>&1)"; then
    log "FEHLER  VACUUM INTO fehlgeschlagen oder länger als ${MAX_DAUER} für ${DB}: ${ERR}"
    exit 1
fi

# 2. Integrität der Kopie prüfen
if [ "$(sqlite3 "$TARGET" 'PRAGMA integrity_check;')" != "ok" ]; then
    log "FEHLER  Integritätsprüfung fehlgeschlagen, Kopie verworfen: ${TARGET}"
    exit 1
fi

gzip -f "$TARGET"
trap - EXIT
SIZE="$(du -h "${TARGET}.gz" | cut -f1)"
log "OK  ${TARGET}.gz (${SIZE})"

# 3. Sonntags Wochensicherung (harter Link, kostet keinen Platz zusätzlich,
#    solange die Tagessicherung noch existiert)
if [ "$(date +%u)" = "7" ]; then
    ln -f "${TARGET}.gz" "${WEEK_DIR}/hadag_woche_${STAMP}.sqlite.gz"
    log "Wochensicherung: ${WEEK_DIR}/hadag_woche_${STAMP}.sqlite.gz"
fi

# 4. Alte Sicherungen und Teildateien aufräumen
DEL_D="$(find "$BACKUP_DIR" -maxdepth 1 -name 'hadag_2*.sqlite.gz' -mtime +$((KEEP_DAYS - 1)) -print -delete | wc -l)"
DEL_W="$(find "$WEEK_DIR" -maxdepth 1 -name 'hadag_woche_*.sqlite.gz' -mtime +$((KEEP_WEEKS * 7 - 1)) -print -delete | wc -l)"
DEL_T="$(find "$BACKUP_DIR" -maxdepth 1 \( -name 'hadag_2*.sqlite' -o -name 'hadag_2*.sqlite-journal' \) -mmin +600 -print -delete | wc -l)"
if [ $((DEL_D + DEL_W + DEL_T)) -gt 0 ]; then
    log "Aufgeräumt: ${DEL_D} Tages-, ${DEL_W} Wochensicherung(en), ${DEL_T} Teildatei(en)"
fi
