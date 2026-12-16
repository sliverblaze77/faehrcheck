# Fährinfo Finkenwerder — Einrichtung auf dem VPS

Die Website zeigt zweierlei: welches Schiff als nächstes ab Finkenwerder
fährt (live aus AIS) und wie viele planmäßige Fahrten der Linien 62 und 64
ausgefallen sind (Soll aus GTFS gegen Ist aus AIS).

Sie läuft zunächst **nur intern**, erreichbar über einen SSH-Tunnel. Der
Schritt ins öffentliche Netz steht am Ende und ist reine Konfiguration.

**Voraussetzung:** `faehre_fahrplan.csv` muss vorhanden sein. Falls noch
nicht geschehen, erst die HVV-GTFS-Daten besorgen und
`gtfs_faehre_filter.py` laufen lassen — ohne Soll-Fahrplan kann die Seite
keine Ausfälle zählen.

---

## Schritt 1: Dateien hochladen

Auf deinem eigenen Rechner:

```bash
scp hadag-web.tar.gz hadag@<vps>:/opt/hadag/
```

Auf dem Server:

```bash
ssh hadag@<vps>
cd /opt/hadag
tar -xzf hadag-web.tar.gz
ls -l /opt/hadag/web
```

Es sollten `faehrinfo.py`, `auswertung.py`, `app.py`, `testdaten.py` und
der Ordner `static/` erscheinen.

---

## Schritt 2: Pakete nachinstallieren

Die vorhandene virtualenv wird weiterbenutzt:

```bash
/opt/hadag/venv/bin/pip install fastapi uvicorn
```

---

## Schritt 3: Index auf der Tracker-Datenbank anlegen

Die Auswertung filtert nach Zeit. Der vorhandene Index liegt auf
`(mmsi, ts_utc)` und hilft dabei nicht — ohne eigenen Zeitindex wird jede
Abfrage zum vollständigen Durchlauf über fast eine Million Zeilen.

Das Anlegen sperrt die Datei kurz zum Schreiben. Damit der Tracker in
dieser Zeit keine Meldungen verliert, hältst du ihn kurz an:

```bash
sudo systemctl stop hadag-tracker
sqlite3 /opt/hadag/hadag_ais.sqlite "CREATE INDEX IF NOT EXISTS idx_ts ON positions (ts_utc);"
sudo systemctl start hadag-tracker
systemctl status hadag-tracker --no-pager
```

Rechne mit einigen Sekunden. Die Lücke im Datenstrom ist kürzer als eine
typische Empfangslücke und fällt in der Auswertung nicht ins Gewicht.

---

## Schritt 4: Erste Auswertung

```bash
cd /opt/hadag/web
/opt/hadag/venv/bin/python auswertung.py \
    --tracker-db /opt/hadag/hadag_ais.sqlite \
    --gtfs-dir /opt/hadag/gtfs \
    --stop-id <deine-stop-ids> \
    --tage 40
```

Die `--stop-id` sind die stop_ids des Fähranlegers Finkenwerder aus
`stops.txt`. Ohne diese Angabe filtert das Skript über den
Haltestellennamen — und fängt sich dabei möglicherweise die
gleichnamigen Bushaltestellen mit dem Zusatz `(Fähre)` ein.

Die Ausgabe nennt dir vier Zahlen: wie viele Soll-Abfahrten es gab, wie
viele Fahrten erkannt wurden, und wie sich das auf *gefahren*,
*ausgefallen* und *unbekannt* verteilt.

**Auf „unbekannt" achten.** Das sind planmäßige Abfahrten, zu denen keine
Fahrt erkannt wurde, bei denen aber der AIS-Empfang in dieser Stunde zu
dünn war, um daraus einen Ausfall abzuleiten. Sie werden nirgends als
Ausfall gezählt. Ist dieser Anteil hoch, hattest du Empfangsprobleme —
dann ist nicht die Fähre das Problem, sondern die Datenlage.

---

## Schritt 5: Dienst einrichten

```bash
sudo nano /etc/systemd/system/hadag-web.service
```

```ini
[Unit]
Description=Fährinfo Finkenwerder
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=hadag
Group=hadag
WorkingDirectory=/opt/hadag/web
Environment=HADAG_TRACKER_DB=/opt/hadag/hadag_ais.sqlite
Environment=HADAG_APP_DB=/opt/hadag/web/faehrinfo.sqlite
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/hadag/venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

`--host 127.0.0.1` ist Absicht: Der Dienst lauscht nur lokal, aus dem
Internet ist er nicht erreichbar.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now hadag-web
systemctl status hadag-web --no-pager
```

Bei `status=203/EXEC` oder `Permission denied` greift wieder SELinux:

```bash
sudo restorecon -Rv /opt/hadag
sudo systemctl restart hadag-web
```

---

## Schritt 6: Seite ansehen

Auf deinem eigenen Rechner einen Tunnel öffnen:

```bash
ssh -L 8000:127.0.0.1:8000 hadag@<vps>
```

Das Terminal offen lassen und im Browser `http://localhost:8000` aufrufen.
Beim Schließen des Terminals endet der Tunnel.

---

## Schritt 7: Nächtliche Neuberechnung

Die Statistik wird nicht bei jedem Seitenaufruf gerechnet, sondern einmal
täglich. Als Benutzer `hadag`:

```bash
crontab -e
```

