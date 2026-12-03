# =============================================================================
# 05_pruefaelle.R — bekannte Einzelfahrten gegen die Auswertung prüfen
# =============================================================================
# R-Gegenstück zu pruefaelle/pruefaelle.py. Jede Zeile in
# pruefaelle/pruefaelle.csv nennt Datum, Linie, Abfahrtshalt und Uhrzeit laut
# Fahrplan an diesem Halt (auch ein Zwischenhalt, z. B. Neumühlen 21:01), die
# Richtung (ein späterer Halt) und das erwartete Ergebnis. Die Fahrt wird im
# Soll-Fahrplan gesucht, ihr Status in abgleich_<datum>.csv nachgeschlagen.

source("R/00_setup.R")
source("R/03_auswertung_csv.R")

# Haltestellennamen aus dem GTFS auf die kanonischen Anleger abbilden
# (gekürzt aus NAME_KEYS in ausfaelle_leerfahrten.py, gleiche Reihenfolge).
NAME_KEYS <- c(
  "theater im hafen" = "Theater im Hafen", "ruschpark" = "Rüschpark",
  "rusch" = "Rüschpark", "airbus" = "Airbus (Schiffsanleger)",
  "teufelsbruck" = "Teufelsbrück", "bubendey" = "Bubendey-Ufer",
  "ovelgonne" = "Neumühlen/Övelgönne", "neumuhlen" = "Neumühlen/Övelgönne",
  "dockland" = "Dockland", "fischereihafen" = "Dockland",
  "fischmarkt" = "Altona (Fischmarkt)", "altona" = "Altona (Fischmarkt)",
  "landungsbrucken" = "Landungsbrücken", "blankenese" = "Blankenese",
  "cranz" = "Cranz", "waltershof" = "Waltershof", "neuhof" = "Neuhof",
  "kohlbrand" = "Köhlbrandhöft", "steinwerder" = "Steinwerder",
  "argentinien" = "Argentinienbrücke", "ernst-august" = "Ernst-August-Schleuse",
  "arningstrasse" = "Arningstraße", "elbphilharmonie" = "Elbphilharmonie",
  "finkenwerder" = "Finkenwerder")

halt_kanonisch <- function(x) {
  f <- tolower(x)
  f <- chartr("äöüÄÖÜ", "aouaou", f)
  f <- gsub("ß", "ss", f)
  out <- rep(NA_character_, length(f))
  for (k in names(NAME_KEYS)) {
    neu <- is.na(out) & grepl(k, f, fixed = TRUE)
    out[neu] <- NAME_KEYS[[k]]
  }
  out
}

hhmm_min <- function(x) {
  p <- strsplit(x, ":", fixed = TRUE)
  vapply(p, function(z) as.integer(z[1]) * 60L + as.integer(z[2]), integer(1))
}

lade_fahrplan <- function(pfade = c(PFAD$fahrplan, PFAD$fahrplan_68)) {
  purrr::map_dfr(pfade[file.exists(pfade)], read_csv,
                 col_types = cols(.default = col_character())) |>
    mutate(halt = halt_kanonisch(haltestelle),
           ab_min = hhmm_min(coalesce(na_if(abfahrt, ""), ankunft)),
           stop_sequence = as.integer(stop_sequence)) |>
    arrange(trip_id, stop_sequence)
}

pruefe_faelle <- function(faelle_pfad = PFAD$pruefaelle,
                          ordner = PFAD$auswertung, fahrplan = lade_fahrplan()) {
  faelle <- read_delim(faelle_pfad, delim = ";",
                       col_types = cols(.default = col_character()))
  purrr::map_dfr(seq_len(nrow(faelle)), function(i) {
    f <- faelle[i, ]
    t <- hhmm_min(f$ab_zeit)
    # Trips der Linie, die ab_halt um ab_zeit verlassen und danach nach anlaufen
    tids <- fahrplan |>
      filter(linie == f$linie) |>
      group_by(trip_id) |>
      filter(any(halt == f$ab_halt & ab_min %in% c(t, t + 1440))) |>
      filter(any(halt == f$nach &
                   stop_sequence > min(stop_sequence[halt == f$ab_halt &
                                                       ab_min %in% c(t, t + 1440)]))) |>
      distinct(trip_id) |> pull(trip_id)

    pfad <- file.path(ordner, paste0("abgleich_", f$datum, ".csv"))
    if (!file.exists(pfad)) {
      return(tibble(fall = f$fall, datum = f$datum, linie = f$linie,
                    ergebnis = "keine Auswertung für den Tag"))
    }
    abgl <- read_delim(pfad, delim = ";", col_types = cols(.default = col_character()))
    treffer <- abgl |> filter(trip_id %in% tids, linie == f$linie)
    if (nrow(treffer) != 1) {
      return(tibble(fall = f$fall, datum = f$datum, linie = f$linie,
                    ergebnis = paste(nrow(treffer), "passende Fahrten")))
    }
    tibble(fall = f$fall, datum = f$datum, linie = f$linie,
           fahrt = paste(f$ab_halt, f$ab_zeit, "→", f$nach),
           start = paste(treffer$von, substr(treffer$soll_ab, 12, 16)),
           status = treffer$status, bewertung = treffer$bewertung,
           erwartet = f$erwartet,
           ergebnis = if_else(treffer$status == f$erwartet, "stimmt", "weicht ab"))
  })
}

# Aufruf:
#   pf <- pruefe_faelle(); print(pf, width = Inf)
#   stopifnot(all(pf$ergebnis == "stimmt"))
