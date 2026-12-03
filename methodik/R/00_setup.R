# =============================================================================
# 00_setup.R — Pakete, Pfade und Festlegungen für die Auswertungen in R
# =============================================================================
# Arbeitsverzeichnis = methodik/ (dort, wo KONZEPT.md liegt). In RStudio ein
# Projekt in methodik/ anlegen, dann stimmt das automatisch.
#
# Die Festlegungen unten entsprechen den Konstanten der Python-Skripte, die
# faehrcheck.de rechnen. Ändert sich dort etwas, hier nachziehen — die
# Fundstelle steht jeweils dabei.

pakete <- c("DBI", "RSQLite", "dplyr", "tidyr", "readr", "ggplot2", "purrr",
            "scales")
fehlend <- pakete[!vapply(pakete, requireNamespace, logical(1), quietly = TRUE)]
if (length(fehlend)) install.packages(fehlend)

suppressPackageStartupMessages({
  library(DBI)
  library(dplyr)
  library(tidyr)
  library(readr)
  library(ggplot2)
})

# --- Pfade -------------------------------------------------------------------
# Rohdaten liegen nicht im Repository. hole_daten.sh kopiert sie vom Server
# nach daten/vps/; ein anderer Ordner geht über die Umgebungsvariable
# HADAG_DATEN.
DATEN <- Sys.getenv("HADAG_DATEN", "daten/vps")
PFAD <- list(
  ais_db      = file.path(DATEN, "hadag_ais.sqlite"),     # AIS-Rohdaten (Tracker)
  web_db      = file.path(DATEN, "faehrinfo.sqlite"),     # Website-Datenbank
  auswertung  = file.path(DATEN, "auswertung"),           # Tages-CSVs der Methode
  fahrplan    = file.path(DATEN, "faehre_fahrplan.csv"),  # GTFS-Fähren
  fahrplan_68 = "../fahrplan_68.csv",                     # Linie 68 (fehlt im GTFS)
  anleger     = "referenz/anleger.csv",
  liegeorte   = "referenz/liegeorte.csv",
  flotte      = "referenz/flotte.csv",
  linien      = "referenz/linien.csv",
  pruefaelle  = "pruefaelle/pruefaelle.csv"
)

TZ_LOKAL <- "Europe/Berlin"   # alle Ausgaben in Ortszeit

# --- Festlegungen (wie auf faehrcheck.de) ------------------------------------
# Quoten zeigt die Seite nur für 62 und 64 (web/app.py: LINIEN_AUSFALL).
LINIEN_AUSFALL <- c("62", "64")

# Zeitfenster Soll/Ist, Minuten (ausfaelle_leerfahrten.py: --frueh, --spaet,
# --zu-frueh-max). Positiv = Verspätung.
FRUEH_MIN <- 2
SPAET_MIN <- 10
ZU_FRUEH_MAX <- 10

# Auslassbare Halte (ausfaelle_leerfahrten.py: AUSLASSBAR)
AUSLASSBAR <- c("Bubendey-Ufer", "Dockland", "Altona (Fischmarkt)")

# Quoten und Intervalle (web/quoten_berechnen.py)
MIN_LAUFZEIT <- 0.95   # auswertbarer Tag: Tracker-Laufzeit 5–24 Uhr >= 95 %
STILLE_MIN   <- 30     # flottenweite Funkstille > 30 min = Tracker-Ausfall
MIN_TAGE     <- 10     # unter 10 auswertbaren Tagen keine Quote
FENSTER_TAGE <- 28     # gleitender Zeitraum
BOOT         <- 2000   # Bootstrap-Wiederholungen
SEED         <- 20261020
MIN_TAGE_WOCHE <- 4    # Wochenverlauf: so viele auswertbare Tage je Woche
MIN_SOLL_ZELLE <- 20   # Heatmap: so viele Soll-Fahrten je Zelle (web/app.py)
AUSGENOMMEN  <- c("2026-10-25")   # Zeitumstellung, nicht geprüft

# Schiffe, die nicht in die Einsatzverteilung gehören
SCHIFFE_AUSSER_BETRACHT <- c("Rafiki")

# --- Hilfen --------------------------------------------------------------------
#' ISO-Zeit aus den Tages-CSVs ("2026-10-16T07:01:00+02:00") -> POSIXct Ortszeit
iso_lokal <- function(x) {
  as.POSIXct(substr(sub("T", " ", x), 1, 19), tz = TZ_LOKAL,
             format = "%Y-%m-%d %H:%M:%S")
}

#' Wochentag Mo..So als geordneter Faktor (unabhängig von der Spracheinstellung)
wochentag <- function(d) {
  wt <- as.integer(format(as.Date(d), "%u"))
  factor(c("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")[wt],
         levels = c("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"))
}

theme_set(theme_minimal(base_size = 11))
