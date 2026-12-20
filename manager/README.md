# SingStar Song-Manager

Lokale Web-App zum Verwalten einer eigenen SingStar-Songsammlung für **PS4** (CUSA00033) und **PS3**. Sie führt alle Quellen am PC zusammen (UltraStar, PS3-Bibliothek, PS3- und PS2-Discs), baut daraus PS4-Pakete bzw. PS3-Fassungen, überträgt sie per FTP auf die Konsolen und zeigt, was wo installiert ist.

- **Start:** `start.bat` im Projektordner (Linux/macOS: `./start.sh`); richtet beim ersten Mal die Python-Umgebung ein und öffnet `http://127.0.0.1:5077`. Mit `--no-browser` öffnet sich kein Browser.
- **Voraussetzungen:** Python 3.12 mit Flask, ffmpeg, .NET (für PkgTool). Auf der PS4 GoldHEN mit FTP (Port 2121), auf der PS3 webMAN-FTP.
- **Einstellungen:** `manager/config.json` wird beim ersten Start angelegt (siehe `docs/SETUP.md`). Konsolen, Speicherorte, USDB-Zugang und Sprache stellt man in der App ein (`manager/data/settings.json`, Zugangsdaten in `secrets.json`).
- **Daten:** `manager/data/` (Verlauf, Entscheidungen, Wunschliste, Sicherungen), Konsolenstand in `manager/cache/`.

## Funktionen

### Bibliothek
- Alle Songs aus allen Quellen in einer Tabelle, zusammengeführt über die PS4-Song-ID.
- **Master-Quelle**: je Song eine Quelle, aus der PS4-Paket, PS3-Fassung und MiSTer-Ordner gebaut werden
  (`manager/sources.py`). Automatisch UltraStar > PS3-Disc > PS3-Bibliothek > PS2 > übernommenes PS4-Paket; in der
  Detailansicht unter „Quelle & Fassungen“ pro Song wählbar (`data/source_choice.json`). Kann ein Ziel die
  Master-Quelle nicht verwenden (z. B. UltraStar-Duett auf der PS3), nimmt es die nächste und sagt warum.
  In der Spalte „Quelle“ ist der Master umrandet (★ = selbst gewählt), weitere Quellen sind blass.
- Spalte „Fassungen“: je Ziel (PS4 / PS3 / MiSTer) der Stand am PC – ✓ gebaut bzw. passt schon, ↻ aus anderer
  Quelle als dem Master gebaut (neu bauen), ○ baubar, – nicht möglich; Tooltip mit Quelle und Grund. Filter „Fassungen“.
- Weitere Spalten: Cover, Interpret, Titel, wie oft gesungen. Edition, ID, Quelle und Fassungen stehen im Detail des Songs.
- **Häkchen = Auftrag** (Abgleich-Motor `manager/engine.py`, Entwurf `docs/ABGLEICH.md`): je Gerät eine Spalte mit
  Häkchen „soll drauf“ und genau einem Zustand: ✓ drauf und aktuell · ⏳ kommt drauf · ↻ wird aktualisiert (am PC
  gibt es eine neuere Fassung) · − wird entfernt · ✕ geht nicht (Grund im Tooltip). Einen „Abgleichen“-Knopf gibt
  es nicht mehr: je Gerät arbeitet ein Läufer die Änderungen selbst ab, mit den vorhandenen Aufträgen (PS4 bauen,
  nach `/data/pkg` laden, installierte Pakete ersetzen; PS3 übertragen/entfernen; MiSTer übertragen/entfernen;
  Disc-Pack). Neue Fassungen (USDB-Update, neue Tonbearbeitung) werden dabei von selbst übernommen.
- **Ob die Kopie auf dem Gerät aktuell ist, wird nachgeprüft**, nicht aus Notizen geschlossen: PS4 – Größe jedes
  installierten `ac.pkg` (beim Lesen) gegen das Paket am PC; PS3 – nach jeder Übertragung werden die Größen von
  `video.mp4`, `preview.mp4`, `melody.xml` auf der PS3 geprüft und als Fingerabdruck gespeichert
  (`<bibliothek>/stardex/device_<id>.json`); MiSTer – gesendete Fassung und Videoprofil.
