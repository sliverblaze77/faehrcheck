#!/bin/bash
#
# nacht_auswertung.sh — nächtliche Aktualisierung der Website-Statistik
# ---------------------------------------------------------------------
# Rechnet die letzten TAGE abgeschlossenen Tage mit ausfaelle_leerfahrten.py
# (Vorstands-Methode) für alle HADAG-Linien und überträgt sie in die
# Website-Datenbank. Die Ausfallstatistik der Seite zeigt davon nur
# 62/64/68/73 (app.py, LINIEN_AUSFALL); die übrigen Linien braucht das
# Netzdiagramm, um den Einsatz jedes Schiffs vollständig zu verteilen.
# Die letzten Tage werden jeweils neu gerechnet, weil Meldungen kurz nach
# Mitternacht noch zum Vortag gehören können.
#
# Ersetzt den bisherigen Cron-Aufruf von web/auswertung.py.
#
# Aufruf (cron, 3:20 Uhr):
#   20 3 * * * /opt/hadag/web/nacht_auswertung.sh >> /opt/hadag/web/auswertung.log 2>&1
#
# Einmalig für einen ganzen Zeitraum (z.B. Erstbefüllung):
#   /opt/hadag/web/nacht_auswertung.sh 2026-09-03 2026-10-04

set -u
cd /opt/hadag

TAGE=3
VON="${1:-$(date -d "$TAGE days ago" +%F)}"
BIS="${2:-$(date -d yesterday +%F)}"
OUT=/opt/hadag/auswertung
mkdir -p "$OUT"

echo "=== $(date '+%F %T') Website-Auswertung $VON bis $BIS"

TAG="$VON"
while [[ "$TAG" < "$BIS" || "$TAG" == "$BIS" ]]; do
    ./venv/bin/python ausfaelle_leerfahrten.py \
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv \
        --gtfs-dir gtfs \
        --linien 61,62,64,65,68,72,73,75 \
        --datum "$TAG" \
        --out-dir "$OUT" > "$OUT/ausgabe_$TAG.txt" 2>&1 \
      && echo "  $TAG ok" \
      || echo "  $TAG FEHLER, siehe $OUT/ausgabe_$TAG.txt"
    TAG=$(date -d "$TAG + 1 day" +%F)
done

./venv/bin/python web/importiere_auswertung.py --dir "$OUT" --von "$VON" --bis "$BIS" \
    --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv
