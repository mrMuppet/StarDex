# Technische Hintergründe

Was über SingStar PS3/PS4 herausgefunden wurde und worauf StarDex aufbaut. Das Songformat selbst steht in
[FORMAT.md](FORMAT.md), die Einrichtung in [SETUP.md](SETUP.md).

Getestet mit SingStar PS4 `CUSA00033` (EU, v01.10) auf GoldHEN 2.4 / Firmware 9.03 und SingStar PS3 mit webMAN.

## Überblick

| Thema | Ergebnis |
|---|---|
| Eigene DLC-Pakete (fPKG) auf der PS4 | funktionieren: installieren, anzeigen, spielen, bleiben dauerhaft |
| Songs ohne PKG auf der PS4 (Disc-Pack) | funktionieren über SingStars Disc-Song-Lader, GoldHEN-Spielpatch und einen Symlink |
| AFR (GoldHEN File Redirector) | **Sackgasse**: SingStar lädt über Fios2 und damit an AFR vorbei |
| PS3 | lose Dateien in `/dev_hdd0/FileSystem/Export/` plus XML-Songlisten, kein Paket nötig |
| Latenz | PS3 ~40 ms, PS4 nicht unter ~60 ms – ein Grund, die PS3 zu bevorzugen |

## PS4: Wie SingStar Songs lädt

- `app0` enthält **keine** Songs. Alle Songs sind DLC-Pakete unter `/user/addcont/CUSA00033/<LABEL>/ac.pkg`.
- Das Spiel fragt die installierten DLCs über `sceAppContentGetAddcontInfoList` ab, hängt neue Pakete als
  `/addcont0` bzw. `/addcont1` ein und liest `Prod_Sku_<SKU>/config.xml` usw.
- Pro Paket entsteht ein Cache in `download0/song_covers/Prod_Sku_<SKU>/`.
- Die Songliste steht in einer LevelDB `download0/songdb/`: `SA08<id>.0` (JSON), Indizes `AA08<ARTIST>.<TITLE>~<id>`,
  `AT08…`, `AR08<Jahr>.<id>`. Lesen mit `tools/leveldb_log.py` und `tools/leveldb_table.py`.
- Installierte DLCs stehen zusätzlich in `/system_data/priv/mms/addcont.db`. Die installierte `ac.pkg` ist
  byte-identisch mit dem gebauten Paket.
- Lizenzen (`entitlement.db`) sind für eigene Pakete nicht nötig.
- Die Spielordner (`download0`, `savedata*`, `addcont0/1`) sind nur bei laufendem Spiel unter
  `/mnt/sandbox/CUSA00033_000/` erreichbar. GoldHEN muss vor SingStar gestartet sein.

### Paket-Label ↔ Song-ID (wichtigste Regel)

SingStar liest die Song-ID aus dem **Paket-Label**: Zeichen 4–6 des 16-stelligen Labels als Basis-36-Zahl.

| Label | Zeichen 4–6 | Song-ID |
|---|---|---|
| `130U9X0000000000` | `U9X` | 39237 |
| `130YQ70000000000` | `YQ7` | 45007 |

- Steht die ID schon in der Song-DB, wird das Paket übersprungen. Download-Songs, deren ID zu keinem Paket passt,
  werden beim Start aus der Song-DB gelöscht. Passen Label und Song nicht zusammen, verschwinden Songs also wieder.
- Song-IDs müssen ≤ 46655 (`ZZZ`) sein. Eigene Songs bekommen **45xxx** (`tools/songid.py`).
- Label = `130` + Basis-36(ID) + `0000000000`, Ordner im Paket `Prod_Sku_130XXX`. `build_dlc.py` prüft das.

### Weitere Regeln für PS4-Pakete

1. **Ein Song pro Paket** (folgt aus der Label-Regel). Bei mehreren Songs zeigen alle die Vorschau des letzten.
2. **Duett-Aufteilung ist Pflicht:** `melody_1.xml` braucht Zeilen mit `Singer="Solo 1"` **und** `"Solo 2"`, auch
   bei Solo-Songs, sonst stürzt Battle-Duett ab. Die Konverter teilen an den PTM-Marken auf. Wie bei offiziellen
   Songs (338 von 340 mit Aufteilung) singen im letzten Abschnitt beide (`Group`), und die Schlusspause steht in einem
   eigenen Satz (555 von 556). Seit 30.11.; vermutete Ursache der restlichen Duett-Abstürze bei UltraStar-Songs, die
   vorher auf einem Solo-Abschnitt endeten (auf der Konsole noch zu bestätigen, Songs neu bauen).
