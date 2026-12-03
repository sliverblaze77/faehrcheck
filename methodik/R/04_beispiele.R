# =============================================================================
# 04_beispiele.R — Nachrechnen und eigene Auswertungen (abschnittsweise)
# =============================================================================
# Voraussetzung: hole_daten.sh hat daten/vps/ befüllt (oder HADAG_DATEN zeigt
# auf einen Ordner mit denselben Dateien).

source("R/01_ais_laden.R")
source("R/02_halte_erkennen.R")
source("R/03_auswertung_csv.R")

# --- A. Datenlage prüfen ------------------------------------------------------
uebersicht_schiffe()

pos <- lade_positionen("2026-10-16", "2026-10-17", puffer_h = 3)
empfangsdichte(pos) |>
  ggplot(aes(stunde, meldungen)) + geom_col() + facet_wrap(~datum) +
  labs(title = "AIS-Meldungen je Stunde (Empfangsdichte)",
       x = "Stunde (Ortszeit)", y = NULL)

# Tracker-Laufzeit eines Tages, wie quoten_berechnen.py sie rechnet
laufzeit_tag("2026-10-16")

# --- B. Halte und Fahrtabschnitte eines Tages ---------------------------------
halte <- pos |> anleger_zuordnen() |> halte_bilden() |> doppelhalte_zusammenfassen()
folgen <- halte_folgen(halte)
folgen |> count(von, nach, sort = TRUE)

# Umlauf eines Schiffs am Morgen (vgl. Prüffall 1: 64 mit nur einem Schiff)
halte |>
  filter(ship_name == "Reeperbahn",
         ankunft >= as.POSIXct("2026-10-16 06:30", tz = TZ_LOKAL),
         ankunft <= as.POSIXct("2026-10-16 08:00", tz = TZ_LOKAL))

# --- C. Quoten nachrechnen (= faehrcheck.de) ----------------------------------
# Punktwerte müssen exakt übereinstimmen; die Intervallgrenzen weichen durch
# den anderen Zufallsgenerator nur in der Nachkommastelle ab.
quoten_nachrechnen(zeitraum = "gesamt")
quoten_nachrechnen(zeitraum = "fenster")

abgl <- lade_abgleich_db()
tw <- abgl |> filter(auswertbar) |> tageswerte()

# Quote je Tag (Linie = belastbar, Strich bis einschließlich unklar)
tw |>
  mutate(q = ausfall / soll, q_max = (ausfall + unklar) / soll, datum = as.Date(datum)) |>
  ggplot(aes(datum, q, colour = linie, linetype = linie)) +
  geom_linerange(aes(ymin = q, ymax = q_max), alpha = .4) +
  geom_line() + scale_y_continuous(labels = scales::percent) +
  labs(title = "Ausfallquote je auswertbarem Tag", x = NULL, y = NULL,
       colour = "Linie", linetype = "Linie")

# --- D. Wochenverlauf (= Abschnitt „Verlauf“ der Seite) ------------------------
wv <- wochenverlauf(tw)
wv
wv |>
  filter(!is.na(wert)) |>
  ggplot(aes(woche, wert, group = linie, colour = linie, linetype = linie)) +
  geom_ribbon(aes(ymin = ki_u, ymax = ki_o, fill = linie), alpha = .15, colour = NA) +
  geom_line() + geom_point() +
  labs(title = "Ausfallquote je Kalenderwoche mit 95-%-Intervall",
       x = NULL, y = "%", colour = "Linie", linetype = "Linie", fill = "Linie")

# --- E. Heatmap Wochentag × Stunde (= Seite: Quote, keine Anzahlen) -----------
abgl |>
  filter(auswertbar, linie %in% LINIEN_AUSFALL) |>
  einordnen() |>
  group_by(linie, wochentag, stunde) |>
  summarise(soll = n(), quote = if (n() >= MIN_SOLL_ZELLE) 100 * mean(ausfall) else NA_real_,
            .groups = "drop") |>
  ggplot(aes(stunde, wochentag, fill = quote)) + geom_tile() +
  facet_wrap(~linie, ncol = 1) +
  scale_fill_gradient(low = "#f4f1ec", high = "#8a2f1d", na.value = "grey90") +
  labs(title = "Ausfallquote nach Wochentag und Stunde",
       subtitle = paste("grau: weniger als", MIN_SOLL_ZELLE, "Soll-Fahrten"),
       x = "Stunde (Ortszeit)", y = NULL, fill = "%")

# --- F. Einsatz der Schiffe (Fahrzeit-gewichtet) ------------------------------
einsatz <- einsatz_je_schiff(abgl)
einsatz |>
  group_by(schiff) |>
  summarise(stunden = sum(minuten) / 60, tage = max(tage), .groups = "drop") |>
  arrange(desc(stunden))          # = Rangliste der Einsatzzeiten

einsatz |>
  ggplot(aes(linie, anteil_schiff)) + geom_col() + facet_wrap(~schiff) +
  scale_y_continuous(labels = scales::percent) +
  labs(title = "Anteil der Fahrzeit je Linie und Schiff", x = "Linie", y = NULL)
