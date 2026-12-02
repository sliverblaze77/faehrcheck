# VPS auf das GitHub-Repository umstellen

Ziel: `/opt/hadag` wird selbst zum Git-Arbeitsverzeichnis. Datenbanken,
`venv/`, `auswertung/`, `gtfs/` und Sicherungen bleiben, wo sie sind — Git
überschreibt nur die Dateien, die im Repository stehen. Der Tracker läuft
während der Umstellung weiter (`hadag_ais_tracker.py` ist unverändert).

Dauer: etwa 15 Minuten Arbeit, dazu die Neuberechnung (bis zu einer Stunde,
läuft im Hintergrund). **Nicht zwischen 3:00 und 4:00 Uhr** — dann läuft der
nächtliche Cron-Job.

Was danach live ist: alle Commits bis „zu früh abgelegt“, also Stufe 1
(Quoten), Stufe 2 und Stufe 3 (Fenster −2/+10 min, Dockland und Fischmarkt
auslassbar, keine Leerfahrten, eigene Kategorie „zu früh abgelegt“) und die
neuen Bereiche der Seite.

---

## 0. Anmelden

```bash
ssh hadag@<vps>
cd /opt/hadag
```

## 1. Sicherung

```bash
S=$(date +%F)
mkdir -p ~/sicherung-git-$S
# Code und Seite, wie sie gerade laufen
tar czf ~/sicherung-git-$S/code.tgz --exclude='*.sqlite*' --exclude=venv \
    --exclude='auswertung*' --exclude=gtfs --exclude='*.log' -C /opt/hadag .
# Website-Datenbank (wird bei der Neuberechnung überschrieben)
cp -p web/faehrinfo.sqlite ~/sicherung-git-$S/
# Cron-Einträge
crontab -l > ~/sicherung-git-$S/crontab.txt
ls -lh ~/sicherung-git-$S
```

Die Tracker-Datenbank `hadag_ais.sqlite` wird nicht angefasst und muss
nicht gesichert werden (der nächtliche `backup_hadag.sh` gilt weiter).

## 2. Repository einbinden, ohne etwas zu verändern

```bash
git init -b main
git remote add origin https://github.com/sliverblaze77/faehrcheck.git
git fetch origin
git reset origin/main          # nur der Git-Index, die Dateien bleiben wie sie sind
git branch --set-upstream-to=origin/main main   # damit später ein einfaches „git pull“ geht
git status --short
```

`git status` zeigt jetzt, was sich beim Einspielen ändern würde:

* `M` (geändert): erwartet sind `ausfaelle_leerfahrten.py`, `pendel_68.py`,
  `zusammenfassung.py`, `web/app.py`, `web/faehrinfo.py`,
  `web/importiere_auswertung.py`, `web/nacht_auswertung.sh`,
  `web/static/index.html`, `web/EINRICHTUNG.md` (nur Platzhalter statt
  Server-Adresse).
* `D` (fehlt auf dem Server, kommt neu): `web/flotte.py`,
  `web/quoten_berechnen.py`, `vergleich_stufe2.py`, `README.md`, `docs/…`,
  `.gitignore`.
* `??` (nicht im Repository): Sicherungen, alte Skripte, Textausgaben.
  Diese bleiben unverändert liegen.

**Taucht etwas anderes als `M` auf, das nicht in der Liste steht** (etwa
`fahrplan_68.csv` oder `hadag_ais_tracker.py`), vor dem nächsten Schritt
ansehen:

```bash
git diff -- fahrplan_68.csv | head -40
```

## 3. Einspielen

```bash
git reset --hard origin/main     # überschreibt nur Dateien aus dem Repository
chmod +x web/nacht_auswertung.sh
./venv/bin/python -m py_compile *.py web/*.py && echo "Syntax ok"
git status --short | grep -v '^??' || echo "sauber"
```

Die laufende Website ist davon noch nicht betroffen — sie hat die alten
Module geladen, bis sie neu gestartet wird.

## 3a. Impressum und Datenschutz

Die Angaben zum Betreiber stehen nicht im öffentlichen Repository, sondern
nur auf dem Server in `web/betreiber.json`:

```bash
cp web/betreiber.example.json web/betreiber.json
nano web/betreiber.json      # name, strasse, plz_ort, email, ggf. telefon, log_tage
```