3. Keine Song- oder Interpreten-IDs doppelt vergeben.
4. Vorschauvideos müssen H.264 sein (MPEG-4 Part 2 der PS3 bleibt schwarz).
5. Paketdateien nur unter vollem Namen `EP9000-CUSA00033_00-<LABEL>.pkg` installieren – ein umbenanntes Paket hat
   beim Installieren einen Absturz der Konsole ausgelöst.
6. Das Spiel beendet einen Song, wo die Melodie endet. Die Konverter hängen deshalb eine Schluss-Pause bis zum
   Videoende an.

### Pakete installieren, austauschen, entfernen

- **Installieren:** nach `/data/pkg/` hochladen, im GoldHEN-Menü mit dem Paket-Installer installieren (ganzer
  Ordner auf einmal). Pakete lassen sich bei laufendem SingStar installieren.
- **Austauschen:** Spiel schließen, neue `.pkg` mit gleichem Label per FTP über `/user/addcont/CUSA00033/<LABEL>/ac.pkg`
  schreiben. Die Song-ID muss gleich bleiben.
- **Entfernen:** im Spiel unter Einstellungen → Songs löschen. Das entfernt Paket, `addcont.db`-Zeile, Cache und
  Song-DB-Einträge sauber.
- Der Remote Package Installer hat nicht funktioniert (Fehler 0x80991404/0x80990015).

## PS4: Songs ohne PKG (Disc-Pack)

Das PS4-Spiel enthält den kompletten Disc-Song-Lader der PS3-Fassung. Er sucht `Pack0.psarc`, `Pack1.psarc` … in
`/app0/` – die Download-Fassung hat dort keine.

- Ein **GoldHEN-Spielpatch** (Plugin `game_patch.prx`, Plugin-Lader in GoldHEN eingeschaltet) lenkt den Pfad auf
  `/download0/` um. Andere Ziele (`/data`, `/av_contents`) lädt Fios2 nicht.
- Das Archiv ist ein PSARC mit dem Layout `filesystem/export/…` im PS3-Export-Format (`config.xml`, `songs_N_0.xml`,
  `acts`, `covers`, `textures`, `<id>/melody/video/preview`). Erzeugt von `tools/ps4_discpack.py` / `tools/psarc.py`.
- Disc-Songs erscheinen unter dem Filter „Songs auf Disc“ und stehen in der Song-DB unter `SB08<id>`. Nicht mehr
  gefundene Disc-Songs entfernt das Spiel beim nächsten Start.
- **1-GiB-Grenze:** `download0` ist ein festes Image (`download0.dat`, 1 GiB). Jede Änderung an
  `DOWNLOAD_DATA_SIZE` lehnt das System ab („Daten sind defekt“).
- **Lösung per Symlink:** `download0.dat` ist ein unverschlüsseltes UFS2. `download0/Pack0.psarc` wird zu einem
  Symlink auf `/av_contents/video/ss/Pack0.psarc` (= `/user/av_contents/video/ss/`, große Benutzerpartition, jederzeit
  per FTP erreichbar). Den Symlink legt die Payload `tools/payload/dl0link.elf` direkt auf der PS4 an (an den GoldHEN-BinLoader, Port 9090;
  die rohe `.bin` lehnt GoldHEN ab) – der Manager und `tools/ps4_install.py` senden sie selbst. Alternativ am PC über
  das Image (`tools/ufs_symlink.py`, `tools/dev/dl0_link.py`). Wird `download0` neu angelegt, muss der Symlink neu gesetzt werden.

## PS4: Fehlerdialog beim Start

Ohne PSN-Server zeigt SingStar beim Start „Ein Fehler ist aufgetreten (SU-41766-4)“ bzw. NW-31201-7. Der Patch
„No online check error at startup“ (`tools/no_online_check.py`, auch im Manager) lässt das Öffnen des
System-Fehlerdialogs fehlschlagen (`sceErrorDialogInitialize` → nop, `sceErrorDialogOpen` → `mov eax,1`).
Nebenwirkung: SingStar zeigt gar keine System-Fehlerdialoge mehr.

## PS3: Songs schreiben

- Pro Song ein Ordner `Export/<id>/` mit `melody_4.xml` (+ `melody.xml`), `video.mp4` (H.264 + AAC, **max.
  1280×720** – 1080p bleibt schwarz) und `preview.mp4` (368×208, MPEG-4 Part 2 „mp4v“ + AAC, 30 s).
- Dazu Einträge in `songs_4_0.xml`, `acts_4_0.xml`, `covers.xml` + `textures/page_<id>.jpg` (256×256) und **jeder
  Song im Carousel** von `songlists_4.xml`.
- Lautheit: offizielle PS3-Songs −4,7 … −22,6 LUFS (Median ≈ −9,5) → StarDex nimmt −10 LUFS (PS4: −12).
  Angleichung mit **einer festen Verstärkung** pro Song (`tools/loudness.py`), Spitzen fängt ein kurzer Limiter
  (höchstens 3 dB). Leise Songs mit hohen Spitzen bleiben deshalb unter dem Ziel. ffmpegs `loudnorm` wird nicht
  mehr benutzt: Es schaltet trotz `linear=true` still in den dynamischen Modus, sobald die Spitzen keinen Platz
  lassen, und regelt dann alle paar Sekunden nach (hörbares Pumpen, bei „The Hanging Tree“ bis 25 dB).
  Ändert sich die Angleichung so, dass neue Fassungen anders klingen, `REV` in `tools/loudness.py` erhöhen und in
  `NOTES` begründen: StarDex markiert dann alle älteren Fassungen (PS4, PS3, MiSTer mit Lautheit) als veraltet.
- Videoqualität (`manager/mediacheck.py`): StarDex misst jedes Quellvideo einmal im Hintergrund (Größe, Bitrate,
  Sony-Original = MP4 von GPAC oder umgewandelt = ffmpeg/x264) und merkt es sich in `stardex/media_quality.json`.
  Offizielle PS3-Videos haben ~10 000 kbit/s, Toolbox-Kopien oft nur 30–500. Eine **umgewandelte** Kopie in der
  PS3-Bibliothek macht automatisch einer deutlich besseren Quelle Platz (z. B. der PS2-Disc, die sonst übersprungen
  wird); auf der PS3 gilt eine solche Kopie als veraltet, sobald die PS3-Fassung aus einer anderen Quelle (Master)
  kommt – wie ein PS4-Paket aus einer anderen Quelle. Sony-Originale bleiben immer. Schwache UltraStar-Videos mit
  besserer Alternative stehen nur als Hinweis in den Baustellen (Master-Quelle wählt man selbst).
- webMAN-FTP ist schnell überlastet („421 Could not create socket“). StarDex wiederholt mit neuer Verbindung, liest
  und schreibt die PS3 nur auf Knopfdruck und ändert die Listen einmal pro Auftrag (Sicherung → Zusammenführen →
  XML-Prüfung → Upload → Zurücklesen).
- Die Song-DB der PS3 (`/dev_hdd0/game/BCES00011SINGSTARFAMILY/USRDIR/songdb`) wird aus dem Export-Ordner aufgebaut.

## UltraStar → SingStar

- Umrechnung (gegen die SingStar Toolbox geprüft): Tempo = BPM/2, 1 UltraStar-Beat = 1 Tick, MidiNote = 60 + Ton,
  `*` Bonus, `F` FreeStyle, `R`/`G` Rap, `#GAP` als Vorlauf in ganzen Ticks.
- Silbentrennung aus den UltraStar-Leerzeichen (` -` nur innerhalb eines Wortes). Typografische Zeichen → ASCII.
- Lautheit nach EBU R128, Spitzen ≤ −1,5 dBTP.
- Video: H.264 yuv420p bis 1080p wird übernommen, sonst neu kodiert (H.264 High, 25 fps); `#VIDEOGAP` erzwingt
  Neukodierung. Ohne Video: Cover als Standbild.
- Vorschau/Medley-Start: `#MEDLEYSTARTBEAT` → Refrain-Zeit aus einer PS3-Bibliothek (falls vorhanden) → eigene
  Refrain-Erkennung (häufigster Textblock) → ein Drittel der Songlänge.