- **Gerätekarten** zeigen, was der Läufer gerade tut oder worauf er wartet, mit dem passenden Knopf:
  aus (geht weiter, sobald das Gerät online ist) · „Starten“ (PS3 überträgt auf Knopfdruck, weil FTP beim Singen
  stört; in den Einstellungen je Gerät `transfer`) · „SingStar beenden“ (PS4-Pakete ersetzen geht nur ohne
  laufendes SingStar; mit Fernsteuerung `tools/dev/remote/ps4ctl` per Klick) · „wartet auf dich“ (neues Paket in
  `/data/pkg` im GoldHEN-Installer installieren; installierte Songs nur in SingStar löschbar) · Fehler mit
  automatischer Wiederholung nach 5, 15, 60 min · „Anhalten“/„Fortsetzen“ (bleibt über Neustarts).
  Reiter „Geräte“: Warteschlange je Gerät mit den Songs jeder Gruppe und die Regel **„Neue Songs automatisch
  auf“** (neue Song-IDs bekommen diese Häkchen von selbst).
- Viele auf einmal: Häkchen in der Spaltenüberschrift (alle angezeigten Songs) oder Songs markieren und unten
  „+ drauf / − runter“. Schnellfilter: Kommt drauf, Wird aktualisiert, Wird entfernt, Geht nicht.
- **Editionen:** Herkunft jedes Songs, z. B. „SingStar ABBA (Europe)“. Sie wird aus Toolbox-Exporten, Disc-Seriennummern (PS3 `keys.db`, PS2 `SYSTEM.CNF`) oder „UltraStar“ / „Eigener Song“ ermittelt.
- Suche, Sortierung und Filter: Quelle, Edition, Konsole, Favoriten (irgendwo / auf allen / je Konsole), schon gesungen
  oder nie gesungen, Duette, Fassungen. Die Auswahllisten liegen im Feld „Filter ▾“; aktive Filter stehen als Chips
  mit × neben der Suche.
- Kopfzeile: je Konsole Name, online/offline und „Lesen“ (Stand, Songs, freier Platz im Tooltip); „PC neu einlesen“
  und „Einstellungen“ bei schmalem Fenster nur als Symbol.
- **Duett**-Kennzeichen für Songs mit zwei verschiedenen Stimmen: UltraStar `P1`/`P2`, SingStar mit zwei `<TRACK>`s (auch PS2-Discs). Der Wechselgesang auf einer Spur (`Solo 1`/`Solo 2`) zählt nicht.
- Cover für jeden Song: UltraStar-Datei, Ausschnitt aus der Texturseite (PS3) oder PS2-Disc.

### Vorschau, Timing und Bearbeiten
- Vorschau im Browser mit mitlaufendem, wortgenauem Songtext: UltraStar (Audio + Video mit `#VIDEOGAP`) oder PS3-Fassung (`video.mp4` + `melody.xml`).
- Versatz-Regler mit „als #GAP übernehmen“.
- UltraStar-Songs bearbeiten: Interpret, Titel, Jahr, Genre, Sprache, GAP. Die alte `.txt` wird gesichert, die Song-ID bleibt.

### Auf die Geräte bringen
- Häkchen setzen oder entfernen genügt; im Detailfenster „Auf <Gerät>“ hakt einen Song an. Alles Weitere zeigen die
  Gerätekarten und der Reiter „Geräte“ (siehe oben).

### Baustellen und Dubletten
- Zeigt zuerst nur Fehler und Warnungen (so viele Songs, wie der Reiter zählt), Hinweise über die Auswahl; je Gruppe steht dabei, was zu tun ist.
- Automatische Problemliste: kein Paket, Bau fehlgeschlagen, neuer Song, Ordner fehlt, kein Cover, Timing-Fehler (≥ 50 ms), Auflösung unter 400 px, Ton stark angehoben, Edition unbekannt, fehlerhafte Silbentrennung (Toolbox), USDB-Kommentare melden Probleme, GAP-Vorschlag, schlechte USDB-Bewertung, neue Version bei USDB.
- Dubletten (gleicher Interpret und Titel unter verschiedenen IDs) mit Entscheidung je Gruppe: „behalten“ oder „beide“. Andere Aufnahmen (Unplugged, Live, Reprise, Acoustic, Remix als Klammerzusatz) gelten nicht als Dublette. Entschiedene Gruppen verschwinden aus den Baustellen.

### Pakete bauen
- „PS4-Pakete bauen“ für fehlende oder „neu bauen“ für ausgewählte Songs. Je Quelle läuft ein Konverter (UltraStar / PS3 / PS2), zwei parallel.
- Die alten Pakete wandern nach `pkgs_old/` und werden bei einem Fehler zurückgeholt.
- PS4-Pakete: 1080p, Lautheit −12 LUFS, Vorschau und Refrain automatisch, Duett-Aufteilung.
- PS3-Fassungen: max. 720p, −10 LUFS, Vorschau im PS3-Format. Wahlweise bleiben sie auf dem PC oder werden nach dem Übertragen gelöscht.

### Discs einlesen
- PS3-Discs (`.dec.iso` oder `.7z`) werden mit scee_london ausgepackt, PS2-Discs (`.iso` oder `.7z`) direkt gelesen. Schon eingelesene Discs werden übersprungen.
- Optional danach alle neuen Disc-Songs gleich als PS4-Paket bauen.

### Wunschliste und USDB
- Wunschliste mit USDB-Suche (Login nötig) und Download über den UltraStarWorker (Text, Cover, Audio/Video). Auf Wunsch wird danach gleich das PS4-Paket gebaut.
- USDB-Qualitätsinfos je Song: Bewertung, Stimmen, Songcheck, goldene Noten, Kommentare.
- **Update-Prüfung:** 1 min nach dem Start, dann alle 6 h oder per Knopf. Bei einer neuen USDB-Fassung erscheint „Neu von USDB laden“; die alte `.txt` wird gesichert und das Paket neu gebaut.

### Konsolen
- Beliebig viele PS4 und PS3 mit Name, IP, Port und an/aus. Sie werden alle 10 s überwacht und automatisch gelesen, sobald sie online sind.
- Änderungen an installierten Songs landen im **Verlauf**. Bei jeder Änderung werden `addcont.db` (PS4) bzw. `songs_4_0.xml` (PS3) gesichert.
- Freier Speicher, installierte Songs, Pakete in `/data/pkg`.
- Favoriten, Spielstatistik und Bestwerte werden von den Konsolen gelesen (Song-Datenbanken der Benutzer; PS4 nur bei laufendem SingStar).
- Songs, die nur auf einer Konsole liegen, werden erkannt und lassen sich mit „Auf den PC holen“ übernehmen. Offizielle, verschlüsselte PKGs werden nicht heruntergeladen.
- Wenn ein Ziel mehrdeutig ist, fragt ein Dialog mit Häkchen, welche Konsolen gemeint sind.

### PS4
- **Installationsart je PS4:**
  - **PKG:** Upload nach `/data/pkg`, installiert wird mit dem Paket-Installer von GoldHEN. Mit „Auf PS4 ersetzen“ wird ein installiertes Paket direkt überschrieben. Schon installierte Pakete lassen sich aus `/data/pkg` aufräumen.
  - **Disc-Pack (ohne PKG):** Alle gewählten Songs kommen in ein `Pack0.psarc` unter `/user/av_contents/video/ss/`. SingStars Disc-Song-Lader liest es über einen GoldHEN-Spielpatch und einen Verweis in `download0`. Es gibt kein Größenlimit; Änderungen werden vorgemerkt und automatisch übertragen, sobald die PS4 erreichbar ist. „Disc-Lader einrichten“ trägt den Patch ein und prüft Plugin und Verweis.
- **Fehlermeldung beim Start ausblenden:** Ein Schalter im Konsolen-Kasten trägt den GoldHEN-Patch „No online check error at startup“ ein und schaltet ihn ein oder aus. Danach erscheint „Ein Fehler ist aufgetreten (SU-41766-4)“ bzw. NW-31201-7 nicht mehr. Der Status (an / aus / nicht eingetragen) wird bei jedem Lesen der PS4 aktualisiert.