Die Datenschutzerklärung behauptet Folgendes — bitte prüfen, sonst den Text
in `web/vorlagen/datenschutz.html` anpassen:

```bash
# Wie lange hebt nginx die Zugriffsprotokolle auf? (Wert für log_tage)
grep -E 'rotate|daily|weekly' /etc/logrotate.d/nginx
# Leitet http auf https um?
curl -sI http://faehrcheck.de | head -3
```

* **log_tage** = `rotate`-Wert × Intervall (z. B. `daily` + `rotate 14` = 14).
* **Auftragsverarbeitung mit IONOS:** im IONOS Cloud Panel unter
  „Verträge/Datenschutz“ den AV-Vertrag abschließen (kostenlos), falls noch
  nicht geschehen.
* **Rechenzentrum:** Das Cloud Panel nennt „Europa“; so steht es in der
  Datenschutzerklärung. Ändert sich der Standort, den Satz in
  `web/vorlagen/datenschutz.html` anpassen.

## 4. Neu rechnen (Hintergrund)

Der ganze Zeitraum mit der neuen Methode, damit sich alte und neue
Bewertungen in den Quoten nicht mischen:

```bash
nohup nice web/nacht_auswertung.sh 2026-09-03 $(date -d yesterday +%F) \
    > ~/neuberechnung-$S.log 2>&1 &
tail -f ~/neuberechnung-$S.log    # Strg+C beendet nur die Anzeige
```

Fertig ist der Lauf, wenn am Ende die Quotentabelle von
`quoten_berechnen.py` steht (Zeilen `ausfall`, `zu_frueh` je Linie). Tage mit
`FEHLER` in `auswertung/ausgabe_<datum>.txt` ansehen.

Kurz prüfen:

```bash
sqlite3 web/faehrinfo.sqlite "SELECT status, COUNT(*) FROM abgleich GROUP BY status"
sqlite3 web/faehrinfo.sqlite "SELECT kennzahl, linie, zeitraum, ROUND(wert,1) FROM quoten
    WHERE linie IN ('62','64') AND kennzahl IN ('ausfall','zu_frueh') ORDER BY 1,2,3"
sqlite3 web/faehrinfo.sqlite "SELECT COUNT(*) FROM verlauf"
```

Erwartet: Status `gefahren`, `zu_frueh`, `ausgefallen`, `unbekannt`;
Quoten für 62 und 64; der Verlauf hat Zeilen.

## 5. Website neu starten

```bash
sudo systemctl restart hadag-web
sleep 3
for e in live flotte statistik verlauf rangliste heatmap linieneinsatz ../impressum ../datenschutz; do
    printf "%-15s " $e
    curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/api/$e
done
curl -s http://127.0.0.1:8000/api/statistik | grep -c '"ausgefallen"' || true
```

Erwartet: überall `200`, und die letzte Zeile `0` (keine absoluten
Ausfallzahlen mehr). Im Impressum darf kein rot markierter Platzhalter
„… fehlt in betreiber.json“ stehen. Dann https://faehrcheck.de im Browser ansehen —
auch auf dem Handy.

## 6. Zurück, falls etwas nicht stimmt

```bash
cd /opt/hadag
tar xzf ~/sicherung-git-$S/code.tgz -C /opt/hadag
cp -p ~/sicherung-git-$S/faehrinfo.sqlite web/
sudo systemctl restart hadag-web
```

Das Git-Verzeichnis `.git` kann liegen bleiben; es stört den alten Stand
nicht.

---

## Künftige Updates

```bash
cd /opt/hadag
git pull
sudo systemctl restart hadag-web
```

Meldet `git pull` „There is no tracking information for the current
branch“ (Server, die vor dem 02.12.2026 abends nach dieser Anleitung
umgestellt wurden), einmalig:

```bash
git branch --set-upstream-to=origin/main main
```

`git pull` als Benutzer `hadag` ausführen, nicht mit `sudo` — sonst meldet
Git „dubious ownership“.

Ändert ein Update die Auswertungsmethode (`ausfaelle_leerfahrten.py`,
`web/quoten_berechnen.py`), danach Schritt 4 wiederholen. Ändert es
`hadag_ais_tracker.py`, zusätzlich den Tracker-Dienst neu starten.

Auf dem Server nichts direkt bearbeiten: Änderungen im Repository machen,
pushen, dann `git pull`. Sonst verweigert `git pull` beim nächsten Mal das
Überschreiben.
