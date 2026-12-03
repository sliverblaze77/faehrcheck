# =============================================================================
# 01_ais_laden.R — AIS-Positionen aus hadag_ais.sqlite lesen
# =============================================================================
# Tabelle positions (geschrieben von hadag_ais_tracker.py):
#   id, mmsi TEXT, ship_name TEXT, ts_utc TEXT, lat, lon, sog (kn), cog,
#   heading, nav_status, raw_json
#
# ts_utc ist TEXT im aisstream-Format "2026-07-29 07:30:34.049772712 +0000 UTC"
# (selten ISO "2026-07-29T07:30:34+00:00"). Die ersten 19 Zeichen reichen.
# Weil das Format mit "YYYY-MM-DD HH:MM:SS" beginnt, funktioniert der
# Zeitraumfilter als Textvergleich in SQL und nutzt den Index.
#
# raw_json nie mitladen (groß, für Auswertungen ohne Belang).
# Die Methode nimmt den Schiffsnamen über die MMSI aus der Flottenliste,
# nicht aus ship_name — das macht lade_positionen() genauso.

source("R/00_setup.R")

flotte <- read_csv(PFAD$flotte, col_types = cols(.default = col_character()))

utc_text <- function(t) format(t, tz = "UTC", format = "%Y-%m-%d %H:%M:%S")

#' Positionen eines Zeitraums laden. Grenzen in Ortszeit (von inklusive,
#' bis exklusive, jeweils 00:00). Rückgabe mit ts_lokal (Europe/Berlin).
lade_positionen <- function(von, bis, db = PFAD$ais_db, schiffe = NULL,
                            puffer_h = 0) {
  von_l <- as.POSIXct(paste(von, "00:00:00"), tz = TZ_LOKAL) - puffer_h * 3600
  bis_l <- as.POSIXct(paste(bis, "00:00:00"), tz = TZ_LOKAL) + puffer_h * 3600

  con <- dbConnect(RSQLite::SQLite(), db, flags = RSQLite::SQLITE_RO)
  on.exit(dbDisconnect(con))
  df <- dbGetQuery(con, paste(
    "SELECT mmsi, ts_utc, lat, lon, sog, cog, heading, nav_status",
    "FROM positions WHERE lat IS NOT NULL AND ts_utc >= ? AND ts_utc < ?"),
    params = list(utc_text(von_l), utc_text(bis_l)))

  df <- df |>
    mutate(mmsi = as.character(mmsi)) |>
    inner_join(flotte |> select(mmsi, ship_name = schiff), by = "mmsi") |>
    mutate(ts_utc = as.POSIXct(substr(sub("T", " ", ts_utc), 1, 19),
                               tz = "UTC", format = "%Y-%m-%d %H:%M:%S"),
           sog = coalesce(sog, 0)) |>
    filter(!is.na(ts_utc))
  if (!is.null(schiffe)) df <- df |> filter(ship_name %in% schiffe)
  df$ts_lokal <- df$ts_utc
  attr(df$ts_lokal, "tzone") <- TZ_LOKAL
  df |> arrange(ship_name, ts_utc)
}

#' Überblick: Meldungen je Schiff, erste/letzte Meldung (ganze DB)
uebersicht_schiffe <- function(db = PFAD$ais_db) {
  con <- dbConnect(RSQLite::SQLite(), db, flags = RSQLite::SQLITE_RO)
  on.exit(dbDisconnect(con))
  dbGetQuery(con, "
    SELECT mmsi, COUNT(*) AS meldungen, MIN(ts_utc) AS erste, MAX(ts_utc) AS letzte
    FROM positions GROUP BY mmsi") |>
    mutate(mmsi = as.character(mmsi)) |>
    left_join(flotte |> select(mmsi, schiff), by = "mmsi") |>
    arrange(desc(meldungen))
}

#' Empfangsdichte: Meldungen je Tag und Stunde (Ortszeit). Vor jeder
#' Ausfallzählung ansehen.
empfangsdichte <- function(pos) {
  pos |>
    mutate(datum = as.Date(ts_lokal, tz = TZ_LOKAL),
           stunde = as.integer(format(ts_lokal, "%H"))) |>
    count(datum, stunde, name = "meldungen") |>
    complete(datum, stunde = 0:23, fill = list(meldungen = 0))
}

#' Tracker-Laufzeit eines Tages wie web/quoten_berechnen.py (laufzeit_tag):
#' Betriebsfenster 5–24 Uhr Ortszeit. Jede flottenweite Funkstille von mehr
#' als STILLE_MIN Minuten zählt ganz als Ausfall, soweit sie im Fenster liegt.
#' Vorlauf 2 h, Nachlauf 1 h; ohne Meldung im Vorlauf zählt dessen Beginn als
#' letzte Meldung. Laufzeit = 1 − Ausfall / Fensterlänge.
laufzeit_tag <- function(datum, db = PFAD$ais_db) {
  f0 <- as.numeric(as.POSIXct(paste(datum, "05:00:00"), tz = TZ_LOKAL))
  f1 <- as.numeric(as.POSIXct(paste(as.Date(datum) + 1, "00:00:00"), tz = TZ_LOKAL))
  l0 <- f0 - 2 * 3600
  l1 <- f1 + 3600
  as_t <- function(x) as.POSIXct(x, origin = "1970-01-01", tz = "UTC")
  con <- dbConnect(RSQLite::SQLite(), db, flags = RSQLite::SQLITE_RO)
  on.exit(dbDisconnect(con))
  ts <- dbGetQuery(con, "SELECT ts_utc FROM positions WHERE ts_utc >= ? AND ts_utc < ?",
                   params = list(utc_text(as_t(l0)), utc_text(as_t(l1))))$ts_utc
  t <- sort(as.numeric(as.POSIXct(substr(sub("T", " ", ts), 1, 19), tz = "UTC",
                                  format = "%Y-%m-%d %H:%M:%S")))
  z <- c(l0, t[!is.na(t)], l1)
  a <- head(z, -1)
  b <- tail(z, -1)
  still <- (b - a) > STILLE_MIN * 60
  im_fenster <- pmax(0, pmin(b, f1) - pmax(a, f0))
  ausfall <- sum(im_fenster[still])
  laufzeit <- max(0, 1 - ausfall / (f1 - f0))
  data.frame(datum = as.Date(datum), laufzeit = laufzeit,
             auswertbar = laufzeit >= MIN_LAUFZEIT &
               !(as.character(datum) %in% AUSGENOMMEN))
}
