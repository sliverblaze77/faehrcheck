# =============================================================================
# 03_auswertung_csv.R — Ergebnisse der Methode lesen und Quoten nachrechnen
# =============================================================================
# Zwei gleichwertige Quellen:
#
# 1. Tages-CSVs aus ausfaelle_leerfahrten.py (Ordner auswertung/, ";", UTF-8)
#      abgleich_<datum>.csv   jede Soll-Fahrt
#        linie, trip_id, soll_ab (ISO, Ortszeit), von, nach, fahrtziel,
#        status (gefahren | zu_frueh | ausgefallen | unbekannt),
#        ist_ab, schiff, bewertung
#      ausfaelle_<datum>.csv  nicht wiedergefundene Soll-Fahrten mit Belegen
#        (ais_meldungen_im_fenster, meldungen_im_korridor)
#
# 2. faehrinfo.sqlite (Website-Datenbank), daraus rechnet faehrcheck.de:
#      abgleich      wie oben, plus soll_min (Soll-Fahrzeit in Minuten)
#      tag_laufzeit  Tracker-Laufzeit je Tag, Spalte auswertbar
#      quoten        die veröffentlichten Quoten mit Intervall
#      verlauf       Ausfallquote je Kalenderwoche
#
# quoten_nachrechnen() rechnet die veröffentlichten Quoten aus abgleich und
# tag_laufzeit neu und stellt sie neben die Werte der Website.

source("R/00_setup.R")

lies_tagesdateien <- function(muster, ordner = PFAD$auswertung) {
  dateien <- list.files(ordner, pattern = paste0("^", muster, "_\\d{4}-\\d{2}-\\d{2}\\.csv$"),
                        full.names = TRUE)
  if (!length(dateien)) stop("Keine Dateien ", muster, "_*.csv in ", ordner)
  purrr::map_dfr(dateien, function(p) {
    read_delim(p, delim = ";", col_types = cols(.default = col_character()),
               locale = locale(encoding = "UTF-8")) |>
      mutate(datum = as.Date(sub(".*_(\\d{4}-\\d{2}-\\d{2})\\.csv$", "\\1", p)))
  })
}

#' Abgleich aus den Tages-CSVs
lade_abgleich_csv <- function() {
  lies_tagesdateien("abgleich") |>
    mutate(soll_ab = iso_lokal(soll_ab),
           ist_ab = iso_lokal(na_if(ist_ab, "")),
           wochentag = wochentag(datum),
           stunde = as.integer(format(soll_ab, "%H")))
}

#' Abgleich aus der Website-Datenbank (mit soll_min und auswertbar)
lade_abgleich_db <- function(db = PFAD$web_db) {
  con <- dbConnect(RSQLite::SQLite(), db, flags = RSQLite::SQLITE_RO)
  on.exit(dbDisconnect(con))
  abgl <- dbGetQuery(con, "SELECT * FROM abgleich")
  tage <- dbGetQuery(con, "SELECT datum, laufzeit, auswertbar FROM tag_laufzeit")
  abgl |>
    left_join(tage, by = "datum") |>
    mutate(auswertbar = coalesce(auswertbar == 1, FALSE),
           soll_ab = iso_lokal(soll_zeit),
           stunde = as.integer(format(soll_ab, "%H")),
           wochentag = wochentag(datum))
}

#' Einordnung jeder Fahrt wie web/quoten_berechnen.py (lade_abgleich):
#' Ausfall = Bewertung beginnt mit „Ausfall“, unklar = beginnt mit „unklar“,
#' „Fahrt liegt in der Zukunft“ fällt heraus.
einordnen <- function(abgl) {
  abgl |>
    filter(is.na(bewertung) | !grepl("Zukunft", bewertung)) |>
    mutate(ausfall = if_else(is.na(bewertung), status == "ausgefallen",
                             startsWith(bewertung, "Ausfall")),
           unklar = if_else(is.na(bewertung), status == "unbekannt",
                            startsWith(bewertung, "unklar")),
           zu_frueh = status == "zu_frueh")
}

#' Tageswerte je Linie: Soll, Ausfälle, unklar, zu früh
tageswerte <- function(abgl, linien = LINIEN_AUSFALL) {
  abgl |>
    filter(linie %in% linien) |>
    einordnen() |>
    group_by(linie, datum) |>
    summarise(soll = n(), ausfall = sum(ausfall), unklar = sum(unklar),
              zu_frueh = sum(zu_frueh), .groups = "drop")
}

#' 95-%-Intervall über Tage: Tage mit Zurücklegen ziehen (so viele wie Tage),
#' Quote = Summe Zähler / Summe Nenner, BOOT-mal; Quantile 2,5 % und 97,5 %
#' (Typ 7). Python nutzt einen anderen Zufallsgenerator — die Grenzen weichen
#' deshalb in der Nachkommastelle ab, der Punktwert nicht.
tages_bootstrap <- function(zaehler, nenner, boot = BOOT, seed = SEED) {
  set.seed(seed)
  k <- length(zaehler)
  q <- replicate(boot, {
    i <- sample.int(k, k, replace = TRUE)
    100 * sum(zaehler[i]) / sum(nenner[i])
  })
  unname(quantile(q, c(0.025, 0.975), type = 7))
}

