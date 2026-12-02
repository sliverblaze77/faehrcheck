#!/bin/bash
#
# backup_hadag.sh — tägliche Sicherung der HADAG-Datenbank
# ---------------------------------------------------------
# * zieht mit SQLites .backup eine konsistente Kopie (auch bei laufendem
#   Tracker gefahrlos — kein Kopieren einer Datei, in die gerade
#   geschrieben wird)
# * komprimiert die Kopie mit gzip
# * löscht Sicherungen, die älter als KEEP_DAYS Tage sind
# * schreibt ein knappes Protokoll, damit man den Erfolg nachvollziehen kann
#
# Aufruf automatisch per cron (siehe Einrichtungsanleitung).

set -euo pipefail

# ---- Konfiguration --------------------------------------------------------
DB="/opt/hadag/hadag_ais.sqlite"
BACKUP_DIR="/opt/hadag/backups"
KEEP_DAYS=14
LOG="/opt/hadag/backups/backup.log"
# ---------------------------------------------------------------------------

STAMP="$(date +%Y%m%d_%H%M%S)"
TARGET="${BACKUP_DIR}/hadag_${STAMP}.sqlite"

mkdir -p "$BACKUP_DIR"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

# 1. Konsistente Kopie ziehen
 if ERR="$(sqlite3 -cmd '.timeout 120000' "$DB" ".backup '${TARGET}'" 2>&1)"; then
    # 2. Integrität der Kopie prüfen
    if [ "$(sqlite3 "$TARGET" 'PRAGMA integrity_check;')" = "ok" ]; then
        gzip -f "$TARGET"
        SIZE="$(du -h "${TARGET}.gz" | cut -f1)"
        log "OK  ${TARGET}.gz (${SIZE})"
    else
        log "FEHLER  Integritätsprüfung fehlgeschlagen, Kopie verworfen: ${TARGET}"
        rm -f "$TARGET"
        exit 1
    fi
else
    log "FEHLER  .backup fehlgeschlagen für ${DB}: ${ERR}"
    exit 1
fi

# 3. Alte Sicherungen aufräumen
DELETED="$(find "$BACKUP_DIR" -name 'hadag_*.sqlite.gz' -mtime +${KEEP_DAYS} -print -delete | wc -l)"
if [ "$DELETED" -gt 0 ]; then
    log "Aufgeräumt: ${DELETED} Sicherung(en) älter als ${KEEP_DAYS} Tage gelöscht"
fi
