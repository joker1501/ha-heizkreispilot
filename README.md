# HeizkreisPilot

HeizkreisPilot regelt wassergeführte Fußbodenheizungen in Home Assistant. Lege für jeden Verteiler einen Heizkreis und für jeden Raum einen Temperatursensor und ein schaltbares Ventil an. Eine Pumpe kann einen oder mehrere Heizkreise versorgen. Räume, Heizkreise und Pumpen werden in der HA-Oberfläche hinzugefügt, bearbeitet und entfernt.

**Stand 0.10.1.** Die Integration startet im Beobachtungsmodus. Die Raumregler berechnen ihre Vorschläge aus den gemeldeten Zuständen, während bestehende Regler die Anlage bedienen können. Ein Vorschlag beschreibt eine mögliche Aktion. Die Wirkung anderer Schaltfolgen lässt sich damit nicht messen.

## Installation

Voraussetzung ist Home Assistant 2026.11 oder neuer.

In HACS unter **Benutzerdefinierte Repositories** dieses [GitHub-Repository](https://github.com/joker1501/ha-heizkreispilot) als **Integration** hinzufügen und HeizkreisPilot herunterladen. Nach einem Neustart von Home Assistant mit Schritt 2 fortfahren. Für die manuelle Installation bei Schritt 1 beginnen.

1. Kopiere den Ordner `custom_components/heizkreispilot` aus dem Paket in den gleichnamigen Unterordner deines Home-Assistant-Konfigurationsordners. Neben `configuration.yaml` liegt dann `custom_components/heizkreispilot/manifest.json`.
2. Starte Home Assistant neu. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen → HeizkreisPilot**.
3. Vergib einen Namen. Wenn du bereits ein Heizungsprofil als JSON-Datei hast, kannst du es in diesem Dialog laden.
4. Öffne **Konfigurieren → Räume → Raum hinzufügen**. Name, Temperatursensor, Ventilschalter und die gewünschte Temperatur genügen; HeizkreisPilot legt dazu einen Raumthermostat an. Hat der Raum mehrere Heizschleifen mit eigenen Ventilen, trägst du die übrigen unter **Weitere Ventile dieses Raums** ein (siehe [Ventile und Pumpen](#ventile-und-pumpen)). Der erste Raum legt den Heizkreis gleich mit an: Gib an, wie viele Ventile am Verteiler gleichzeitig eingeschaltet sein dürfen. Ventilansteuerung, Öffnungszeit und Grenzen stehen eingeklappt unter **Erweitert** und passen für übliche thermische Stellantriebe. Dort wählst du auch einen bestehenden Thermostat als Sollwertquelle, falls ein anderer Thermostat den Sollwert vorgeben soll. Die Sollwertquelle darf denselben Aktor nicht zusätzlich schalten. Schaltet ein alter Thermostat das Ventil noch, hilft **Raum von einem alten Thermostat übernehmen** (siehe [Umstieg von einem alten Thermostat](#umstieg-von-einem-alten-thermostat)).
5. Trage unter **Heizung → Nachtabsenkung & Temperatursensoren** die Nachtabsenkung deiner Heizung ein (siehe [Nachtabsenkung und Vorausschau](#nachtabsenkung-und-vorausschau)) und ergänze bei Bedarf Außen- und Vorlauftemperatursensor. Temperaturquellen benötigen eine gültige Temperatureinheit. HA rechnet sie intern in Celsius um.
6. Richte unter **Heizung** die Pumpe ein. Gibt es mehrere Heizkreise, legst du die weiteren dort an und wählst bei Raum und Pumpe den passenden; ohne Auswahl versorgt eine neue Pumpe alle Kreise.

Der Dialog **Konfigurieren** hat vier Einträge:

| Eintrag | Inhalt |
|---|---|
| Räume | Liste aller Räume und Heizkörperthermostate. Ein Raum öffnet sein Menü: Name, Fühler & Ventil · Temperatur & Anwesenheit · Zeitfenster · Fenster & Boost · weitere Regeln · entfernen. Darunter stehen Raum hinzufügen, Heizkörperthermostat hinzufügen und die Übernahme von einem alten Thermostat. |
| Heizung | Nachtabsenkung und Temperatursensoren, die Pumpen und die Heizkreise. Ein Eintrag öffnet sein Formular; dort lässt er sich auch entfernen. |
| Betriebsart | Beobachten oder aktiv regeln. |
| Dashboard mit allen Einstellungen | Vorlage für ein Dashboard mit der Karte **HeizkreisPilot** (siehe [Dashboard mit allen Einstellungen](#dashboard-mit-allen-einstellungen)). |

Alle Einträge gibt es in beiden Betriebsarten. Regelt die Anlage aktiv, wirkt eine Änderung sofort: Nach dem Speichern lädt HeizkreisPilot neu und regelt mit dem neuen Stand weiter. Ändern sich nur Werte eines Raumprofils (Temperaturen, Zeiten, Personen, Fensterkontakte, Boost), übernimmt er sie ohne Neuladen; Ventile und Pumpe laufen dabei weiter. Ändert sich dabei, was gelesen oder geschaltet wird (Fühler, Ventil, Pumpe, Heizkreis-Zuordnung), gelten dieselben Prüfungen wie bei der Übergabe: Alle Entitäten müssen vorhanden sein, und kein alter Thermostat darf noch ein Ventil schalten. Sonst lehnt der Dialog die Änderung mit einem Hinweis ab. Ein neuer Fühler oder ein neues Ventil setzt das gelernte Wärmemodell des Raums zurück. Selten benötigte Felder sind in jedem Formular eingeklappt.

## Raumtemperaturen und Anwesenheit

Ohne weitere Einstellung gilt die Temperatur, die am Raumthermostat eingestellt ist. Sobald du im Menü eines Raums unter **Temperatur & Anwesenheit**, **Zeitfenster** oder **Fenster & Boost** etwas einträgst, bekommt der Raum ein Profil, das den Sollwert berechnet und am Thermostat setzt. **Regeln löschen (nur Thermostat)** entfernt es wieder. Einen Heizkörperthermostat nimmst du mit **Räume → Heizkörperthermostat hinzufügen** auf. Pro Thermostat gibt es ein Profil. Im Bad kannst du Fußboden und Heizkörper unterschiedliche Temperaturen geben. Bereits eingerichtete Raumthermostate und ihre Bereichszuordnungen bleiben bei einem Update erhalten.

Trage die Temperatur in °C ein. Ein leeres Personenfeld ergibt eine konstante Temperatur. Wählst du Personen, gilt der Zuhause-Wert, sobald eine davon zuhause ist. Erst wenn alle zuverlässig abwesend sind und die Wartezeit abgelaufen ist, gilt der Abwesenheitswert. Während der Wartezeit folgt der Raum weiter seinem Zuhause-Plan samt Zeitfenstern. Ein Ausfall aller verlässlichen Anwesenheitssignale verhindert das Absenken. Der Beginn der Abwesenheit bleibt über ein Neuladen und einen Neustart erhalten; die Wartezeit beginnt dann nicht von vorn. Personen ohne Tracker und Gäste benötigen eine passende Auswahl bzw. ein konstantes Profil.

Unter **Erweitert → Vorhandener HA-Zeitplan** kannst du den Thermostat einer bestehenden Automation als Sollwertquelle auswählen. Bei identischer Quelle und Ziel zeigt HeizkreisPilot den laufenden Sollwert an. Bei verschiedenen Thermostaten übernimmt das Profil im aktiven Betrieb den Sollwert vom alten auf den neuen Thermostat, wenn beide einen Heizbetrieb melden. Damit können Zeitpläne, Szenen, manuelle Vorgaben und Boost-Timer weiterhin in der bestehenden Automation gepflegt werden. Eine reine Istwert-Verbindung vom Raumfühler zum Heizkörper bleibt sinnvoll.

Über **Räume → Profile aus Datei importieren** lassen sich mehrere Raumprofile zum vorhandenen Eintrag hinzufügen. Bereits gespeicherte abweichende Profile werden beim Import gemeldet.

Jedes Profil zeigt den berechneten Sollwert als Sensor sowie die Phase in seinen Attributen. Im Beobachtungsmodus werden ausschließlich Vorschläge berechnet. Aktive Profile setzen den Sollwert am Thermostat in den Betriebsarten Heizen oder Automatik und respektieren Aus. Der Thermostat regelt sein eigenes Ventil weiter. Externe Raumfühler-Kopplungen kannst du weiterverwenden. Vor Aktivierung sollten konkurrierende Zeitpläne für denselben Sollwert abgestimmt sein. Manuelle Sollwertänderungen am Thermostat werden im aktiven Profil wieder angeglichen, außer du hältst sie mit **Änderung am Thermostat halten** eine Zeit lang fest. Der Heizkörper fordert keine Pumpe an.

### Geräte, Boost und Fenster

Im Menü des Raums stehen unter **Fenster & Boost** die Fensterkontakte, der Zeitboost und das Halten einer Änderung am Thermostat. Gerätekomfort, HA-Wochenplan, Handbetrieb, das gemeinsame Zuhause-Signal und der Gastschalter stehen unter **Weitere Regeln**. Jede Regel hat einen eigenen Abschnitt; genutzte Abschnitte sind aufgeklappt. Die Sonderregeln gelten für Profile, deren Sollwert HeizkreisPilot berechnet. Profile mit externer Sollwertquelle können ihre vorhandene HA-Automation weiterverwenden.

| Einstellung | Verhalten |
|---|---|
| Gerätekomfort | Solange das gewählte Gerät an ist, gilt seine Komforttemperatur. Als Gerät gehen Schalter, Schalter-Helfer, Binärsensoren, Lichter und Abspielgeräte (Media-Player); ein Abspielgerät zählt als an, solange es nicht aus oder im Standby ist. Ein optionales Zeitfenster kann über Mitternacht reichen. Einstellbar auch in der Karte. |
| Boost | Heizt den Raum für eine Zeit auf die Boost-Temperatur (ohne Angabe 2 °C über dem Zuhause-Wert, 60 Minuten). Du startest ihn mit dem Knopf **Boost** in der Karte, mit der Aktion `heizkreispilot.boost` oder über einen Auslöser: Ein Wechsel von Aus auf Ein startet den Timer. Ein weiterer Start beginnt die volle Dauer erneut. **Boost aus** bzw. `heizkreispilot.resume` beendet ihn. Nach dem Ablauf gilt wieder das passende Raumprofil. |
| Fensterkontakte | Ein offener Kontakt senkt nach der eingestellten Wartezeit auf den Lüftungssollwert. Nach dem Schließen wird neu entschieden. |
| Zuhause und Gäste | Personen und ein gemeinsames Zuhause-Signal lassen sich kombinieren. Der Gastschalter hält den Raum im Zuhause-Betrieb. |
| Wochenplan und Handbetrieb | Ein aktiver HA-Wochenplan liefert die eingestellte Temperatur oder die Zahl aus den Blockdaten unter `temperature` in °C. Alternativ legst du Zeitfenster direkt im Profil an. Handbetrieb: Solange ein Schalter in HA an ist, gilt die Temperatur aus einem Zahlenhelfer; Zeitfenster und Abwesenheit ruhen so lange. |
| Änderung am Thermostat halten | Dreht jemand am Thermostat, hält HeizkreisPilot diesen Wert die eingestellten Minuten (Phase **Von Hand geändert**) und kehrt danach zum Profil zurück. 0 schaltet das aus. Ein Neustart beendet die Übersteuerung nicht. Wird der Thermostat auf den Profilwert zurückgedreht, endet sie sofort. |

Änderungen an Fensterkontakten, Personen, Schaltern, Wochenplan oder externer Sollwertquelle wertet HeizkreisPilot nach etwa zwei Sekunden aus. Zusätzlich prüft er alle Profile alle 15 Sekunden. Ein offenes Fenster hat Vorrang. Danach folgen Zeitboost, Handsollwert, eine Änderung am Thermostat, Abwesenheit, Gerätekomfort und Wochenplan bzw. Zeitfenster. Während einer kurzen Auslösung oder nach Ablauf des Boosts berechnet die Integration das dann gültige Profil. Ein laufender Boost und ein von Hand gewählter Wert bleiben über ein Neuladen und einen Neustart bis zu ihrem Ende erhalten. Die laufende Heizungsanlage benötigt weiterhin pro Thermostat einen zuständigen Sollwertgeber.

Das Profil eines Raums gehört zum Gerät des Raums: Neben Thermostat und Entscheidungssensor erscheinen dort **Profilsollwert** und **Grund für Sollwert**. **Boost endet**, **Übersteuerung endet** und der korrigierte Heizkörper-Sollwert stehen im Bereich **Diagnose** der Geräteseite. Ein Heizkörperthermostat hat ein eigenes Gerät. Diese Entitäten lassen sich als native HA-Kacheln zu einem Dashboard hinzufügen. Die Attribute des Profilsollwerts nennen außerdem die verbleibenden Boost-Minuten und ob der Thermostat den Sollwert bestätigt hat. Die übrigen Profilsensoren tragen keine Attribute.

### Zeitfenster

Im Menü des Raums unter **Zeitfenster (Wochenplan)** legst du Zeitblöcke mit Wochentagen, Beginn, Ende und Temperatur an. Innerhalb eines Fensters gilt dessen Temperatur, sonst der Zuhause-Wert. Liegt das Ende vor dem Beginn, läuft das Fenster über Mitternacht; die Tage beziehen sich auf den Beginn. Überschneiden sich Fenster, gilt das erste in der Liste. Abwesenheit, Gerätekomfort, Boost, Fenster und Handbetrieb haben Vorrang. Ein Profil verwendet entweder Zeitfenster oder einen HA-Wochenplan.

### Eigener Wochenplan des Thermostats

Viele Heizkörperthermostate haben einen eigenen Wochenplan (Betriebsart **Automatik** oder ein Programm-Preset wie `week_program_1`). Er überschreibt den Profilsollwert an jedem Schaltpunkt. Im Raumprofil legst du fest, wie HeizkreisPilot damit umgeht:

| Stufe | Verhalten |
|---|---|
| Ignorieren | Keine Meldung. |
| Warnen (Standard) | Ein Reparaturhinweis unter **Einstellungen → Reparaturen** nennt den Thermostat, solange sein Programm läuft. |
| Auf Manuell stellen | Im aktiven Betrieb stellt HeizkreisPilot den Thermostat auf **Heizen** bzw. ein manuelles Preset. Bleibt das Programm länger als fünf Minuten aktiv, erscheint der Reparaturhinweis. Im Beobachtungsmodus wird nur gewarnt. |

Den Geräteplan selbst übernimmt HeizkreisPilot nicht. Lege die Zeiten bei Bedarf als Zeitfenster an.

### Heizkörper nach Raumtemperatur korrigieren

Im Menü eines Heizkörperthermostats wählst du unter **Heizkörper nach Raumfühler regeln** dessen separaten Raumfühler. HeizkreisPilot vergleicht den gemessenen Raumwert mit dem Profilsollwert und berücksichtigt die vom Heizkörper gemeldete Temperatur. Bei zu kaltem Raum kann er dem Gerät einen höheren Sollwert senden. Oberhalb des Zielbands drückt er den Gerätesollwert nach unten. Die Korrektur ist auf standardmäßig ±3 °C und den Wertebereich des Geräts begrenzt. Der Gerätesollwert kann deshalb von der Wunschtemperatur im Raum abweichen. Das Ventil folgt weiterhin der Regelung in seinem Thermostat. Eine direkt schreibbare Ventilposition ist für diese Betriebsart daher nicht erforderlich.

Die Korrektur hat zwei Teile. Der erste gleicht sofort aus, was der Fühler im Thermostatkopf wärmer oder kälter misst als der Raumfühler. Der zweite lernt die bleibende Abweichung: Liegt der Raum in der Nähe des Sollwerts dauerhaft darunter oder darüber, verschiebt HeizkreisPilot den Gerätesollwert langsam nach (höchstens ±2 °C, etwa 1 °C pro Stunde bei 1 °C Abweichung), bis der Raumfühler den Sollwert trifft. Während eines Aufheizens oder Abkühlens, an der Korrekturgrenze und bei ganz geschlossenem oder ganz offenem Ventil lernt er nicht. Der gelernte Wert steht als Attribut `radiator_offset_celsius` am korrigierten Heizkörper-Sollwert und bleibt über einen Neustart erhalten.

Damit Funkthermostate nicht ständig neue Sollwerte bekommen, bleibt ein gesendeter Wert stehen, solange der berechnete Wert weniger als 0,7 Schritte davon abweicht, und zwischen zwei Korrekturen liegen mindestens drei Minuten. Ein neuer Raumsollwert, ein geöffnetes Fenster oder ein Boost wirken sofort.

Eine Korrektur, die am Ventil nichts bewegt, wird nicht gesendet: Liegen der Sollwert am Gerät und der neu berechnete Wert beide mindestens 1 °C unter der Temperatur am Thermostatkopf, ist das Ventil in beiden Fällen zu; liegen beide mindestens 2 °C darüber, ist es in beiden Fällen ganz offen. Das schont die Batterie. Am Gerät steht dann der zuletzt gesendete Wert, der **korrigierte Heizkörper-Sollwert** zeigt weiter den berechneten. Sobald eine Korrektur das Ventil wieder bewegen würde, wird sie gesendet.

Die Geräteseite zeigt den Raum-Sollwert und, unter **Diagnose**, den **korrigierten Heizkörper-Sollwert** als getrennte Entitäten. Die Attribute des korrigierten Heizkörper-Sollwerts erfassen den Raumwert, den Thermostatwert und den Grund der Korrektur. Ein ungültiger oder zu alter Raumwert lässt den Regler auf den normalen Profilsollwert zurückfallen. Als zu alt gilt ein Wert nach 180 Minuten ohne Meldung des Fühlers (unter **Erweitert** einstellbar), weil viele Funkfühler nur bei einer Änderung senden. Die Fensterregel verwendet direkt den Lüftungssollwert. Am Heizkörper muss **Heizen** aktiv sein.

Bei Aqara über Zigbee2MQTT kannst du zusätzlich den **Eingang für externe Temperatur** und die **Sensorwahl** desselben Geräts angeben. HeizkreisPilot sendet frische Raumwerte regelmäßig erneut, wählt bei einem Fühlerausfall **Intern** und wechselt erst nach einem passenden Rückmeldewert wieder zu **Extern**. Wenn eine bestehende Automation den Sensor separat überträgt, lässt du die beiden Felder frei oder übergibst diese Aufgabe bei der Aktivierung an HeizkreisPilot. Ein Profil, das denselben Thermostat nur als externe Sollwertquelle beobachtet, benötigt für die Übergabe einen eigenen Sollwert oder eine separate Quelle. Im Beobachtungsmodus sind Gerätekorrektur und Sensorverhalten in den Diagnosen sichtbar.

## Ventile und Pumpen

**Ventile.** Die Integration unterstützt schaltbare, stromlos geschlossene Stellantriebe. Bei Homematic IP Local setzt sie vor jedem Start `homematicip_local.switch_set_on_time`. Ein fehlgeschlagener Timer verhindert den Start. Bei gewöhnlichen `switch`-Ventilen plant HA das Ausschalten. Bei einem HA-Ausfall kann ein gewöhnlicher Ausgang bis zur Rückkehr von HA eingeschaltet bleiben. Für eine autonome Abschaltgrenze braucht er einen Gerätetimer. Modulierende 0–10-V-Ventile benötigen einen anderen Treiber.

**Mehrere Ventile in einem Raum.** Ein Raum mit mehreren Heizschleifen bekommt neben seinem Ventil bis zu fünf **weitere Ventile** (Raum → **Name, Fühler & Ventil**). Der Raum bleibt ein Raum mit einem Thermostat und einer Kachel:

- Alle Ventile des Raums öffnen und schließen gemeinsam. Jedes bekommt seinen eigenen Abschalt-Timer.
- Am Verteiler und für die Pumpe zählt jedes Ventil einzeln. Ein Raum mit zwei Ventilen startet erst, wenn zwei Plätze frei sind. Die Grenze des Heizkreises muss deshalb mindestens so groß sein wie die Zahl der Ventile des Raums; sonst lehnt der Dialog die Eingabe ab.
- Wartet ein solcher Raum länger als ein Heizfenster auf seine Plätze, nehmen ihm nachrangige Räume desselben Verteilers frei werdende Plätze nicht mehr weg.
- Der Raum gilt als heizend, solange eines seiner Ventile ein meldet, und als aus, wenn alle aus melden. Meldet eines keinen Zustand, startet der Raum nicht.
- Störungen nennen das betroffene Ventil: eines, das nicht mit den anderen einschaltet, nicht abschaltet oder nicht erreichbar ist.
- Die Ventilansteuerung gilt für alle Ventile des Raums. Bei **Automatisch erkennen** nutzt HeizkreisPilot den Gerätetimer von Homematic IP Local nur, wenn alle Ventile des Raums von dort kommen.
- Kommt ein Ventil dazu oder fällt eines weg, lernt der Raum sein Wärmemodell neu.

**Relaispumpe.** Lege sie unter **Konfigurieren → Heizung → Pumpe hinzufügen (Ein/Aus)** an und wähle den Pumpenschalter. Die versorgten Kreise wählst du nur bei mehreren Heizkreisen; voreingestellt sind alle. Die Öffnungszeit steht unter **Erweitert**. Die Pumpe startet, sobald mindestens ein Ventilschalter dieser Kreise für die eingestellte Dauer eingeschaltet ist. Meldet kein Ventil mehr einen offenen Weg, bekommt die Pumpe einen Ausschaltbefehl. Beim Wechsel von einem Raum zum nächsten läuft eine laufende Pumpe durch, wenn das nächste Ventil innerhalb der halben Öffnungszeit eingeschaltet wurde: Das alte Ventil schließt dann noch, während das neue schon öffnet. Auf diese Regel hin startet sie nie. Das Verfahren setzt Anlagen voraus, bei denen die Umwälzpumpe so geschaltet werden darf. Die Ventilstellung wird aus der Schalterrückmeldung und Öffnungszeit abgeleitet.

**Druckgeregelte Pumpe.** Lege sie unter **Heizung → Pumpe hinzufügen (druckgeregelt)** an. Wähle die vorhandene Soll-Förderhöhe als `number` in Metern, die Entitäten für Betriebs- und Regelungsart und die beiden erlaubten Zustandswerte. Verwende die Rohwerte aus den HA-Entwicklerwerkzeugen. Fördergrenzen und Zuschlag je offenem Ventil sind einstellbar. Der Nachtbetrieb der Pumpe (voreingestellt 21:30 bis 05:00, höchstens 2,5 m) steht eingeklappt darunter; seine Grenze bleibt immer innerhalb der Fördergrenzen. Einen neuen Sollwert bekommt die Pumpe erst, wenn er mindestens 0,3 m vom eingestellten abweicht, das ist ein Ventil. Vor einer Erhöhung liegen mindestens fünf Minuten seit dem letzten Schreiben, und ein öffnendes Ventil zählt erst nach seiner Öffnungszeit. Die Schwelle steht unter **Erweitert** als **Sollwert erst ändern ab (m)**: Ein größerer Wert schreibt seltener über Bluetooth, dafür weicht der berechnete Sollwert länger von dem an der Pumpe ab. Schließt ein Ventil, wird unabhängig von dieser Schwelle gesenkt, damit die noch offenen Kreise nicht dessen Anteil an der Förderhöhe abbekommen (Strömungsgeräusche, Klopfen). Alle Ventile, die innerhalb einer Minute schließen, teilen sich einen Schreibvorgang; ein thermischer Stellantrieb braucht zum Schließen länger, der Sollwert ist also vorher unten. Die Regelung prüft die Sollwert-Rückmeldung und hält bei manueller Betriebsart oder falscher Regelungsart weitere Druckänderungen zurück. Meldet ein Ventil keinen Zustand, wartet sie höchstens zehn Minuten und regelt danach mit den bekannten Ventilen weiter. Optional zeichnet sie Förderhöhe, Durchfluss, Leistung und Drehzahl von vorhandenen Sensoren auf. Die Kommunikation mit der Pumpe übernimmt deren Geräteintegration.

## Raumregelung und Diagnose

Der Regler plant alle fünf Minuten über drei Stunden voraus. Er berücksichtigt die Verzögerung von Ventil und Estrich, Mindestlaufzeit, Schaltpause und freie Plätze am Verteiler. Standardmäßig dauert ein Heizfenster 20 Minuten, ein Impuls mindestens 10 Minuten und die Pause zwischen zwei Impulsen mindestens 5 Minuten. Die Abschaltgrenze für einen zu warmen Raum hat Vorrang.

Liegt ein Raum 0,3 °C oder mehr unter dem Sollwert, bleibt sein Ventil ohne Pause offen, bis der Plan das Ende vorsieht. Das gilt nicht, solange am voll belegten Verteiler ein anderer Raum auf einen Platz wartet; dann wechseln sich die Räume wie bisher ab. Für Räume, die auch ohne Rückstand durchgehend heizen sollen, gibt es den Schalter unter **Erweitert**.

### Nachtabsenkung und Vorausschau

Senkt der Wärmeerzeuger nachts selbst ab, trägst du unter **Konfigurieren → Heizung → Nachtabsenkung & Temperatursensoren** Beginn, Ende und die Absenkung in °C ein, zum Beispiel 22:00 bis 06:00 und 1 °C bei 24 °C am Tag und 23 °C in der Nacht. In dieser Zeit regelt jeder Raum auf den abgesenkten Wert. Die Thermostate bleiben auf dem Tageswert stehen.

Der Regler kennt die beiden Wechsel im Voraus und plant bis zu sechs Stunden darüber hinweg. Vor der Absenkung lässt er den Estrich rechtzeitig auslaufen. Vor dem Ende beginnt er so früh zu heizen, dass der Raum den Tageswert zum Ende der Absenkung erreicht, soweit Vorlauf und Verteiler das hergeben. Eine nachts begrenzte Pumpe oder ein abgesenkter Vorlauf verlängern das Aufheizen entsprechend.

Dasselbe gilt für Sollwertwechsel, die regelmäßig zur gleichen Uhrzeit am Thermostat ankommen, etwa aus einem Zeitfenster oder einer Automation. HeizkreisPilot merkt sich die Wechsel der letzten zehn Tage. In der ersten Woche rechnet er mit einem Wechsel, der an den beiden Vortagen kam. Danach zählt der gleiche Wochentag der Vorwoche, sodass ein Muster nur an Werktagen am Wochenende nicht erwartet wird. Bleibt ein erwarteter Wechsel aus, gilt etwa 20 Minuten später wieder allein der eingestellte Sollwert. Die Vorausschau lässt sich pro Raum unter **Erweitert** abschalten.

Der Entscheidungssensor zeigt in `target` den Wert, auf den gerade geregelt wird, und in `next_target` und `next_target_at` den nächsten erwarteten Wechsel.

Das Wärmemodell nutzt Außen- und Vorlauftemperatur für das Lernen. Es übernimmt neue Parameter erst nach einem Vergleich mit zeitlich späteren Beobachtungen. Ohne diese Zusatzsensoren arbeitet die Vorhersage mit Ersatzannahmen. Bei einem unbrauchbaren Raumsensor kann der Regler mit einer begrenzten, historisch oder durch das validierte Modell gestützten Grundlast weiterlaufen. Fehlt diese Grundlage, fordert er das Ausschalten des Raums an. Der Notbetrieb ist in der aktuellen Version auf 72 Stunden pro durchgehender Laufzeitepisode und höchstens 50 % Grundlast begrenzt. In den ersten zehn Minuten nach einem Start gilt ein Fühler, der noch nichts gemeldet hat, nicht als ausgefallen: Der Raum wartet im Zustand **Startet**, statt blind zu heizen.

Störungen erscheinen unter **Einstellungen → Reparaturen**: ein Raumfühler ohne brauchbaren Wert, ein Raum, der trotz Heizen nicht wärmer wird, ein Ventil, das nicht wie befohlen schaltet, und eine druckgeregelte Pumpe, die nicht erreichbar ist oder den Sollwert nicht übernimmt. Jeder Hinweis nennt Raum bzw. Gerät und verschwindet von selbst, sobald die Ursache behoben ist. Ein Neustart von Home Assistant löscht ihn nicht: Er bleibt, bis die Regelung sieht, dass die Störung vorbei ist – die Pumpe ist wieder erreichbar, der Fühler liefert wieder Werte, das Ventil hat wieder bestätigt geschaltet. Ein Ventilhinweis, den nichts bestätigt oder widerlegt, weil der Raum keine Wärme braucht, verschwindet nach 24 Stunden. Diese Hinweise gibt es nur im aktiven Betrieb. Dazu kommt ein Hinweis, wenn ein Thermostat den gesendeten Sollwert nicht behält: Braucht er innerhalb von 15 Minuten drei Wiederholungen, weil er den Wert nicht übernimmt oder auf einen anderen zurückspringt, nennt der Hinweis das Gerät. Er verschwindet, sobald der Sollwert 15 Minuten hält. Der Binärsensor **Störung** ist an, solange ein Hinweis von HeizkreisPilot offen ist, und eignet sich für eine eigene Benachrichtigung.

## Dashboard mit allen Einstellungen

HeizkreisPilot bringt eine eigene Karte mit. Sie zeigt die ganze Anlage und stellt alles ein, was im Alltag gebraucht wird. Neue Räume, Heizkörper und Pumpen erscheinen von selbst.

**Übersicht.** Jeder Raum ist eine Kachel:

- Ist-Temperatur und was die Regelung gerade tut (heizt, wartet, Fenster offen, Boost · noch 24 min),
- Sollwert mit **−** und **+**,
- **Boost** bzw. **Boost aus**, **Zurück zum Plan** nach einer Änderung von Hand,
- die nächste Schaltzeit, zum Beispiel „22:00 → 23,0“. Läuft gerade ein Gerätekomfort mit Zeitraum, zählt dessen Ende mit; die Kachel nennt dann auch das Gerät, zum Beispiel „Gerätekomfort: Szene Beamer bis 22:00“,
- **Einstellen ›** öffnet alles zum Raum.

Oben stehen Betriebsart, Störung, Pumpe, Außen- und Vorlauftemperatur. Unter **Anlage** liegen Pumpe, Nachtabsenkung und Betrieb.

**− und + an der Kachel.** Hat der Raum eine feste Temperatur, ändert die Taste diese Temperatur dauerhaft. Hat der Raum Zeiten, Anwesenheit oder eine andere Regel, gilt der Wert 2 Stunden (oder die beim Raum eingestellte Haltezeit) und danach wieder der Plan. **Zurück zum Plan** beendet das sofort.

**Einstellen beim Raum.**

| Abschnitt | Was du einstellst |
|---|---|
| Temperatur | Raum heizen ein/aus, Zuhause-Temperatur, wer hier wohnt, Temperatur wenn niemand da ist, Wartezeit bis zum Absenken, wie lange eine Änderung am Thermostat gilt. |
| Gerätekomfort | Gerät wählen (zum Beispiel die Beamer-Szene oder den Fernseher), Temperatur bei Gerät an, optional ein Zeitraum von/bis. Gilt, solange das Gerät an ist: Vorrang vor Zeitplan und Zeiten, nicht vor Abwesenheit, Fenster, Boost und Handbetrieb. |
| Boost | Sofort starten für 30 Minuten, 1 oder 2 Stunden. Boost-Temperatur und Dauer des Boost-Knopfs. Optional ein Auslöser: ein Schalter oder Taster, der den Boost startet, wenn er von Aus auf Ein geht. |
| Zeiten | Wochenplan als Balken und Liste. Zeit hinzufügen, ändern, löschen; Tage wählen. |
| Fenster | Fensterkontakte wählen, Temperatur beim Lüften, Wartezeit nach dem Öffnen. |

**Einstellen bei der Anlage.** Aktiv regeln oder nur beobachten, Störungen, Nachtabsenkung, Förderhöhen und Nachtbetrieb der Pumpe. **Alle zurück zum Plan** beendet Boost und Änderungen von Hand in allen Räumen. **Zeiten kopieren** überträgt den Wochenplan eines Raums auf andere.

Geänderte Werte sammelt der Dialog, bis du unten **Speichern** tippst. Dabei gelten dieselben Prüfungen wie im Dialog **Konfigurieren**. Das Einschalten der aktiven Regelung verlangt die Bestätigung, dass die bisherigen Regler beendet sind. Einstellen und Speichern können nur Administratoren. Alle anderen Benutzer sehen die Kacheln und bedienen −, + und Boost.

Fühler, Ventile, neue Räume, Heizkreise und Pumpen richtest du weiterhin unter **Konfigurieren** ein; die Karte verlinkt dorthin.

### Karte ins Dashboard holen

Eigenes Dashboard:

1. **Konfigurieren → Dashboard mit allen Einstellungen (Vorlage)** öffnen, den ganzen Text im Feld **Vorlage** markieren und kopieren.
2. **Einstellungen → Dashboards → Dashboard hinzufügen → Neues Dashboard von Grund auf**.
3. Das neue Dashboard öffnen, Stift oben rechts → ⋮ → **Raw-Konfigurationseditor**, alles ersetzen und speichern.

Vorhandenes Dashboard: **Karte hinzufügen** und nach „HeizkreisPilot“ suchen. Als YAML:

```yaml
type: custom:heizkreispilot-card
```

Mit `sections` zeigt eine Karte nur einen Teil, zum Beispiel `sections: [rooms]`. Möglich sind `rooms` (Fußbodenheizung), `radiators` (Heizkörper) und `plant` (Anlage).

Die Vorlage musst du nur einmal einfügen. Ein Dashboard aus einer älteren Version (bis 0.8.4) bleibt bestehen und zeigt weiter die Standard-Karten; für die neue Karte fügst du die Vorlage einmal neu ein. Zeigt das Dashboard nach einem Update statt der Karte eine Fehlermeldung, lade die Seite einmal neu oder schließe die Handy-App ganz und öffne sie wieder.

### Aktionen für Automationen

| Aktion | Wirkung |
|---|---|
| `heizkreispilot.boost` | Startet den Boost für die gewählten Thermostate. `minutes` (1–240) ist optional; ohne Angabe gilt die Dauer des Raums. |
| `heizkreispilot.resume` | Beendet Boost und Änderung von Hand. Ohne Thermostat gilt es für alle Räume. |
| `heizkreispilot.set_temperature` | Stellt die Temperatur wie **−** und **+** an der Kachel. |

Die Aktionen gelten für Räume und Heizkörper, deren Sollwert HeizkreisPilot berechnet.

Am Gerät der Integration gibt es drei Statuswerte: **Aktive Regelung** (an im aktiven Betrieb), **Störung** und **Nachtabsenkung** (Zeitfenster und Absenkung, nur wenn eine eingetragen ist). Der Entscheidungssensor jedes Raums zeigt seinen Zustand in Klartext (Heizt an, Heizt, Heizt durch, Wartet, Pausiert, Aus, Notbetrieb ohne Fühler) und im Attribut `next_change` den nächsten Sollwertwechsel. Der Statussensor einer Relaispumpe zeigt **An** oder **Aus**.

Jeder Raum erhält einen Entscheidungssensor. Seine Attribute zeigen unter anderem die vorhergesagte Mindest- und Höchsttemperatur, die geschätzte Wartezeit und die gemeldete Ventilstellung. Der Pumpensensor zeigt den angestrebten Zustand bzw. die Soll-Förderhöhe. Vorhersagen, Wartezeit, angeforderte Impulsdauer sowie Mess- und Korrekturwerte der Pumpe ändern sich fast bei jeder Aktualisierung. Sie sind live sichtbar, werden aber nicht in der HA-Datenbank aufgezeichnet. Den Verlauf der Entscheidungen zeichnet HA weiterhin auf. Eine in HA separat gemessene Leistung oder ein Wärmemengenzähler ist für eine Verbrauchsauswertung aussagekräftiger als Ventillaufzeit.

Unter **Einstellungen → Geräte & Dienste → HeizkreisPilot → ⋮ → Diagnose herunterladen** erhältst du das Profil, die aktuellen Entscheidungen und die gelernten Raummodelle als JSON-Datei. Personen-Entitäten sind darin unkenntlich gemacht. Die laufenden Regelmeldungen jedes Raums erscheinen im HA-Protokoll auf Stufe `debug` für `custom_components.heizkreispilot`.

## Umstieg von einem alten Thermostat

HeizkreisPilot erkennt Thermostate, die ein Ventil der Anlage noch selbst schalten: generische Thermostate aus YAML oder der Oberfläche (`heater`), Thermostate, die das Ventil in ihren Attributen nennen, und die Paare `climate.thermostat_ki_<raum>` / `switch.heizungsaktor_<raum>` der früheren KI-Regelung. Solange ein solcher Thermostat nicht auf **Aus** steht, erscheint der Reparaturhinweis `actuator_conflict_<ventil>`, und die aktive Steuerung lässt sich nicht einschalten.

**Konfigurieren → Räume → Raum von einem alten Thermostat übernehmen** listet diese Thermostate. Der Assistent übernimmt Fühler, Ventil und Sollwert in einen Raum. Gibt es schon einen Raum mit diesem Ventil, wird er aktualisiert und erhält einen eigenen HeizkreisPilot-Thermostat; ein bisher als Sollwertquelle genutzter alter Thermostat wird dabei abgelöst. Das gelernte Raummodell bleibt erhalten, solange Fühler und Ventil gleich bleiben. Die YAML des alten Thermostats bleibt unverändert. Schalte ihn vor der Übergabe auf **Aus**; danach verschwindet der Hinweis innerhalb einer Minute.

## Übergabe und Rückkehr

Prüfe in der Beobachtung die Raumzuordnungen, Temperaturen, Sollwerte und Pumpenrückmeldungen. Beende für den aktiven Betrieb die bisherigen Regler für genau diese Ventile und Pumpen. Geräteintegrationen für Aktor und Pumpe müssen weiterlaufen. Öffne dann **Konfigurieren → Betriebsart: Beobachten oder aktiv regeln**, bestätige die Übergabe und aktiviere die Steuerung. Beobachte die erste Anforderung bis zur Ventilrückmeldung und die Reaktion der zugeordneten Pumpe.

Zur Rückkehr zuerst in den Beobachtungsmodus wechseln und anschließend die bisherigen Regler reaktivieren. Beim geordneten Entladen gibt HeizkreisPilot einfache Schaltausgänge durch einen Ausschaltbefehl frei. Ein bereits gestarteter Homematic-Impuls kann bis zu seiner hardwareseitig gesetzten Dauer auslaufen. Eine Druckpumpe behält ihren letzten übernommenen Sollwert.

Private Modelle und Laufzeitprotokolle liegen unter `heizkreispilot_data/<Eintrags-ID>` im HA-Konfigurationsordner. Die Integration benötigt keinen Zugriff auf die Dateien einer bestehenden AppDaemon-Installation. Beim Löschen des Eintrags entfernt HeizkreisPilot diesen Ordner mit allen gelernten Raummodellen. Lade vorher die Diagnose herunter, wenn du die Modelle aufbewahren willst.

## Entwicklung

Der Installationsordner enthält den vollständigen Quellcode. Die Simulationstests laufen ab Python 3.12 mit `python -m unittest discover -s tests -v`. Unter Windows wird zusätzlich das Paket `tzdata` benötigt. Die Tests simulieren Aktoren, Zeiten und Pumpenrückmeldungen. Für Installations- und Hardwaretests ist eine HA-Instanz mit den jeweiligen Geräteintegrationen erforderlich.
