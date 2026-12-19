# Änderungen

Ältere Versionen stehen bei den [Releases auf GitHub](https://github.com/joker1501/ha-heizkreispilot/releases).

## 0.10.1

**Heizkörperthermostate bekommen seltener neue Sollwerte.** Das schont die Batterie.

- Bei „Heizkörper nach Raumfühler regeln" sendet HeizkreisPilot eine Korrektur nicht mehr, wenn sie am Ventil nichts bewegt: Das Ventil ist vorher und nachher zu (Sollwert mindestens 1 °C unter der Temperatur am Thermostatkopf) oder vorher und nachher ganz offen (mindestens 2 °C darüber).
- Ein neuer Raumsollwert, ein geöffnetes Fenster, ein Boost oder eine Änderung am Gerät wirken wie bisher sofort.
- Am Gerät steht in dieser Zeit der zuletzt gesendete Wert. Der Sensor „Korrigierter Heizkörper-Sollwert" zeigt weiter den berechneten Wert.

Am Regelverhalten ändert sich nichts.

## 0.10.0

**Mehrere Ventile in einem Raum.** Raum → **Name, Fühler & Ventil** → **Weitere Ventile dieses Raums**.

- Für Räume mit mehreren Heizschleifen: bis zu fünf weitere Ventile neben dem ersten. Der Raum behält einen Thermostat und eine Kachel.
- Alle Ventile des Raums öffnen und schließen gemeinsam, jedes mit eigenem Abschalt-Timer.
- Am Verteiler und für die Pumpe zählt jedes Ventil einzeln. Der Raum startet erst, wenn genug Plätze frei sind. Reicht die Grenze des Heizkreises nicht für alle Ventile des Raums, lehnt der Dialog die Eingabe mit einem Hinweis ab.
- Ein Raum mit mehreren Ventilen wird nicht ausgehungert: Nach einem Heizfenster Wartezeit nehmen ihm nachrangige Räume desselben Verteilers frei werdende Plätze nicht mehr weg.
- Störungen nennen das betroffene Ventil.
- Kommt ein Ventil dazu oder fällt eines weg, lernt der Raum sein Wärmemodell neu.

Räume mit einem Ventil laufen unverändert weiter.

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
