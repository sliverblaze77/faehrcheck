#!/bin/bash
#
# nacht_auswertung.sh — nächtliche Aktualisierung der Website-Statistik
# ---------------------------------------------------------------------
# 1. ausfaelle_leerfahrten.py für die letzten TAGE abgeschlossenen Tage,
#    alle HADAG-Linien (Fenster −2/+10 min, Stufe 4, kombinierte Daten). Die Quoten der Seite
#    zeigen davon nur 62/64; die übrigen Linien braucht das Netzdiagramm.
# 2. pendel_68.py: Überfahrtszählung der 68 (Untergrenze der Ausfallquote),
#    Tageswerte in die Website-Datenbank.
# 3. importiere_auswertung.py: Abgleich in faehrinfo.sqlite (keine
#    Leerfahrten mehr).
# 4. quoten_berechnen.py: Tracker-Laufzeit je Tag (auswertbare Tage) und
#    Quoten mit Tages-Bootstrap für Gesamtzeitraum und letzte 28 Tage.
#
# Die letzten Tage werden jeweils neu gerechnet, weil Meldungen kurz nach
# Mitternacht noch zum Vortag gehören können.
#
# Aufruf (cron, 3:20 Uhr):
#   20 3 * * * /opt/hadag/web/nacht_auswertung.sh >> /opt/hadag/web/auswertung.log 2>&1
#
# Einmalig für einen ganzen Zeitraum (z.B. Erstbefüllung):
#   /opt/hadag/web/nacht_auswertung.sh 2026-09-03 2026-10-19

set -u
cd /opt/hadag

TAGE=3
VON="${1:-$(date -d "$TAGE days ago" +%F)}"
BIS="${2:-$(date -d yesterday +%F)}"
OUT=/opt/hadag/auswertung
APP_DB=/opt/hadag/web/faehrinfo.sqlite
# Datenquelle: positions (nur aisstream), positions_kombiniert
# (aisstream + lokaler Empfänger) oder positions_ow_kombiniert (Open Waters +
# lokaler Empfänger). 08.12.2026: kombiniert (Freigabe GQ). Seit 21.12.2026
# Open Waters + lokal, weil aisstream lückenhaft ist und am 31.12. endet
# (Freigabe GQ). Tracker-Laufzeit und -Lücken kommen dann aus Open Waters.
TABELLE=positions_ow_kombiniert
TRACKER_TABELLE=positions_openwaters
# Halteerkennung: HALTE=stufe4 (docs/STUFE4_METHODIK.md) oder HALTE=alt
# (bis Stufe 3, --halte-alt). Seit 08.12.2026 stufe4 (Freigabe GQ).
HALTE=stufe4
HALTE_OPT=()
[[ "$HALTE" == "alt" ]] && HALTE_OPT=(--halte-alt)
mkdir -p "$OUT"

# Sicht Open Waters + lokal anlegen (idempotent)
./venv/bin/python - <<'PY'
import sqlite3
con = sqlite3.connect("hadag_ais.sqlite", timeout=60)
con.execute("""
CREATE VIEW IF NOT EXISTS positions_ow_kombiniert AS
    SELECT mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status,
           'openwaters' AS quelle FROM positions_openwaters
    UNION ALL
    SELECT mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status,
           'lokal' AS quelle FROM positions_lokal""")
con.commit()
PY

echo "=== $(date '+%F %T') Website-Auswertung $VON bis $BIS (Quelle: $TABELLE, Halte: $HALTE)"

TAG="$VON"
while [[ "$TAG" < "$BIS" || "$TAG" == "$BIS" ]]; do
    ./venv/bin/python ausfaelle_leerfahrten.py \
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv \
        --gtfs-dir gtfs \
        --linien 61,62,64,65,68,72,73,75 \
        --datum "$TAG" \
        --tabelle "$TABELLE" "${HALTE_OPT[@]}" \
        --out-dir "$OUT" > "$OUT/ausgabe_$TAG.txt" 2>&1 \
      && echo "  $TAG ok" \
      || echo "  $TAG FEHLER, siehe $OUT/ausgabe_$TAG.txt"
    TAG=$(date -d "$TAG + 1 day" +%F)
done

./venv/bin/python pendel_68.py --db hadag_ais.sqlite --fahrplan fahrplan_68.csv \
    --von "$VON" --bis "$BIS" --auswertung-dir "$OUT" --tabelle "$TABELLE" \
    --out "$OUT/pendel_68_nacht.csv" --app-db "$APP_DB" > "$OUT/pendel_68_nacht.txt" 2>&1 \
  && echo "  pendel_68 ok" \
  || echo "  pendel_68 FEHLER, siehe $OUT/pendel_68_nacht.txt"

./venv/bin/python web/importiere_auswertung.py --dir "$OUT" --von "$VON" --bis "$BIS" \
    --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv --app-db "$APP_DB"

./venv/bin/python web/quoten_berechnen.py --app-db "$APP_DB" \
    --tracker-db hadag_ais.sqlite --tracker-tabelle "$TRACKER_TABELLE" \
    --von "$VON" --bis "$BIS"
