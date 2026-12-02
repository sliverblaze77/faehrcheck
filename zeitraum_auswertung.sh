#!/bin/bash
#
# zeitraum_auswertung.sh — ausfaelle_leerfahrten.py für alle Tage mit AIS-Daten
# ----------------------------------------------------------------------------
# Läuft in /opt/hadag. Schreibt je Tag Ausgabe und CSVs nach auswertung/
# und fasst am Ende mit zusammenfassung.py zusammen.
#
# Aufruf:
#   ./zeitraum_auswertung.sh                      # alle Tage bis gestern
#   ./zeitraum_auswertung.sh 2026-09-01 2026-09-30  # nur dieser Zeitraum

set -u
cd /opt/hadag

# Standard: bis gestern — der laufende Tag ist noch nicht abgeschlossen
VON="${1:-0000-00-00}"
BIS="${2:-$(date -d yesterday +%F)}"
OUT="auswertung"
mkdir -p "$OUT"

TAGE=$(sqlite3 hadag_ais.sqlite \
  "SELECT DISTINCT substr(ts_utc,1,10) FROM positions
   WHERE substr(ts_utc,1,10) BETWEEN '$VON' AND '$BIS' ORDER BY 1;")

for TAG in $TAGE; do
    echo "== $TAG"
    ./venv/bin/python ausfaelle_leerfahrten.py \
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv \
        --gtfs-dir gtfs \
        --linien 62,64,68,73 \
        --datum "$TAG" \
        --out-dir "$OUT" > "$OUT/ausgabe_$TAG.txt" 2>&1 \
      || echo "   (übersprungen, siehe $OUT/ausgabe_$TAG.txt)"
done

./venv/bin/python zusammenfassung.py --dir "$OUT" --von "$VON" --bis "$BIS" \
    | tee "$OUT/zusammenfassung.txt"