#' Quoten je Linie über auswertbare Tage, mit Intervall und Spanne
#' (Spanne = wenn alle unklaren Fahrten Ausfälle wären).
quoten <- function(tw, min_tage = MIN_TAGE) {
  # summarise rechnet der Reihe nach: Ergebnisspalten dürfen die Tageswerte
  # nicht überschreiben, bevor alle Kennzahlen gerechnet sind.
  tw |>
    group_by(linie) |>
    summarise(
      ki = list(if (n() >= min_tage) tages_bootstrap(ausfall, soll) else c(NA, NA)),
      q_ausfall = 100 * sum(ausfall) / sum(soll),
      q_spanne = 100 * sum(ausfall + unklar) / sum(soll),
      q_zu_frueh = 100 * sum(zu_frueh) / sum(soll),
      tage = n(), soll = sum(soll),
      .groups = "drop") |>
    transmute(linie, tage, soll, ausfall = q_ausfall,
              ausfall_ki_u = vapply(ki, `[`, numeric(1), 1),
              ausfall_ki_o = vapply(ki, `[`, numeric(1), 2),
              spanne_unklar = q_spanne, zu_frueh = q_zu_frueh) |>
    mutate(across(c(ausfall, ausfall_ki_u, ausfall_ki_o, spanne_unklar, zu_frueh),
                  ~ if_else(tage >= min_tage, .x, NA_real_)))
}

#' Veröffentlichte Quoten aus faehrinfo.sqlite neben die eigene Rechnung
#' stellen. zeitraum = "gesamt" oder "fenster" (letzte FENSTER_TAGE Tage).
quoten_nachrechnen <- function(db = PFAD$web_db, zeitraum = "gesamt") {
  abgl <- lade_abgleich_db(db)
  letzter <- max(as.Date(abgl$datum))
  von <- if (zeitraum == "fenster") letzter - FENSTER_TAGE + 1 else min(as.Date(abgl$datum))
  tw <- abgl |>
    filter(auswertbar, as.Date(datum) >= von) |>
    tageswerte()
  r <- quoten(tw)

  con <- dbConnect(RSQLite::SQLite(), db, flags = RSQLite::SQLITE_RO)
  on.exit(dbDisconnect(con))
  web <- dbGetQuery(con, "SELECT kennzahl, linie, wert, ki_unten, ki_oben, spanne_unklar
                          FROM quoten WHERE zeitraum = ? AND kennzahl IN ('ausfall','zu_frueh')",
                    params = list(zeitraum)) |>
    pivot_wider(names_from = kennzahl, values_from = c(wert, ki_unten, ki_oben, spanne_unklar)) |>
    select(linie, web_ausfall = wert_ausfall, web_ki_u = ki_unten_ausfall,
           web_ki_o = ki_oben_ausfall, web_spanne = spanne_unklar_ausfall,
           any_of(c(web_zu_frueh = "wert_zu_frueh")))
  r |> left_join(web, by = "linie")
}

#' Wochenverlauf wie die Website (Tabelle verlauf): ISO-Woche, mindestens
#' MIN_TAGE_WOCHE auswertbare Tage.
wochenverlauf <- function(tw) {
  tw |>
    mutate(woche = format(as.Date(datum), "%G-W%V")) |>
    group_by(linie, woche) |>
    summarise(ki = list(if (n() >= MIN_TAGE_WOCHE) tages_bootstrap(ausfall, soll)
                        else c(NA_real_, NA_real_)),
              wert = if (n() >= MIN_TAGE_WOCHE) 100 * sum(ausfall) / sum(soll) else NA_real_,
              tage = n(), .groups = "drop") |>
    transmute(linie, woche, tage, wert,
              ki_u = vapply(ki, `[`, numeric(1), 1),
              ki_o = vapply(ki, `[`, numeric(1), 2))
}

#' Einsatz der Schiffe je Linie, gewichtet mit der Soll-Fahrzeit (soll_min):
#' gefahrene und zu früh abgelegte Fahrplanfahrten. Grundlage von
#' Netzdiagramm und Rangliste der Einsatzzeiten.
einsatz_je_schiff <- function(abgl_db, von = NULL, bis = NULL) {
  df <- abgl_db |> filter(status %in% c("gefahren", "zu_frueh"), !is.na(schiff))
  if (!is.null(von)) df <- df |> filter(datum >= von)
  if (!is.null(bis)) df <- df |> filter(datum <= bis)
  df |>
    filter(!schiff %in% SCHIFFE_AUSSER_BETRACHT) |>
    group_by(schiff, linie) |>
    summarise(minuten = sum(soll_min, na.rm = TRUE), fahrten = n(),
              tage = n_distinct(datum), .groups = "drop") |>
    group_by(schiff) |>
    mutate(anteil_schiff = minuten / sum(minuten)) |>
    group_by(linie) |>
    mutate(anteil_linie = minuten / sum(minuten)) |>
    ungroup()
}
