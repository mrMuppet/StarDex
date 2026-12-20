# Abgleich-Motor (Entwurf, Dezember 2026)

Ziel: „Sag, was drauf soll – StarDex erledigt den Rest.“ Ersetzt die acht Übertragungswege und fünf Merklisten
(`selection`, `deploy_pending`, `ps4_replace`, `ps3_written`, Disc-Pack-Liste) durch ein Modell mit einem Weg.

## Begriffe

- **Soll**: Häkchen je Song und Gerät (`selection.json` → `want`). Ein Häkchen ist ein Auftrag, kein Wunsch.
  Neue Songs bekommen die Häkchen der Regel „Neue Songs automatisch auf“ (Einstellung `auto_new`).
- **Ist**: was auf dem Gerät liegt – aus dem Lesen des Geräts, nicht aus Notizen.
- **Fassung am PC**: das, was auf das Gerät gehört (PS4-Paket, PS3-Fassung, MiSTer-Ordner).
- **Fingerabdruck**: Dateigrößen der Fassung (PS4: `ac.pkg`; PS3: `video.mp4`, `preview.mp4`, `melody.xml`;
  MiSTer: wie bisher `mister_<id>`). Nach jeder Übertragung nachgeprüft und je Gerät gespeichert
  (`device_<id>.json`). Ist ≠ Fassung am PC → veraltet.

## Zustand je Song und Gerät (genau einer)

| Zeichen | Name      | Bedeutung                                                     |
|---------|-----------|---------------------------------------------------------------|
| ✓       | `ok`      | soll drauf, ist drauf, aktuell                                |
| ↻       | `update`  | soll drauf, ist drauf, Fassung am PC neuer → wird ersetzt     |
| ⏳      | `todo`    | soll drauf, fehlt → kommt drauf (auch: wartet auf Installation)|
| −       | `remove`  | soll nicht drauf, ist drauf → wird entfernt                   |
| ✕       | `cannot`  | soll drauf, geht nicht (Grund: Duett, keine Quelle …)         |
| (leer)  | `off`     | soll nicht drauf, ist nicht drauf                             |

Fehler sind kein eigener Zustand: der Eintrag bleibt `todo`/`update` mit Fehlertext und wird wiederholt.

## Warteschlange je Gerät

Ein Läufer pro Gerät arbeitet die Zustände `todo`, `update`, `remove` ab – immer mit denselben Treibern
(heutige Job-Klassen). Wartezustände statt Hinweis-Dialoge:

- **aus**: Gerät nicht erreichbar → läuft los, sobald es online ist.
- **pausiert**: Gerät steht auf „nur auf Knopfdruck“ (Standard PS3: FTP stört beim Singen) → Knopf „Starten“.
- **wartet auf SingStar**: PS4-Pakete ersetzen geht nur mit geschlossenem SingStar → Knopf „SingStar beenden“
  (Fernsteuerung, `tools/dev/remote/ps4ctl`).
- **wartet auf dich**: neues PS4-Paket liegt in `/data/pkg` → auf der PS4 im GoldHEN-Installer installieren.
- **Fehler**: Wiederholung nach 5, 15, 60 Minuten, Fehlertext sichtbar.

Fassungen werden bei Bedarf im selben Durchgang gebaut (PS4-Paket, PS3-Fassung, MiSTer-Ordner).

## Oberfläche

Reiter: **Bibliothek** · **Neu holen** (Einlesen, Eingang, USDB, Wunschliste) · **Geräte** (Warteschlange,
Status, Verlauf, Sicherungen) · **Aufräumen** (Baustellen, Dubletten).
Bibliothek: Interpret, Titel, eine Spalte je Gerät mit dem Zeichen; Klick schaltet Soll an/aus.
Quelle, Fassungen, Edition, ID im Detail des Songs.

## Umbau in drei Schritten

1. Motor: Zustände, Fingerabdrücke, Läufer je Gerät, API (`/api/queue`). Alte Wege noch da.
2. Warteschlange im Reiter Geräte; Häkchen stoßen den Läufer an; Abgleich-Dialoge und „Vorgemerkte …“ fallen weg.
3. Neue Bibliotheksansicht, vier Reiter.