- Rap: Rap-Noten bekommen `FreeStyle="Yes" Rap="Yes"`, eine Tonhöhe pro Zeile, Prüfpunkte an Wortanfängen und
  `GAMEPLAY Rap` / `<RAP>`-Block in den Metadaten. Unmarkierter Rap wird für Songs in `rap_songs.json`
  (`{"Interpret - Titel": true}`) erkannt (`tools/rap_detect.py`).
- Dateien: `#MP3`/`#AUDIO`, `#VIDEO`, `#COVER` werden auch nach der Typografie-Umwandlung verglichen (der Tag
  „Can't“ findet „Can’t.mp3“). Ohne Treffer gilt die erste passende Datei, aber nie `[Instrumental]`/`[Vocals]`
  oder die Ziele von `#INSTRUMENTAL`/`#VOCALS`.
- Genre: Der Genre-Filter im Spiel kennt nur Pop, Rock, RnB, IndieAlt, Duet, Rap, Soundtrack, Other.
  `singstar_genre()` ordnet freie `#GENRE`-Angaben zu (Hip-Hop → Rap, Soul → RnB, Grunge/Alternative → IndieAlt,
  Metal/Punk → Rock, Musical → Soundtrack, Schlager/Dance → Pop, Unbekanntes → Other, leer → Pop). Die .txt bleibt.
- Interpreten-Art: `#PERFORMANCETYPE` (MALE_SOLO, FEMALE_SOLO, MIXED_GROUP, MALE_GROUP, FEMALE_GROUP);
  ohne den Tag `--performance-type` (MALE_SOLO).
- Noch nicht unterstützt: UltraStar-Duette `P1`/`P2`, `#RELATIVE`.

### Eingang für neue Songs

`<Bibliothek>/quellen/eingang` (Speicherort „Eingang für neue UltraStar-Songs“) nimmt Song-Ordner, Ordner mit
Song-Ordnern und `.zip`-Dateien an, etwa aus dem Song Studio. Reiter „Einlesen“ → „Eingang prüfen“ zeigt je Song,
welche Dateien, welches SingStar-Genre und welche Interpreten-Art der Konverter nimmt, außerdem Fehler und Warnungen.
Ein Ordner, der sich in den letzten 10 s geändert hat, gilt als „wird noch geschrieben“. „Übernehmen“ verschiebt den
Song nach `quellen/ultrastar`. Gibt es „#ARTIST - #TITLE“ schon, wird der Ordner ersetzt: Die alte Fassung kommt nach
`stardex/backups/ultrastar/`, die Song-ID bleibt, gebaute Fassungen gelten als veraltet (Quelle geändert).
Bauen und Übertragen nur, wenn angehakt (`manager/inbox.py`, `/api/inbox`, `/api/inbox/take`).

## Gesangsreduktion (ADRS)

SingStar kann die Originalstimme absenken („Stimmreduzierung“), wenn die Melodie `<ADRS>`-Einträge hat (Stereoposition,
Breite, Frequenzband). Sonys Werte sind redaktionell gewählt und lassen sich nicht aus dem Mix ableiten.

- StarDex setzt ADRS nur bei geeigneten Songs: Azimuth 0, Breite 0,15, Band 312,5–3125 Hz, SoftSupression 0.
- Ob ein Abschnitt reduziert wird, entscheidet eine Demucs-Gesangsspur (`tools/adrs_auto.py`); Eignung messen
  `tools/adrs_fit.py` / `tools/adrs_us_scan.py`.
- Bei PS2-Songs dient die echte Gesangsspur der Disc als Grundlage.

## Favoriten und Statistik

- PS3 und PS4 nutzen dasselbe Backend: pro Benutzer LevelDBs `pinDB` (Favoriten), `songstatsdb`, `chartsdb`.
- Ein Favorit = 5 Schlüssel in `pinDB`: `SI00<id>.0`, `AI00<artistKey>.<id>`, `TI00<titleKey>.<id>`,
  `RI00<Jahr>.<id>`, `DPI0<pinnedDate>.<id>`.
- PS4: bei laufendem Spiel eine neue LevelDB-Logdatei mit hoher Nummer in `download0/<user>/pinDB/` legen und
  SingStar neu starten – das Spiel spielt sie ein (`tools/dev/ps4_favs.py`).
- PS3: Daten liegen unverschlüsselt in `/dev_hdd0/game/BCES00011SINGSTARFAMILY/USRDIR/` und sind jederzeit per FTP
  lesbar.

## MiSTer: StarCore-Karaoke

Format: `karaoke-mister/docs/mister_song_format.md` (Formatversion 1). Umgewandelt wird nur am PC, der MiSTer
dekodiert nur.

- SingStar-Songs (`tools/ss_to_us.py`): 1 Tick = 1 UltraStar-Beat, `#BPM` = Tempo × Ticks pro Viertel / 4,
  Tempowechsel über die absolute Zeit; `#AUDIO`/`#VIDEO` = `video.mp4` (Ton steckt im Video), `#VIDEOGAP:0`. Zwei
  `<TRACK>`s → `P1`/`P2`. Wortgrenzen nach gehaltenen Noten: SingStar schreibt vor `"-"` immer `" -"` (10 450 Fälle),
  ob das Wort weitergeht oder nicht („gla -“ „-“ „cial“ / „I -“ „-“ „love“). Getrennt wird nur, wenn beide Teile
  bekannte Wörter sind und die Verbindung keins ist; Wortschatz aus den UltraStar-Texten und den eindeutigen Wörtern
  der offiziellen Melodien (`data/ss_vocab.json`, ohne Toolbox-Songs mit kaputter Silbentrennung).
- Ein Song bleibt ein UltraStar-Ordner. Neben die unveränderte `.txt` kommen `<stem>.mister.mpg` (aus `#VIDEO`) und,
  wenn das Audio nicht MP3/Ogg Vorbis ist, `<stem>.mister.ogg`. Der MiSTer sucht Audio in der Reihenfolge
  `.mister.ogg` → `.mister.mp3` → Originaldatei, Video `.mister.mpg` → Original-`.mpg`.
- Video: `-f mpeg` (MPEG-1 System Stream, nicht `vob`), `mpeg1video`, 640×360 eingepasst mit schwarzen Rändern,
  `yuv420p`, `-qmin 2 -b:v 4500k -maxrate 6500k -bufsize 4000k -g 15 -bf 2` und
  `-mbd rd -trellis 2 -cmp 2 -subcmp 2 -dia_size 2 -sws_flags lanczos` (seit 07.12.; ältere Videos ohne
  gespeicherte Einstellungen, bis 2,5 Mbit/s, bleiben gültig und werden nicht neu umgewandelt), keine Tonspur. Bildrate: 23,976/24/25/
  29,97/30 bleiben, 50/59,94/60 werden halbiert, alles andere 30. Ohne Bitrate-Obergrenze erreichen unruhige Clips
  10+ Mbit/s, das schafft der ARM nicht.
- **Videoprofile** (`tools/video_profiles.py`, ein Eintrag je Geräteart): `mister` = Werte oben, `mister-low` =
  `-qmin 4 -b:v 1800k -maxrate 2500k -bufsize 1835k`. Eigene Spitzenbitrate (500–6500 kbit/s): Durchschnitt und Puffer
  im gleichen Verhältnis. Am Gerät stehen `video_profile` und `video_peak`. `mister` liegt im Song-Ordner, andere
  Profile unter `<MiSTer-Fassungen>/_profile/<profil>/<song>/`. `stardex_mister.json` hält je Video Einstellungen,
  Profil und gemessene Spitze fest, `mister_<gerät>.json` die zuletzt übertragenen Einstellungen: daraus ergibt sich
  „veraltet“ nach einem Wechsel, in beide Richtungen.
- **Gemessene Spitze** = größte Datenmenge in 1 s (Paketgrößen aus ffprobe). Sie darf über `-maxrate` liegen, weil der
  Puffer dazukommt: Miike Snow – Burial 6028 (`mister`) und 4085 kbit/s (`mister-low`), das ruhige Aquarius 979. Nur
  wenn die gemessene Spitze des Standardvideos höchstens `-maxrate` beträgt, nutzt ein anderes Profil es mit.
- Tests: `python -m unittest discover tests` (braucht ffmpeg).
- Geprüft wird wie auf dem MiSTer: Pack-Header `00 00 01 BA` mit MPEG-1-Kennung, Sequence Header 640×360 mit
  Frame-Rate-Code 1–5, keine MPEG-2-Sequence-Extension. ffprobe zeigt bei diesen Dateien oft die doppelte Bildrate an;
  maßgeblich ist der Frame-Rate-Code.
- Ogg nur als reines Ogg Vorbis mit einer Spur: Dateien mit eingebettetem Cover oder Opus kann der MiSTer nicht
  dekodieren, sie werden zu `<stem>.mister.ogg`. Ohne Video zeigt StarCore einen Visualizer.
- Audio und Zeitachse werden nie verändert (`#GAP`, `#VIDEOGAP` beziehen sich auf die Originaldatei). Pro Ordner
  geht nur die `.txt` auf den MiSTer, die StarDex auch sonst verwendet (erste nach Namen); Varianten wie
  `*_BPMfix.txt` würden den Song sonst doppelt anzeigen.
- Übertragung per FTP (ProFTPD, Anmeldung als root; anonym sieht man nur einen leeren Bereich). Upload nach
  `/media/fat/games/.stardex-tmp/<Ordner>`, unveränderte Dateien (gleiche Größe und Zeit, per `MFMT` gesetzt) werden
  aus dem alten Ordner herübergeschoben, dann `RNFR`/`RNTO` in den Songordner. Ordnernamen werden für exFAT bereinigt;
  ungültige Dateinamen in der `.txt` sind ein Fehler, weil die `.txt` nicht geändert werden darf.
- FTP kann keine Befehle ausführen. Für den Neustart (`starcore.sh`, ~2–12 s), `starcore --scan` und `df` nutzt
  StarDex das `ssh.exe` von Windows mit demselben root-Passwort (über `SSH_ASKPASS`, das Passwort steht in keiner
  Datei und auf keiner Kommandozeile). Ein Schlüssel lässt sich nicht hinterlegen: das Root-Dateisystem des MiSTer
  (`/root/.ssh`) ist schreibgeschützt. Eine Übertragung startet nie automatisch, weil der Neustart einen laufenden
  Song beendet.

## Werkzeuge

| Datei | Zweck |
|---|---|
| `tools/us_to_ps4.py` | UltraStar-Ordner → PS4-Paketordner (Label/ID, Lautheit, Vorschau, Refrain, Duett-Aufteilung, Medley, Rap, ADRS) |
| `tools/ps3_to_ps4.py` | PS3-Export → PS4-Paketordner |
| `tools/ps2_to_ps4.py`, `tools/ps2pak.py` | PS2-Disc → PS4-Paketordner (IPU-Video, MIB-Ton, Cover, ADRS) |
| `tools/to_ps3.py` | PS3-Fassung aus UltraStar, PS2, PS3-Disc oder PS4-Paket |
| `tools/build_dlc.py`, `tools/songid.py` | Paketordner → `.pkg` (mit Label-Prüfung), Label ↔ Song-ID |
| `tools/singstar_pkg.py`, `tools/singstar_pack.py`, `tools/ps4_install.py` | eigenständige Werkzeuge des Weitergabe-Pakets (`tools/make_release.py`) |
| `tools/ps4_discpack.py`, `tools/psarc.py` | Disc-Pack (`Pack0.psarc`) bauen, Patch-XML schreiben |
| `tools/payload/`, `tools/ufs_symlink.py`, `tools/dev/dl0_link.py` | Symlink in `download0` anlegen (PC oder PS4) |
| `tools/no_online_check.py` | Patch gegen den Fehlerdialog beim Start |
| `tools/disc_import.py` | PS3-/PS2-Disc-Abbilder einlesen (scee_london, 7-Zip) |
| `tools/batch_us.py`, `tools/batch_ps3.py`, `tools/batch_ps2.py` | Gesamtdurchläufe → Pakete + Bericht (`--only`, `--upload`) |
| `tools/ps4_pins.py`, `tools/dev/ps4_favs.py`, `tools/leveldb_*.py` | Favoriten und Song-DB (LevelDB) lesen/schreiben |
| `tools/adrs_*.py`, `tools/rap_detect.py`, `tools/dev/vocal_adrs.py` | Gesangsreduktion, Rap-Erkennung |
| `tools/dev/ebootdis.py`, `xref.py`, `nid.py`, `imports.py` | `eboot.bin` untersuchen |
| `tools/dev/remote/ps4ctl.py` | PS4-Fernsteuerung für Entwicklung und Tests (SingStar starten/beenden, Bild, Tasten) |
| `tools/local_config.py` | liest IPs und Ordner aus `manager/config.json` |
