# FRITZ!Mesh für Home Assistant

[English](README.md)

Zeigt die **WLAN-Qualität je Gerät** aus der Mesh-Übersicht einer FRITZ!Box:
über welchen Access Point (FRITZ!Box oder FRITZ!Repeater) ein Client verbunden
ist, auf welchem Band, mit welchem Signal und welcher Datenrate, wie viele
Clients jeder Access Point bedient und wie jeder Repeater angebunden ist (LAN
oder WLAN mit Signal und Rate je Funkverbindung).

Ergänzt die eingebaute Integration **FRITZ!Box Tools** und legt keine
device_tracker an; beide können parallel laufen und denselben FRITZ!Box-Benutzer
verwenden.

## Voraussetzungen

- Home Assistant 2026.10 oder neuer (der Einrichtungsdialog nutzt
  `probatio`-Schemata, für die die Flow-Hilfen erst ab 2026.10 typisiert sind)
- Eine FRITZ!Box als Mesh-Master mit aktiviertem TR-064 (Heimnetz → Netzwerk →
  Netzwerkeinstellungen → „Zugriff für Anwendungen zulassen“). Getestet mit
  FRITZ!Box 7590 (FRITZ!OS 8.51) und FRITZ!Repeater 2700, 3000 und 6000.
- Ein FRITZ!Box-Benutzer; der von FRITZ!Box Tools funktioniert.

## Installation

### Marketplace (HACS)

1. **Einstellungen → Marketplace → ⋮ → Über Link hinzufügen**:
   `https://github.com/jensstark/ha-fritz-mesh`, Typ **Integration**.
2. *FRITZ!Mesh* installieren und Home Assistant neu starten.

### Manuell

`custom_components/fritz_mesh` nach `/config/custom_components/` kopieren und
Home Assistant neu starten.

## Einrichtung

**Einstellungen → Geräte & Dienste → Integration hinzufügen → FRITZ!Mesh**:

| Feld | Bedeutung |
|---|---|
| Host | Hostname oder IP-Adresse der FRITZ!Box (Mesh-Master) |
| TR-064-Port | 49000, sofern nicht geändert |
| Benutzername, Kennwort | FRITZ!Box-Benutzer |

Die Einrichtung liest die Mesh-Liste einmal (10–15 s) und fragt dann, welche
**Clients** Sensoren bekommen. Optionen (⋮ → Konfigurieren): Abfrageintervall
(Standard 5 Minuten, 1–60) und Client-Auswahl. Abgewählte Clients verlieren
ihre Sensoren.

## Entitäten

Je Access Point (FRITZ!Box und jeder Repeater) ein Gerät:

| Entität | Bedeutung |
|---|---|
| WLAN-Clients 2,4 GHz / 5 GHz / 6 GHz | Verbundene Clients je Band, das der Access Point anbietet |
| Backhaul | Nur Repeater: `lan` oder `wlan`; Attribute: verbunden mit, Anzahl Verbindungen. Ein Repeater, der per Kabel über einen Switch angebunden ist, zählt als `lan`; übergeordnet ist der Mesh-Knoten hinter dem Switch. Wechselt ein Repeater von WLAN auf LAN, bleiben seine alten WLAN-Backhaul-Sensoren nicht verfügbar; sie lassen sich löschen. |
| Backhaul *Funk* Signal | WLAN-Backhaul je Funkverbindung (z. B. „5 GHz (2)“ für das zweite 5-GHz-Funkmodul): Signal in dBm, wie der übergeordnete Knoten den Repeater empfängt; Attribut `signal_repeater` für die Gegenrichtung |
| Backhaul *Funk* Datenrate / Backhaul LAN Datenrate | Mbit/s zum Repeater; Attribut `upload` für die Gegenrichtung |

Ein Sammelgerät **WLAN-Clients** mit vier Sensoren je gewähltem Client:

| Entität | Bedeutung |
|---|---|
| *Client* Access Point | Name des Access Points; Attribute: verbunden, Kanal, Kanalbreite, Gastnetz, SNR, letzte Verbindung, MAC |
| *Client* Band | 2,4 / 5 / 6 GHz |
| *Client* Signal | dBm, wie der Access Point den Client empfängt |
| *Client* Datenrate | Mbit/s vom Access Point zum Client; Attribut `upload` |

Solange ein Client nicht verbunden ist (z. B. ein schlafendes E-Paper-Display),
sind seine Werte *unbekannt* und das Attribut `connected` ist `false`.

Beispiel: Benachrichtigung, wenn die Wallbox unter −80 dBm fällt, oder Anzeige,
über welchen Repeater der Mähroboter funkt.

## Aktualisierung

- Die Einrichtung spricht die FRITZ!Box **nicht** an: Verbindungsaufbau über
  TR-064 (ca. 5 s) und Lesen der Mesh-Liste (7–8 s bei ~60 Knoten) laufen im
  Hintergrund, sobald Home Assistant gestartet ist. Die FRITZ!Box ist beim Start
  ausgelastet (FRITZ!Box Tools richtet sich dort ein), und andere Integrationen
  warten nicht. Bis zum ersten Abruf sind die Sensoren nicht verfügbar.
- Danach wird die Mesh-Liste im Abfrageintervall gelesen (im Executor).
- Eine abgelehnte Anmeldung startet die erneute Anmeldung.

## Bekannte Einschränkungen

- Repeater melden weder die Upload-Rate der Clients noch den SNR; beides gibt
  es nur für Clients der FRITZ!Box selbst.
- `rx`/`tx` der Mesh-Liste werden als Sicht des Access Points gedeutet; AVM
  dokumentiert das nicht.
- Seit Home Assistant 2026.8 gehört ein Gerät zu genau einem
  Integrationseintrag. Die Sensoren lassen sich daher nicht an die Geräte von
  FRITZ!Box Tools oder der Clients hängen; die Access Points erscheinen als
  eigene Geräte, die Clients auf einem Sammelgerät.
- Ein aus dem Mesh entfernter Repeater behält sein nicht verfügbares Gerät, bis
  man es löscht.

## Fehlersuche

- *Keine Verbindung*: Host, Port und TR-064-Freigabe prüfen.
- *Anmeldung abgelehnt*: Benutzer und seine Rechte in der FRITZ!Box prüfen.
- Die Diagnose (Integration → ⋮ → Diagnose herunterladen) enthält die
  Mesh-Struktur ohne Namen, MAC- oder IP-Adressen.

## Entfernen

Einstellungen → Geräte & Dienste → FRITZ!Mesh → ⋮ → Löschen, danach die
Integration in HACS entfernen (oder `custom_components/fritz_mesh` löschen).

## Lizenz

MIT