```
20 3 * * * cd /opt/hadag/web && /opt/hadag/venv/bin/python auswertung.py --tracker-db /opt/hadag/hadag_ais.sqlite --gtfs-dir /opt/hadag/gtfs --stop-id <deine-stop-ids> --tage 40 >> /opt/hadag/web/auswertung.log 2>&1
```

Um 3:20 Uhr, also nach der Datensicherung um 3:00 Uhr. Kontrolle:

```bash
tail -20 /opt/hadag/web/auswertung.log
```

Die Live-Anzeige braucht das nicht — sie liest bei jedem Aufruf direkt
die letzten Minuten aus der Tracker-Datenbank.

**Bei jedem Fahrplanwechsel** musst du den GTFS-Datensatz neu holen,
`gtfs_faehre_filter.py` erneut laufen lassen und danach `auswertung.py`
einmal von Hand starten. Sonst rechnet die Seite gegen einen veralteten
Soll-Fahrplan und meldet Ausfälle, die keine sind.

Kontrolle: `gtfs_faehre_filter.py` gibt am Ende die Gültigkeit der
Fähr-Services und die Soll-Fahrten je Linie für heute aus (anderer Tag:
`python3 gtfs_faehre_filter.py 20261216`). Zeigen 62/64 dort 0 Fahrten,
ist der Datensatz veraltet. Linie 68 fehlt im HVV-GTFS; ihr Fahrplan steht
in `fahrplan_68_erzeugen.py` und muss ebenfalls je Aushang ergänzt werden.

---

## Schritt 8: Später ins öffentliche Netz

Wenn die Zahlen belastbar sind und du die Seite teilen willst:

1. **Reverse Proxy mit TLS.** `dnf install -y nginx certbot python3-certbot-nginx`,
   nginx auf `proxy_pass http://127.0.0.1:8000;` konfigurieren, dann
   `certbot --nginx`. Das braucht eine Domain — über eine nackte IP gibt es
   kein Zertifikat.
2. **Firewall.** In `firewalld` die Dienste `http` und `https` freigeben,
   und im IONOS Cloud Panel unter „Netzwerk → Firewall-Richtlinien" die
   Ports 80 und 443 öffnen.
3. **Am Dienst nichts ändern.** Er bleibt auf `127.0.0.1` — nur nginx
   spricht mit ihm.
4. **Impressum und Datenschutzhinweis.** Eine öffentlich zugängliche Seite
   in Deutschland braucht beides. Dass du hier keine personenbezogenen
   Daten verarbeitest, entbindet nicht von der Anbieterkennzeichnung.
5. **Methode sichtbar lassen.** Der Abschnitt „Wie diese Zahlen entstehen"
   gehört auf die Seite. Wer Ausfallzahlen über einen Verkehrsbetrieb
   veröffentlicht, sollte offenlegen, wie sie zustande kommen — das ist
   auch der beste Schutz gegen den Vorwurf, die Zahlen seien
   zurechtgebogen.

---

## Prüfen, ob die Logik stimmt

`testdaten.py` erzeugt eine künstliche Datenbank mit bekannten Ausfällen
und einer Stunde ohne Empfang. Damit lässt sich jederzeit nachvollziehen,
dass die Auswertung beides richtig auseinanderhält:

```bash
cd /opt/hadag/web
/opt/hadag/venv/bin/python testdaten.py
/opt/hadag/venv/bin/python auswertung.py \
    --tracker-db test_tracker.sqlite --app-db test_app.sqlite \
    --gtfs-dir test_gtfs --stop-id FI1 --tage 32
```

Erwartet werden genau zwei Ausfälle auf Linie 64 und drei Fahrten mit
Status „unbekannt" in der stillen Stunde. Danach aufräumen:

```bash
rm -rf test_tracker.sqlite test_app.sqlite test_gtfs
```

---

## Wichtige Pfade und Befehle

| Was | Befehl |
|---|---|
| Läuft die Website? | `systemctl status hadag-web` |
| Protokoll | `journalctl -u hadag-web -n 50` |
| Neu starten | `sudo systemctl restart hadag-web` |
| Auswertung von Hand | `cd /opt/hadag/web && /opt/hadag/venv/bin/python auswertung.py …` |
| Protokoll der Auswertung | `tail -20 /opt/hadag/web/auswertung.log` |
| Statistik-Datenbank | `/opt/hadag/web/faehrinfo.sqlite` |
| Tunnel von zuhause | `ssh -L 8000:127.0.0.1:8000 hadag@<vps>` |

---

## Einstellschrauben

Alle Schwellenwerte stehen oben in `faehrinfo.py`:

| Wert | Bedeutung | Voreinstellung |
|---|---|---|
| `RADIUS_M` | Geofence um einen Anleger | 200 m |
| `STOPP_KN` | darunter gilt ein Schiff als liegend | 2,0 kn |
| `FRUEH_MIN` / `SPAET_MIN` | Toleranzfenster um die Planzeit | −5 / +20 min |
| `EMPFANG_ANTEIL` | Mindest-Empfangsdichte gegenüber dem Median derselben Tagesstunde | 25 % |
| `MAX_FAHRZEIT_MIN` | längere Lücke gilt nicht mehr als eine Fahrt | 45 min |

Besonders `SPAET_MIN` ist eine inhaltliche Entscheidung: Eine Fahrt, die
25 Minuten zu spät kommt, zählt bei dieser Einstellung als ausgefallen.
Das ist vertretbar — bei einem Halbstundentakt ist die Fahrt dann faktisch
die nächste. Wenn du im Ausschuss aber über Verspätungen statt Ausfälle
sprechen willst, ist das der Wert, den du zuerst erklären musst.
