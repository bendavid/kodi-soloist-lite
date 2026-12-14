![Soloist Lite](assets/banner.png)

# Soloist Lite

[English](README.md) · **Deutsch**

Soloist Lite macht Kodi unter Linux zu einem Spotify-Connect-Gerät. Wähle in
der Spotify-App **Kodi** aus. Kodi spielt die Musik ab und zeigt Titel,
Interpret und Cover. Das Add-on startet und beendet [Spotify Soloist](https://developer.spotify.com/documentation/soloist)
direkt. Es braucht weder Docker noch einen systemd-Dienst oder LibreELEC.

Soloist Lite ist ein unabhängiger Fork von [Soloist für Kodi](https://github.com/willheisenberg/kodi-soloist)
und steht in keiner Verbindung zu Spotify. Das Add-on lädt den proprietären
Client auf deinem Gerät direkt von Spotify herunter. **Soloist hat dieselben
Rechte wie Kodi. Läuft Kodi als root, läuft auch Soloist als root.** Damit
hat Soloist Zugriff auf dieselben Dateien und Geräte.

## Installation

1. Prüfe die [Voraussetzungen](#voraussetzungen). Deaktiviere gegebenenfalls
   zuerst das ursprüngliche Soloist-Add-on. Beide verwenden standardmäßig
   denselben Steuerungsport.
2. Erstelle mit einem Spotify-Premium-Konto im [Soloist-Dashboard](https://developer.spotify.com/dashboard/soloist)
   einen persönlichen API-Key. Eine [Anleitung](https://developer.spotify.com/personal/documentation/soloist/tutorials/getting-started)
   findest du bei Spotify.
3. Lade die [ZIP-Datei des Soloist Lite Repository](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/repository.soloist.lite/repository.soloist.lite-1.0.0.zip)
   herunter. Aktiviere in Kodi **Einstellungen → System → Addons → Unbekannte
   Quellen** und wähle die Datei unter **Addons → Aus ZIP-Datei installieren**.
4. Installiere **Aus Repository installieren → Soloist Lite Repository →
   Dienste → Soloist Lite**. Kodi installiert **Soloist Lite InputStream**
   passend zur CPU und Kodi-Version als Abhängigkeit und aktualisiert beide Add-ons.
5. Öffne **Programm-Addons → Soloist Lite → Soloist-API-Key eingeben**. Nach
   der Eingabe startet der Dienst automatisch. Wähle in der Spotify-App im
   selben Netzwerk das Gerät **Kodi** aus.

Installiere bei einer manuellen Installation zuerst die [passende InputStream-ZIP-Datei](native/README.md#downloads)
und dann die [ZIP-Datei des Dienstes](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.6.0.zip).
Wenn deinem System libatomic fehlt, installiere zusätzlich das [optionale libatomic-Add-on](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/tools.libatomic/tools.libatomic-1.0.0.zip).
Wähle anschließend im Programm-Add-on **Start erneut versuchen**.

## Voraussetzungen

- Linux mit Kodi 21 Omega oder Kodi 22 Piers. Die Wiedergabe wurde mit Kodi
  21.3 auf x86-64 getestet. Das Kodi-Profil muss die Ausführung
  heruntergeladener Programme erlauben.
- x86-64, ARM64 oder ARMv7 Hard-Float mit glibc. Die für diese Version
  geprüften Linux-Builds von Soloist benötigen mindestens glibc 2.38.
  Die Anforderungen können sich mit neuen Builds ändern.
- PulseAudio oder PipeWire mit `pipewire-pulse` für den Kodi-Benutzer.
  Das Add-on benötigt `pactl` mit JSON-Ausgabe. Mit `pw-cli` kann Soloist Lite
  unter PipeWire die interne Audioausgabe anlegen, ohne dass Kodi 21 die
  Ausgabegeräte neu einliest. Unter PulseAudio oder wenn das direkte Anlegen
  nicht möglich ist, verwendet das Add-on `module-null-sink`.
  Für 32-Bit-Float oder 24 Bit muss `parec` oder `pacat` installiert sein.
  Viele Distributionen liefern diese Programme im Paket `pulseaudio-utils`.
  Für 16-Bit-RTP ist `module-rtp-send` erforderlich.
- Falls Soloist `libatomic.so.1` benötigt, prüft der Linux-Loader zuerst
  die Systembibliotheken. Bei Bedarf bietet Kodi die Installation von
  [tools.libatomic](tools.libatomic/README.md) an. Nur Soloist erhält den
  zusätzlichen Bibliothekspfad. Systemdateien und die Umgebung von Kodi
  bleiben unverändert. Das Add-on liefert keine neuere glibc mit.

## Audio und Wiedergabe

### Spotify-Einstellungen

Unter **Allgemein** ist die **Bevorzugte Streaming-Qualität** standardmäßig
auf **Verlustfrei** eingestellt. [Mit Premium unterstützt Soloist Musik mit bis zu 24 Bit und 44,1 kHz](https://github.com/spotify/soloist#features).
Je nach Konto, Titel und Verbindung kann Spotify eine niedrigere Qualität
liefern. Zur Auswahl stehen auch **Sehr hoch**, **Hoch** und **Normal**.
Das in Kodi angezeigte PCM-Format gibt keinen Aufschluss über die Qualität
der Quelle.

**Qualität bei langsamer Verbindung automatisch reduzieren** (`audio.allow_downgrade`)
ist standardmäßig deaktiviert. Soloist Lite fordert Soloist auf, bei langsamer Verbindung die
bevorzugte Qualität beizubehalten. Aktiviere die Option, wenn die Wiedergabe
zum Puffern pausiert. Ob verlustfreie Wiedergabe verfügbar ist, hängt weiterhin
von Konto und Titel ab.

**Lautstärke normalisieren** ist standardmäßig aktiviert. Soloist gleicht
die Lautstärke verschiedener Titel auch bei 100 % und bei verlustfreier
Wiedergabe an. Deaktiviere die Option, um die ursprünglichen
Lautstärkeunterschiede zu erhalten.

Die **Anfangslautstärke** beträgt standardmäßig **100 %**. Bei **Automatisch**
startet das Add-on Soloist ohne `--initial-volume`. Soloist wählt dann selbst
den Pegel. Dieser kann von der zuletzt verwendeten Lautstärke abweichen.
Wähle **0 %**, um stumm zu starten.

**Lautstärke immer auf 100 % halten** hat Vorrang vor der Anfangslautstärke
und setzt Änderungen aus der Spotify-App zurück. Beide Einstellungen sind von
der Normalisierung und der Kodi-Lautstärke unabhängig. Beim Update von 1.1.0
steigt der Standardwert von 80 % auf 100 %. Selbst gewählte Werte bleiben
erhalten.

Soloist Lite setzt Qualität und Normalisierung vor jedem Start des Clients
auch für bestehende Konten. Diese Soloist-Einstellungen sind undokumentiert
und können sich mit künftigen Versionen ändern.

### Cover bei der Wiedergabe

Soloist Lite lädt das hochauflösende Cover, sobald Soloist die Bildadresse
übermittelt. Enthält die Warteschlange ein Cover für den nächsten Titel,
bereitet das Add-on es vorab vor. Die Musik startet unabhängig davon. Beim
ersten Titel oder nach einem Titelsprung kann es daher kurz dauern, bis das
Cover erscheint. Ist die große Version nicht verfügbar, verwendet das Add-on
das von Soloist gelieferte Cover.

Während der Wiedergabe erscheint das vollständige Cover mittig auf einem
schwarzen Hintergrund, der zum Bildschirmformat passt. Das Vorschaubild
bleibt unverändert. Das Add-on verwendet dafür Kodis temporäres Verzeichnis
und Pillow (`script.module.pil`). Änderungen am Skin oder an der Datei
`advancedsettings.xml` sind nicht nötig. Ohne Pillow bleibt das Vorschaubild
verfügbar. Falls der Skin den Hintergrund vergrößert oder ersetzt, deaktiviere
die Fanart-Animation oder die Diashow, um das ganze Cover zu sehen.

### Audioausgabe

**Automatisch** übernimmt die PCM-Abtastrate, die Soloist an den Audioserver
schickt. Das Add-on reagiert auf Änderungen der Audiostreams und liest das
Format über `pactl` aus. Die Abtastrate wird unabhängig von den
Diagnosemeldungen von Soloist ermittelt. Wenn Soloist die Abtastrate bereits
geändert hat, ist die ursprüngliche Rate hier nicht mehr verfügbar. Bei einem
Wechsel konfiguriert Kodi den Audiodecoder neu. Die Wiedergabesitzung
bleibt geöffnet. Dabei kann eine kurze Pause entstehen.

Unter PipeWire bleibt bei einem Wechsel der Abtastrate derselbe virtuelle
Ausgang (`soloist_lite`) aktiv. Im automatischen Modus fordert Soloist mit
`node.force-rate=0` die Abtastrate des Streams für den PipeWire-Graphen an.
Auch das Aufnahmeprogramm fordert die erkannte Rate an. Wenn PipeWire sie
übernimmt, entfällt bei 44,1 kHz der Umweg über 48 kHz. Bei einer festen
Abtastrate wird der gewählte Wert angefordert. Die Anforderung gilt für den
verbundenen Graphen. Die globalen Einstellungen des Audioservers bleiben
unverändert. Ein eigenständiger PulseAudio-Server verwendet weiterhin einen
eigenen Ausgang pro Abtastrate.

Standardmäßig überträgt Soloist Lite das Stereosignal mit
**32-Bit-Gleitkommapräzision** über einen privaten Unix-Socket direkt
an `inputstream.soloist`. Das native Add-on puffert beim Start etwa
250 ms. Kodi puffert zusätzlich. Daher kann der nächste Titel schon
angezeigt werden, bevor er zu hören ist. Bei einem längeren Aussetzer
verwendet das Add-on für den Rest der Wiedergabe den Livestream-Puffer.

Die Zeitanzeige folgt der Position und Titeldauer von Soloist. Beim
Spulen in Kodi sendet das Add-on die neue Position an Soloist. Beim
Spulen oder Titelwechsel in Spotify wird die Zeitanzeige in Kodi direkt
aktualisiert. Während einer Pause verwirft der Dienst die aufgenommenen
Daten, damit sich keine Stille im Puffer ansammelt.

Schlägt die native Wiedergabe fehl, wechselt der Dienst für den Rest der
Sitzung auf **24-Bit-RTP** über localhost. Bei RTP öffnet Kodi den Player
bei einem Wechsel der Abtastrate neu. Spulen in Kodi ist dann nicht möglich.
Fehlt das Aufnahmeprogramm oder schlagen beide Aufnahmeversuche fehl,
sendet der Audioserver **16-Bit-RTP**. Unter **Erweitert** kannst du
diese Modi auch direkt auswählen.

- Deaktiviere **32-Bit-Float-InputStream bevorzugen** für 24-Bit-RTP.
- Deaktiviere **Audio mit hoher Präzision verwenden** für 16-Bit-RTP.
  Eine bestehende Auswahl von 16 Bit bleibt beim Update erhalten.

Audioserver, Kodi und Ausgabegerät können die Abtastrate weiterhin ändern.
Wenn dein Receiver den Wechsel unterstützt, versuche in den Audioeinstellungen
von Kodi **Beste Übereinstimmung**. Für Geräte mit Problemen beim Umschalten
stehen **44,1 kHz** und **48 kHz** als feste Werte zur Verfügung. Eine
bitgenaue Ausgabe ist nicht garantiert.

- Stopp in Kodi pausiert Spotify. Pause und Fortsetzen funktionieren auch
  in Kodi, wenn der Player das für Livestreams unterstützt. Andernfalls
  schließt das Add-on beim Pausieren in Spotify den Stream und öffnet
  ihn beim Fortsetzen in Spotify erneut.
- Startest du in Kodi einen anderen Inhalt, pausiert Spotify. Die Option
  **Laufende Kodi-Wiedergabe nicht unterbrechen** schützt eine bereits
  laufende Wiedergabe.
- Der Gerätename ist standardmäßig **Kodi**. Du kannst ihn unter
  **Allgemein** ändern.
- Im Programm-Add-on kannst du den Status abfragen, das Gerät freigeben,
  den API-Key ändern und die Einstellungen öffnen. Bei Änderungen der
  Einstellungen startet der Client neu.

## Betrieb und Fehlersuche

Das Profil liegt unter `special://profile/addon_data/service.soloist.lite/`.
Die verdeckte Eingabe speichert den Schlüssel in der Datei `api_key` mit
Zugriff nur für den Eigentümer. Du kannst sie auch mit den Rechten `0600`
selbst anlegen. Fehlt die Datei, liest der Dienst unter LibreELEC auch
`/storage/.config/soloist/api_key`. Der Schlüssel gelangt über die
Standardeingabe zu `soloist setup-api-key`. Schütze das Profil und seine
Sicherungen einschließlich der Zugangsdaten in `runtime/state`.

Der Dienst lädt den Client beim ersten Start herunter und aktualisiert ihn
beim nächsten Start nach sieben Tagen oder bei Ablauf des Builds. Der
Audio-Cache ist standardmäßig auf 500 MB begrenzt. Suche bei Problemen in
`kodi.log` nach `service.soloist.lite:` und prüfe `pactl -f json info` als
Kodi-Benutzer. Vergleiche während der Wiedergabe die Einträge `Soloist input`
und `Kodi input` für Abtastrate und Sampleformat.

WebSocket (24879) und optionales RTP (23433) verwenden localhost. Bei
nativer Wiedergabe bleibt der RTP-Port ungenutzt. Stelle für
[PartyQueue](https://github.com/willheisenberg/KodiMediaBot) den Absenderfilter
auf `service.soloist.lite` um. Erkennt ein Client die Wiedergabe an
`soloist.sdp` oder am RTP-Port, deaktiviere **32-Bit-Float-InputStream bevorzugen**.
Das Add-on sendet vor der Wiedergabe `Other.soloist_takeover` und akzeptiert
`soloist_release` über `JSONRPC.NotifyAll`. Der aufrufende Client stoppt oder
ersetzt anschließend den Stream in Kodi. Der Spotify-Benutzername steht
unter `Window(Home).Property(soloist.user)` zur Verfügung.

## Entwicklung

Die Tests benötigen pytest und Pillow. Bei Änderungen am Python-Code
verwenden die Paketskripte die Bibliotheken aus den veröffentlichten
ZIP-Dateien. Nach Änderungen am nativen Code müssen die
[Bibliotheken neu gebaut werden](native/README.md#building).

```sh
./scripts/build-zip.sh    # einzelne ZIP-Dateien in dist/
./scripts/build-repo.sh   # Kodi-Index, Grafiken und ZIP-Dateien in repo/
python3 -m pytest -q
ruff check .
```

Für ein Update die Version in der jeweiligen `addon.xml` erhöhen, das
Repository neu bauen und `repo/` zusammen mit dem Quellcode auf `main`
veröffentlichen. Die Tests vergleichen die Pakete mit dem Quellcode und
prüfen die Hashwerte der Bibliotheken.

Das Add-on steht unter der [GPL-2.0-only](LICENSE). Die Weiterleitung über
PulseAudio und RTP stammt aus dem [librespot-Add-on von LibreELEC](https://github.com/LibreELEC/LibreELEC.tv/tree/master/packages/addons/service/librespot).
Das separate [libatomic-Add-on](tools.libatomic/README.md) enthält seine eigene
Lizenz, die GCC Runtime Library Exception und Hinweise zum Quellcode.