### MiSTer (StarCore-Karaoke)
- Konsolentyp **MiSTer** in den Einstellungen: IP, FTP-Port 21, Benutzer `root`, root-Passwort (bleibt in
  `data/secrets.json`) und Songordner (Standard `/media/fat/games/StarCore`). Übertragen wird wie bei PS3/PS4 per FTP.
- **Alle Songs der Bibliothek**: UltraStar-Ordner direkt, SingStar-Songs (PS3-Bibliothek, PS3-Disc, PS2 über das
  PS4-Paket) werden zuerst ins UltraStar-Format umgewandelt (`tools/ss_to_us.py`, Ton und Bild aus `video.mp4`).
  PS2-Songs ohne PS4-Paket zeigen „erst Paket bauen“. „Jetzt auf MiSTer“ bzw. der Abgleich wandelt am PC um (`tools/to_mister.py`) und überträgt:
  Video immer als `<stem>.mister.mpg` (MPEG-1, 640×360, ≤ 30 fps, Bitrate nach Videoprofil), Audio unverändert, wenn es
  MP3/Ogg Vorbis ist, sonst `<stem>.mister.ogg`. Die `.txt` bleibt Byte für Byte gleich, das Originalvideo wird nicht
  übertragen. Optional Lautheit angleichen (−14 LUFS).
- **Videoprofil je Gerät** (Einstellungen → Konsolen; Werte in `tools/video_profiles.py`): „MiSTer (Standard)“ bis
  6,5 Mbit/s, „MiSTer, niedrige Bitrate“ bis 2,5 Mbit/s; wahlweise eine eigene Spitzenbitrate von 500 bis 6500 kbit/s.
  Nach einem Wechsel sagt StarDex, wie viele Videos neu umgewandelt werden müssen, und startet erst nach „Abgleichen“.
  Die Songs stehen bis dahin auf ↻. Videos beider Profile bleiben am PC (andere Profile unter `_profile/`), Text und
  Ton sind gemeinsam; liegt das Standardvideo schon unter der Grenze, wird es mitgenutzt.
- Die umgewandelten Songs bleiben im Ordner „MiSTer-Fassungen“ (Standard `build/mister/`); unveränderte Songs werden
  nicht neu umgewandelt, und auf dem MiSTer werden nur geänderte Dateien übertragen.
- Jeder Song geht erst in einen temporären Ordner und wird am Ende umbenannt; ein Fehler betrifft nur diesen Song
  (Fehlerliste im Auftrag, Status „Fehler“ in der Bibliothek, Filter „Export fehlgeschlagen“).
- Die Karaoke-App liest Songs nur beim Start. Nach jeder Übertragung startet StarDex per SSH (gleiches
  root-Passwort) `/media/fat/Scripts/starcore.sh` und prüft die Bibliothek mit `starcore --scan`; abwählbar im
  Bestätigungsdialog. „StarCore jetzt neu starten“ im Konsolen-Kasten geht auch einzeln.
- „Vom MiSTer entfernen“ löscht die Song-Ordner auf dem MiSTer.

### PS3
- Übertragen auf die PS3 („Jetzt auf PS3“ oder Abgleichen): zuerst die Medien, dann `songs_4_0.xml`, `acts`, `covers` und `songlists` in einem Durchgang (Sicherung → Zusammenführen → Prüfung → Upload → Zurücklesen).
- „Auf PS3 ersetzen“, z. B. Toolbox-Songs mit kaputter Silbentrennung durch die UltraStar-Fassung.
- „PS3 prüfen“ mit SingStar Fixer (liest nur).
- **Duett-Absturz:** Eigene Toolbox-Songs ohne Teil für Sänger 2 (`Solo 2`) bringen SingStar im Duett-/Battle-Modus zum Absturz. „Songs reparieren“ im PS3-Kasten schreibt die Melodien mit Aufteilung zurück (Sicherung in `data/backups/<Konsole>-melody/`).

