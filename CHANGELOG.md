# Änderungen

Ältere Versionen stehen bei den [Releases auf GitHub](https://github.com/joker1501/ha-heizkreispilot/releases).

## 0.9.2

**Gerätekomfort in der Karte einstellen.** Raum → **Einstellen** → Abschnitt **Gerätekomfort**.

- **Gerät wählen:** Schalter, Schalter-Helfer, Binärsensor, Licht oder Abspielgerät (Media-Player). Ventile und Pumpen der Anlage werden nicht angeboten. Das ✕ entfernt das Gerät samt Temperatur und Zeitraum.
- **Temperatur bei Gerät an** in Schritten von 0,5 °C (5–35 °C).
- **Nur in diesem Zeitraum:** optional von/bis, auch über Mitternacht.
- **Abspielgeräte neu:** Ein Media-Player zählt als an, solange er nicht aus oder im Standby ist.
- **Kachel:** Läuft der Gerätekomfort, steht dort das Gerät, zum Beispiel „Gerätekomfort: Szene Beamer bis 22:00“. Lange Texte brechen in eine zweite Zeile um.
- **Nächste Schaltzeit:** Das Ende eines laufenden Gerätekomfort-Zeitraums zählt mit, ebenso sein Beginn, wenn das Gerät schon vorher an ist.
- **Speichern** prüft wie das Menü „Konfigurieren“ und zusätzlich, ob das gewählte Gerät in Home Assistant vorhanden ist. Änderungen gelten ohne Neuladen.

Bestehende Profile mit Gerätekomfort laufen unverändert weiter und erscheinen in der Karte.

## 0.9.1

- Boost-Auslöser in der Karte einstellen: Raum → **Einstellen** → **Boost** → **＋ Auslöser wählen**.

## 0.9.0

- Neue Karte **HeizkreisPilot** fürs Dashboard: jeder Raum als Kachel mit Temperatur, − / +, Boost, Fenster und nächster Schaltzeit; alle Einstellungen zu Raum und Anlage in Dialogen.
- Boost ohne Auslöser, neue Aktionen `heizkreispilot.boost`, `heizkreispilot.resume` und `heizkreispilot.set_temperature`.
- Ein laufender Boost übersteht Neuladen und Neustart; geänderte Raumwerte gelten ohne Neuladen.
