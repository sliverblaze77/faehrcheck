# =============================================================================
# 02_halte_erkennen.R — Geofence-Zuordnung und Halte (wie in Python)
# =============================================================================
# R-Nachbau der ersten Schritte aus ausfaelle_leerfahrten.py, zum Prüfen und
# für eigene Fragen (Liegezeiten, Fahrzeiten, Umläufe):
#   locate()            -> anleger_zuordnen()
#   calls_for_ship()    -> halte_bilden()
#   merge_doppelhalte() -> doppelhalte_zusammenfassen()
#   quert_elbe()        -> Spalte quert_elbe in halte_folgen()
#
# NICHT nachgebaut sind der Soll/Ist-Abgleich (Zeitfenster −2/+10 min,
# Zeitbilanz für nicht empfangene Zwischenhalte, Liegeplatz-Regel) und die
# Bewertung belastbar/unklar. Dafür die Tages-CSVs der Python-Methode nehmen
# (03_auswertung_csv.R) — so zeigen R und faehrcheck.de dieselben Zahlen.

source("R/01_ais_laden.R")

anleger <- read_csv(PFAD$anleger, show_col_types = FALSE)

haversine_m <- function(lat1, lon1, lat2, lon2) {
  rad <- pi / 180
  dlat <- (lat2 - lat1) * rad
  dlon <- (lon2 - lon1) * rad
  a <- sin(dlat / 2)^2 + cos(lat1 * rad) * cos(lat2 * rad) * sin(dlon / 2)^2
  2 * 6371000 * asin(sqrt(pmin(1, a)))
}

#' Jede Meldung dem nächstgelegenen Anleger/Liegeplatz innerhalb radius_m
#' zuordnen (sonst NA = freie Strecke). Läuft über die Orte, nicht über eine
#' N×Orte-Matrix.
anleger_zuordnen <- function(pos, radius_m = 200) {
  best_d <- rep(radius_m, nrow(pos))
  best_i <- rep(NA_integer_, nrow(pos))
  for (i in seq_len(nrow(anleger))) {
    d <- haversine_m(pos$lat, pos$lon, anleger$lat[i], anleger$lon[i])
    besser <- d < best_d
    best_d[besser] <- d[besser]
    best_i[besser] <- i
  }
  pos$ort <- anleger$kanonisch[best_i]          # Landungsbrücken 1–3 -> eins
  pos$ist_liegeplatz <- anleger$typ[best_i] == "liegeplatz"
  pos$abstand_m <- ifelse(is.na(best_i), NA_real_, best_d)
  pos
}

#' Aufeinanderfolgende Meldungen eines Schiffs am selben Ort zu einem Halt
#' zusammenfassen. Eine Meldung auf freier Strecke trennt zwei Halte.
halte_bilden <- function(pos_z) {
  pos_z |>
    group_by(ship_name) |>
    arrange(ts_lokal, .by_group = TRUE) |>
    mutate(schluessel = coalesce(ort, ""),
           lauf = cumsum(schluessel != lag(schluessel, default = "\u0001"))) |>
    filter(!is.na(ort)) |>
    group_by(ship_name, lauf) |>
    summarise(ort = first(ort), ist_liegeplatz = first(ist_liegeplatz),
              ankunft = min(ts_lokal), abfahrt = max(ts_lokal),
              meldungen = n(), min_sog = min(sog), .groups = "drop") |>
    select(-lauf)
}

#' In Finkenwerder pendeln Schiffe zwischen Park- und Anlegeposition; ein
#' Aufenthalt erscheint dann als zwei Halte. Gleicher Ort, Lücke <= 12 min
#' -> zusammenfassen.
doppelhalte_zusammenfassen <- function(halte, max_luecke_min = 12) {
  halte |>
    group_by(ship_name) |>
    arrange(ankunft, .by_group = TRUE) |>
    mutate(neu = is.na(lag(ort)) | ort != lag(ort) |
             as.numeric(difftime(ankunft, lag(abfahrt), units = "mins")) > max_luecke_min,
           gruppe = cumsum(neu)) |>
    group_by(ship_name, gruppe) |>
    summarise(ort = first(ort), ist_liegeplatz = first(ist_liegeplatz),
              ankunft = min(ankunft), abfahrt = max(abfahrt),
              meldungen = sum(meldungen), min_sog = min(min_sog), .groups = "drop") |>
    select(-gruppe)
}

#' Fahrtabschnitte zwischen zwei aufeinanderfolgenden Halten mit Fahrzeit,
#' Geschwindigkeit und Uferwechsel. Lücken > 60 min und Sprünge > 18 kn sind
#' keine beobachteten Fahrten (wie in Python).
halte_folgen <- function(halte, max_luecke_min = 60, max_knoten = 18) {
  ufer <- anleger |> distinct(kanonisch, ufer, finkenwerder_seite)
  koord <- anleger |> group_by(kanonisch) |>
    summarise(lat = mean(lat), lon = mean(lon), .groups = "drop")
  halte |>
    group_by(ship_name) |>
    arrange(ankunft, .by_group = TRUE) |>
    transmute(ship_name, von = ort, nach = lead(ort),
              ab = abfahrt, an = lead(ankunft),
              von_liegeplatz = ist_liegeplatz, nach_liegeplatz = lead(ist_liegeplatz)) |>
    ungroup() |>
    filter(!is.na(nach)) |>
    mutate(minuten = as.numeric(difftime(an, ab, units = "mins"))) |>
    left_join(koord, by = c("von" = "kanonisch")) |>
    left_join(koord, by = c("nach" = "kanonisch"), suffix = c("_von", "_nach")) |>
    mutate(knoten = haversine_m(lat_von, lon_von, lat_nach, lon_nach) / 1852 /
             (minuten / 60)) |>
    filter(minuten > 0, minuten <= max_luecke_min, knoten <= max_knoten) |>
    left_join(ufer |> select(kanonisch, ufer_von = ufer), by = c("von" = "kanonisch")) |>
    left_join(ufer |> select(kanonisch, ufer_nach = ufer), by = c("nach" = "kanonisch")) |>
    mutate(quert_elbe = !is.na(ufer_von) & !is.na(ufer_nach) & ufer_von != ufer_nach) |>
    select(ship_name, von, nach, ab, an, minuten, knoten, quert_elbe,
           von_liegeplatz, nach_liegeplatz)
}
