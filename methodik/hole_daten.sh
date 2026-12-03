#!/bin/bash
#
# hole_daten.sh — aktuelle Daten vom Server nach daten/vps/ kopieren (macOS/Linux)
# -------------------------------------------------------------------------------
# Holt NICHT die laufende Datenbank, sondern zieht auf dem Server zuerst eine
# konsistente Kopie (sqlite3 .backup) — der Tracker schreibt ständig hinein.
#
# Aufruf im Ordner methodik/:
#   HADAG_SERVER=benutzer@server ./hole_daten.sh
#
# Voraussetzung: SSH-Zugang zum Server. daten/ steht in .gitignore.

set -euo pipefail
SERVER="${HADAG_SERVER:?Bitte HADAG_SERVER=benutzer@server setzen}"
BASIS="${HADAG_BASIS:-/opt/hadag}"
ZIEL="daten/vps"
mkdir -p "$ZIEL"

echo "1/4  Konsistente Kopie der AIS-Datenbank auf dem Server ziehen …"
ssh "$SERVER" "sqlite3 $BASIS/hadag_ais.sqlite \".backup '/tmp/hadag_export.sqlite'\" && gzip -f /tmp/hadag_export.sqlite"

echo "2/4  Herunterladen (kann je nach Größe dauern) …"
scp "$SERVER:/tmp/hadag_export.sqlite.gz" "$ZIEL/"
ssh "$SERVER" "rm -f /tmp/hadag_export.sqlite.gz"
gunzip -f "$ZIEL/hadag_export.sqlite.gz"
mv "$ZIEL/hadag_export.sqlite" "$ZIEL/hadag_ais.sqlite"

echo "3/4  Auswertungs-CSVs, Website-DB und Fahrplan …"
scp -r "$SERVER:$BASIS/auswertung" "$ZIEL/"
ssh "$SERVER" "sqlite3 $BASIS/web/faehrinfo.sqlite \".backup '/tmp/faehrinfo_export.sqlite'\""
scp "$SERVER:/tmp/faehrinfo_export.sqlite" "$ZIEL/faehrinfo.sqlite"
ssh "$SERVER" "rm -f /tmp/faehrinfo_export.sqlite"
scp "$SERVER:$BASIS/gtfs/faehre_fahrplan.csv" "$ZIEL/" || echo "   (faehre_fahrplan.csv nicht gefunden)"
scp "$SERVER:$BASIS/gtfs/calendar.txt" "$SERVER:$BASIS/gtfs/calendar_dates.txt" "$ZIEL/" 2>/dev/null || true

echo "4/4  Fertig:"
ls -lh "$ZIEL"
