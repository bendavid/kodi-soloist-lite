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
   zuerst das ursprüngliche Soloist-Add-on. Beide verwenden dieselben Ports.
2. Erstelle mit einem Spotify-Premium-Konto im [Soloist-Dashboard](https://developer.spotify.com/dashboard/soloist)
   einen persönlichen API-Key. Eine [Anleitung](https://developer.spotify.com/personal/documentation/soloist/tutorials/getting-started)
   findest du bei Spotify.
3. Lade die [ZIP-Datei des Soloist Lite Repository](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/repository.soloist.lite/repository.soloist.lite-1.0.0.zip)
   herunter. Aktiviere in Kodi **Einstellungen → System → Addons → Unbekannte
   Quellen** und wähle die Datei unter **Addons → Aus ZIP-Datei installieren**.
4. Installiere **Aus Repository installieren → Soloist Lite Repository →
   Dienste → Soloist Lite**. Kodi kann das Add-on dann automatisch aktualisieren.
5. Öffne **Programm-Addons → Soloist Lite → Soloist-API-Key eingeben**. Nach
   der Eingabe startet der Dienst automatisch. Wähle in der Spotify-App im
   selben Netzwerk das Gerät **Kodi** aus.

Für die manuelle Installation gibt es die [ZIP-Datei des Dienstes](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/service.soloist.lite/service.soloist.lite-1.0.1.zip).
Wenn deinem System libatomic fehlt, installiere zusätzlich das [optionale libatomic-Add-on](https://raw.githubusercontent.com/bendavid/kodi-soloist-lite/main/repo/tools.libatomic/tools.libatomic-1.0.0.zip).
Wähle anschließend im Programm-Add-on **Start erneut versuchen**.

## Voraussetzungen

- Getestet unter Linux mit Kodi 21 Omega und Python 3.11. Im Kodi-Profil
  muss die Ausführung heruntergeladener Programme erlaubt sein.
- x86-64, ARM64 oder ARMv7 Hard-Float mit glibc. Die für diese Version
  geprüften Linux-Builds von Soloist benötigen mindestens glibc 2.38.
  Die Anforderungen können sich mit neuen Builds ändern.
- PulseAudio oder PipeWire mit `pipewire-pulse` für den Kodi-Benutzer.
  Das Add-on benötigt `pactl` mit JSON-Ausgabe und `module-null-sink`.
  Für 24-Bit-Audio muss `parec` oder `pacat` installiert sein, für 16 Bit
  `module-rtp-send`. Viele Distributionen liefern die Kommandozeilenprogramme
  im Paket `pulseaudio-utils`.
- Falls Soloist `libatomic.so.1` benötigt, prüft der Linux-Loader zuerst
  die Systembibliotheken. Bei Bedarf bietet Kodi die Installation von
  [tools.libatomic](tools.libatomic/README.md) an. Nur Soloist erhält den
  zusätzlichen Bibliothekspfad. Systemdateien und die Umgebung von Kodi
  bleiben unverändert. Das Add-on liefert keine neuere glibc mit.

## Audio und Wiedergabe

**Automatisch** übernimmt die PCM-Abtastrate, die Soloist an den Audioserver
schickt. Das Add-on reagiert auf Änderungen der Audiostreams und liest das
Format über `pactl` aus. Die Abtastrate wird unabhängig von den
Diagnosemeldungen von Soloist ermittelt. Wenn Soloist die Abtastrate bereits
geändert hat, ist die ursprüngliche Rate hier nicht mehr verfügbar. Bei einem
Wechsel öffnet Kodi den lokalen RTP-Stream mit einer neuen SDP-Beschreibung.
Dabei kann eine kurze Pause entstehen.

Die virtuellen Stereo-Ausgänge arbeiten mit **32-Bit-Gleitkommazahlen**.
Standardmäßig liest das Add-on den Monitor als 24-Bit-PCM mit ganzzahligen
Samples aus und sendet **RTP L24** über die lokale Netzwerkschnittstelle
an Kodi. Fehlt das Aufnahmeprogramm oder wird es beendet, wechselt das
Add-on auf 16 Bit. Für dauerhaft 16 Bit deaktiviere unter **Erweitert** die
Option **24-Bit-Audio verwenden, wenn verfügbar**.

Audioserver, Kodi und Ausgabegerät können die Abtastrate weiterhin ändern.
Wenn dein Receiver den Wechsel unterstützt, versuche in den Audioeinstellungen
von Kodi **Beste Übereinstimmung**. Für Geräte mit Problemen beim Umschalten
stehen **44,1 kHz** und **48 kHz** als feste Werte zur Verfügung. Eine
bitgenaue Ausgabe ist nicht garantiert.

- Stopp in Kodi pausiert Spotify. Pause und Fortsetzen funktionieren auch
  in Kodi, wenn der Player das für Livestreams unterstützt. Andernfalls
  schließt das Add-on beim Pausieren in Spotify den RTP-Stream und öffnet
  ihn beim Fortsetzen in Spotify erneut.
- Startest du in Kodi einen anderen Inhalt, pausiert Spotify. Die Option
  **Laufende Kodi-Wiedergabe nicht unterbrechen** schützt eine bereits
  laufende Wiedergabe.
- Der Gerätename ist standardmäßig **Kodi**, die Anfangslautstärke **80 %**.
  Mit **Lautstärke immer auf 100 % halten** kannst du die Lautstärke am
  Receiver regeln.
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

WebSocket (24879) und RTP (23433) verwenden localhost. Für
[PartyQueue](https://github.com/willheisenberg/KodiMediaBot) solltest du den
RTP-Port beibehalten und Absenderfilter auf `service.soloist.lite` umstellen.
Das Add-on sendet vor der Wiedergabe `Other.soloist_takeover` und akzeptiert
`soloist_release` über `JSONRPC.NotifyAll`. Der aufrufende Client stoppt oder
ersetzt anschließend den Stream in Kodi. Der Spotify-Benutzername steht
unter `Window(Home).Property(soloist.user)` zur Verfügung.

## Entwicklung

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
