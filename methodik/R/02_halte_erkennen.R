# =============================================================================
# 02_halte_erkennen.R — Geofence-Zuordnung und Halte (wie in Python)
# =============================================================================
# R-Nachbau der ersten Schritte aus ausfaelle_leerfahrten.py, zum Prüfen und
# für eigene Fragen (Liegezeiten, Fahrzeiten, Umläufe):
#   locate()            -> anleger_zuordnen()
#   calls_for_ship()    -> halte_bilden()   (mit Stufe 4: langsame Meldungen,
#                                            Durchfahrten)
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

# Stufe 4 (wie LANGSAM_KN, DICHT_S, ZUEGIG_KN in Python)
LANGSAM_KN <- 3
DICHT_S <- 45
ZUEGIG_KN <- 8
VMAX_KN <- 14                  # Abfahrt nach Meldungslücke zurückrechnen
ABFAHRT_LUECKE_MAX_MIN <- 20
ABFAHRT_NAH_M <- 1500
ABFAHRT_FAHRT_KN <- 5

#' Aufeinanderfolgende Meldungen eines Schiffs am selben Ort zu einem Halt
#' zusammenfassen. Eine Meldung auf freier Strecke trennt zwei Halte.
#'
#' Stufe 4 (stufe4 = TRUE): Ankunft/Abfahrt = erste/letzte langsame Meldung
#' (< 3 kn, auch gemittelt zur Nachbarmeldung im selben Halt); ohne langsame
#' Meldung die erste/letzte Meldung. Ohne langsame Meldung und lückenlos
#' beobachtet (alle Abstände von der Meldung davor bis zur Meldung danach
#' <= 45 s) ist es eine Durchfahrt und kein Halt; ebenso, wenn jede Meldung
#' und jede Strecke von der Meldung davor bis zur Meldung danach mindestens
#' 8 kn schnell war (zügig, auch über eine Meldungslücke). Folgt auf die
#' letzte Meldung eine Lücke von 45 s bis 20 min und ist das Schiff bei der
#' nächsten Meldung höchstens 1500 m entfernt und mit mindestens 5 kn
#' unterwegs, ist abfahrt_fahrplan der spätestmögliche Ablegezeitpunkt
#' (nächste Meldung − Strecke / 14 kn); abfahrt bleibt die letzte beobachtete
#' Meldung und geht in die Fahrtabschnitte ein. stufe4 = FALSE: wie bis
#' Stufe 3 (python ... --halte-alt); referenz/anleger.csv enthält aber schon
#' die Stufe-4-Koordinate von Neumühlen/Övelgönne.
halte_bilden <- function(pos_z, stufe4 = TRUE) {
  halte <- pos_z |>
    group_by(ship_name) |>
    arrange(ts_lokal, .by_group = TRUE) |>
    mutate(schluessel = coalesce(ort, ""),
           lauf = cumsum(schluessel != lag(schluessel, default = "\u0001")),
           dt_vor = as.numeric(difftime(ts_lokal, lag(ts_lokal), units = "secs")),
           dt_nach = as.numeric(difftime(lead(ts_lokal), ts_lokal, units = "secs")),
           v_paar_kn = if_else(dt_nach > 0, haversine_m(lat, lon, lead(lat), lead(lon)) /
                                 dt_nach / 0.514444, NA_real_),
           v_vor_kn = lag(v_paar_kn),
           d_nach_m = haversine_m(lat, lon, lead(lat), lead(lon)),
           sog_nach = lead(sog),
           paar_langsam = coalesce(lead(lauf) == lauf & dt_nach > 0 &
                                     v_paar_kn < LANGSAM_KN, FALSE),
           langsam = coalesce(sog, 0) < LANGSAM_KN | paar_langsam |
             coalesce(lag(paar_langsam), FALSE)) |>
    filter(!is.na(ort)) |>
    group_by(ship_name, lauf) |>
    summarise(ort = first(ort), ist_liegeplatz = first(ist_liegeplatz),
              ankunft_kreis = min(ts_lokal), abfahrt_kreis = max(ts_lokal),
              ankunft_langsam = ts_lokal[langsam][1],
              abfahrt_langsam = rev(ts_lokal[langsam])[1],
              dicht = all(coalesce(dt_vor <= DICHT_S, FALSE)) &
                coalesce(last(dt_nach) <= DICHT_S, FALSE),
              zuegig = all(coalesce(sog >= ZUEGIG_KN, FALSE)) &
                all(coalesce(v_vor_kn >= ZUEGIG_KN, FALSE)) &
                coalesce(last(v_paar_kn) >= ZUEGIG_KN, FALSE),
              # Lücke nach der letzten Meldung (> 45 s, <= 20 min), nächste
              # Meldung <= 1500 m entfernt und >= 5 kn: spätestens abgelegt =
              # nächste Meldung − Strecke / 14 kn (nur für den Fahrplanvergleich)
              abfahrt_spaet = if_else(
                coalesce(last(dt_nach) > DICHT_S &
                           last(dt_nach) <= ABFAHRT_LUECKE_MAX_MIN * 60 &
                           last(d_nach_m) <= ABFAHRT_NAH_M &
                           last(sog_nach) >= ABFAHRT_FAHRT_KN, FALSE),
                last(ts_lokal) + last(dt_nach) - last(d_nach_m) / (VMAX_KN * 0.514444),
                as.POSIXct(NA)),
              meldungen = n(), min_sog = min(sog), .groups = "drop") |>
    select(-lauf)
  if (!stufe4) {
    return(halte |> mutate(ankunft = ankunft_kreis, abfahrt = abfahrt_kreis,
                           abfahrt_fahrplan = abfahrt) |>
             select(ship_name, ort, ist_liegeplatz, ankunft, abfahrt,
                    abfahrt_fahrplan, meldungen, min_sog))
  }
  halte |>
    filter(!(is.na(ankunft_langsam) & (dicht | zuegig))) |>  # Durchfahrt
    mutate(ankunft = coalesce(ankunft_langsam, ankunft_kreis),
           abfahrt = coalesce(abfahrt_langsam, abfahrt_kreis),
           abfahrt_fahrplan = if_else(!is.na(abfahrt_spaet) & abfahrt_spaet > abfahrt,
                                      abfahrt_spaet, abfahrt)) |>
    select(ship_name, ort, ist_liegeplatz, ankunft, abfahrt, abfahrt_fahrplan,
           meldungen, min_sog)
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
              abfahrt_fahrplan = max(abfahrt_fahrplan),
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