### Sonstiges
- Aufgabenliste mit Fortschritt, Protokoll und Abbrechen; Verlauf aller Änderungen.
- **Ein Bibliotheksordner** (Einstellungen → Bibliothek, `tools/local_config.storage`, `manager/storage.py`):
  `quellen/{ultrastar, ps3-bibliothek, ps3-discs, ps2-discs, von-konsolen}` = Originale, nur gelesen;
  `fassungen/{ps4/<quelle>, ps3, mister}` = was StarDex daraus baut;
  `stardex/` = Daten der Bibliothek (Einstellungen, `song_ids.json`, `ps2_choice.json`, Entscheidungen, Wunschliste,
  Master-Wahl, Konsolen-Stände, Verlauf, Sicherungen). In der Installation (`manager/data/`) bleiben nur der Verweis
  auf die Bibliothek, Passwörter (`secrets.json`) und Caches – nach einer Neuinstallation den Ordner wieder öffnen.
  Einzelne Quellen können „extern“ liegen (Pfad je Quelle in den Einstellungen, z. B. der Toolbox-Export).
  Verschieben: den ganzen Ordner im Explorer verschieben und den neuen Ort öffnen.
  Alte Installationen mit Einzelordnern: beim Anlegen der Bibliothek bleiben die bisherigen Quellordner als externe
  Quellen, nur die fertigen Fassungen ziehen in `fassungen/` (umgeschaltet wird erst, wenn alles da ist).
- **Schnellfilter** über der Liste: Zu tun, Fehlt, Veraltet, Wird entfernt, Probleme, Unterwegs, dazu USDB-Update,
  ohne PS4-Paket, neu, Dublette zum Entfernen, nur auf Konsole – nur, wenn es etwas gibt.
- **„veraltet“**: Beim Bauen schreibt StarDex zu jeder Fassung eine `build.json` (Quelle + Größe/Zeit der
  Quelldateien; PS4: `<paket>.pkg.build.json`). Ändert sich die UltraStar-Quelle danach (GAP, neue USDB-Version),
  zeigt „Fassungen“ ↻. Ältere Fassungen ohne `build.json` werden über die Dateizeit verglichen. SingStar-Quellen
  (Discs, ISOs) ändern sich nicht und gelten immer als aktuell; geänderte Konverter merkt StarDex nicht.
- **Fassungen-Optionen** (Einstellungen → Fassungen, `manager/versions.py`, Einstellung `versions`): je Gerät
  „Am PC behalten“, Lautheit (LUFS oder unverändert), Video und Stimmreduzierung in einer Tabelle. Vorgaben wie bisher:
  PS4 −12 LUFS, bis 1080p; PS3 −10 LUFS; MiSTer unverändert. Fest und nur angezeigt: PS4-Pakete bleiben immer
  (Disc-Pack, PS3-/MiSTer-Fassungen von PS2-Songs entstehen daraus), PS3 höchstens 720p, MiSTer 640×360 MPEG-1.
  Die Konverter bekommen die Werte als Umgebungsvariablen (`SINGSTAR_LOUDNESS`, `SINGSTAR_MAX_HEIGHT`,
  `SINGSTAR_PS3_LOUDNESS`, wie `SINGSTAR_ADRS`); die `build.json` jeder Fassung hält sie unter `opts` fest, eine
  geänderte Option zeigt die damit gebauten Fassungen als ↻ veraltet (mit Grund im Tooltip).
  Ebenso eine neue **Revision der Lautstärke-Angleichung** (`tools/loudness.py` `REV`, mit Begründung in `NOTES`):
  sie steht als `"audio"` in jeder `build.json` (MiSTer: in der Ton-Notiz von `to_mister.py`); Fassungen mit älterer
  Revision zeigen ↻ „mit älterer StarDex-Version gebaut – neu: …“ und werden beim Abgleichen neu gebaut, wenn man „Veraltete neu bauen & ersetzen“ ankreuzt. Gilt nur, wo
  der Ton angeglichen wird (Lautheit nicht „unverändert“).
- Oberfläche auf Deutsch oder Englisch (`i18n.js`).

## Hinweise
- Alles, was auf eine Konsole schreibt, passiert erst nach einer Bestätigung.
- GoldHEN-Patches (Disc-Lader, Fehlermeldung) wirken erst nach einem Neustart von SingStar. GoldHEN muss vor SingStar gestartet sein, und in GoldHEN muss der Plugin-Lader eingeschaltet sein.
- Nach einer Änderung am Manager-Code muss der Server neu gestartet werden.
- Technische Details und Hintergründe: `docs/TECHNIK.md`, Dateiformate: `docs/FORMAT.md`.
