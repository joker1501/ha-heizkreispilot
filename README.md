# HeizkreisPilot

HeizkreisPilot regelt wassergeführte Fußbodenheizungen in Home Assistant. Lege für jeden Verteiler einen Heizkreis und für jeden Raum einen Temperatursensor und ein schaltbares Ventil an. Eine Pumpe kann einen oder mehrere Heizkreise versorgen. Räume, Heizkreise und Pumpen werden in der HA-Oberfläche hinzugefügt, bearbeitet und entfernt.

**Stand 0.5.0.** Die Integration startet im Beobachtungsmodus. Die Raumregler berechnen ihre Vorschläge aus den gemeldeten Zuständen, während bestehende Regler die Anlage bedienen können. Ein Vorschlag beschreibt eine mögliche Aktion. Die Wirkung anderer Schaltfolgen lässt sich damit nicht messen.

## Installation

Voraussetzung ist Home Assistant 2026.11 oder neuer.

In HACS unter **Benutzerdefinierte Repositories** dieses [GitHub-Repository](https://github.com/joker1501/ha-heizkreispilot) als **Integration** hinzufügen und HeizkreisPilot herunterladen. Nach einem Neustart von Home Assistant mit Schritt 2 fortfahren. Für die manuelle Installation bei Schritt 1 beginnen.

1. Kopiere den Ordner `custom_components/heizkreispilot` aus dem Paket in den gleichnamigen Unterordner deines Home-Assistant-Konfigurationsordners. Neben `configuration.yaml` liegt dann `custom_components/heizkreispilot/manifest.json`.
2. Starte Home Assistant neu. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen → HeizkreisPilot**.
3. Vergib einen Namen. Wenn du bereits ein Heizungsprofil als JSON-Datei hast, kannst du es in diesem Dialog laden.
4. Öffne **Konfigurieren → Heizkreis hinzufügen**. Gib dem Verteiler einen Namen und stelle ein, wie viele Ventile dort gleichzeitig eingeschaltet sein dürfen.
5. Lege unter **Raum hinzufügen** für jeden Raum den Heizkreis, Temperatursensor und Ventilschalter fest. Ein neues Raumthermostat startet ausgeschaltet mit 20 °C als einstellbarem Sollwert. Alternativ wählst du einen bestehenden Thermostat als Sollwertquelle. Dessen ursprüngliche ID und Zeitpläne bleiben verwendbar. Die Sollwertquelle darf denselben Aktor nicht zusätzlich schalten. Schaltet ein alter Thermostat das Ventil noch, hilft **Raum vom alten Thermostat übernehmen** (siehe [Umstieg von einem alten Thermostat](#umstieg-von-einem-alten-thermostat)).
6. Ergänze bei Bedarf Außen- und Vorlauftemperatursensor und richte die Pumpen ein. Temperaturquellen benötigen eine gültige Temperatureinheit. HA rechnet sie intern in Celsius um.

## Raumtemperaturen und Anwesenheit

Unter **Konfigurieren → Raumtemperaturen & Anwesenheit** kannst du Profile anlegen und nach Raum und Zielthermostat auswählen. Pro Thermostat gibt es ein Profil. Im Bad kannst du Fußboden und Heizkörper unterschiedliche Temperaturen geben. Bereits eingerichtete Raumthermostate und ihre Bereichszuordnungen bleiben bei einem Update erhalten.

Wähle einen HeizkreisPilot-Raumthermostat oder einen vorhandenen Heizkörperthermostat und die Temperatur in °C. Ein leeres Personenfeld ergibt eine konstante Temperatur. Wählst du Personen, gilt der Zuhause-Wert, sobald eine davon zuhause ist. Erst wenn alle zuverlässig abwesend sind und die Wartezeit abgelaufen ist, gilt der Abwesenheitswert. Ein Ausfall aller verlässlichen Anwesenheitssignale verhindert das Absenken. Nach einem Neustart beginnt die Wartezeit neu. Personen ohne Tracker und Gäste benötigen eine passende Auswahl bzw. ein konstantes Profil.

Unter **Vorhandener HA-Zeitplan** kannst du den Thermostat einer bestehenden Automation als Sollwertquelle auswählen. Bei identischer Quelle und Ziel zeigt HeizkreisPilot den laufenden Sollwert an. Bei verschiedenen Thermostaten übernimmt das Profil im aktiven Betrieb den Sollwert vom alten auf den neuen Thermostat, wenn beide einen Heizbetrieb melden. Damit können Zeitpläne, Szenen, manuelle Vorgaben und Boost-Timer weiterhin in der bestehenden Automation gepflegt werden. Eine reine Istwert-Verbindung vom Raumfühler zum Heizkörper bleibt sinnvoll.

Über **Profile importieren** lassen sich im Beobachtungsmodus mehrere Raumprofile zum vorhandenen Eintrag hinzufügen. Bereits gespeicherte abweichende Profile werden beim Import gemeldet.

Jedes Profil zeigt den berechneten Sollwert als Sensor sowie die Phase in seinen Attributen. Im Beobachtungsmodus werden ausschließlich Vorschläge berechnet. Aktive Profile setzen den Sollwert am Thermostat in den Betriebsarten Heizen oder Automatik und respektieren Aus. Der Thermostat regelt sein eigenes Ventil weiter. Externe Raumfühler-Kopplungen kannst du weiterverwenden. Vor Aktivierung sollten konkurrierende Zeitpläne für denselben Sollwert abgestimmt sein. Manuelle Sollwertänderungen am Thermostat werden im aktiven Profil wieder angeglichen, außer du hältst sie mit **Änderung am Thermostat halten** eine Zeit lang fest. Der Heizkörper fordert keine Pumpe an.

### Geräte, Boost und Fenster

Öffne **Konfigurieren → Raumtemperaturen & Anwesenheit → Geräte, Boost & Fenster bearbeiten** und wähle den Raum. Die Sonderregeln gelten für Profile, deren Sollwert HeizkreisPilot berechnet. Profile mit externer Sollwertquelle können ihre vorhandene HA-Automation weiterverwenden.

| Einstellung | Verhalten |
|---|---|
| Gerät oder Komfortsignal | Liefert bei Ein einen Komfortsollwert. Ein optionales Zeitfenster kann über Mitternacht reichen. |
| Zeitboost | Ein Wechsel von Aus auf Ein startet den Timer. Ein weiterer Wechsel startet die volle Dauer erneut. Nach dem Ablauf gilt wieder das passende Raumprofil. |
| Fensterkontakte | Ein offener Kontakt senkt nach der eingestellten Wartezeit auf den Lüftungssollwert. Nach dem Schließen wird neu entschieden. |
| Zuhause und Gäste | Personen und ein gemeinsames Zuhause-Signal lassen sich kombinieren. Der Gastschalter hält den Raum im Zuhause-Betrieb. |
| Wochenplan und Handbetrieb | Ein aktiver HA-Wochenplan liefert die eingestellte Temperatur oder die Zahl aus den Blockdaten unter `temperature` in °C. Alternativ legst du Zeitfenster direkt im Profil an. Ein Handschalter kann einen Zahlenhelfer als Sollwert wählen. |
| Änderung am Thermostat halten | Dreht jemand am Thermostat, hält HeizkreisPilot diesen Wert die eingestellten Minuten (Phase **Am Thermostat geändert**) und kehrt danach zum Profil zurück. 0 schaltet das aus. Ein Neustart beendet die Übersteuerung nicht. Wird der Thermostat auf den Profilwert zurückgedreht, endet sie sofort. |

Änderungen an Fensterkontakten, Personen, Schaltern, Wochenplan oder externer Sollwertquelle wertet HeizkreisPilot nach etwa zwei Sekunden aus. Zusätzlich prüft er alle Profile alle 15 Sekunden. Ein offenes Fenster hat Vorrang. Danach folgen Zeitboost, Handsollwert, eine Änderung am Thermostat, Abwesenheit, Gerätekomfort und Wochenplan bzw. Zeitfenster. Während einer kurzen Auslösung oder nach Ablauf des Boosts berechnet die Integration das dann gültige Profil. Zeitboosts gelten bis zum Ende oder bis zum nächsten Integrationsneustart. Die laufende Heizungsanlage benötigt weiterhin pro Thermostat einen zuständigen Sollwertgeber.

Auf der Profil-Geräteseite erscheinen **Profilsollwert**, **Grund für Sollwert**, bei eingerichtetem Boost **Boost endet** und bei gehaltenen Änderungen **Übersteuerung endet**. Diese Entitäten lassen sich als native HA-Kacheln zu einem Dashboard hinzufügen. Die Attribute des Profilsollwerts nennen außerdem die verbleibenden Boost-Minuten und ob der Thermostat den Sollwert bestätigt hat. Die übrigen Profilsensoren tragen keine Attribute.

### Zeitfenster

Unter **Konfigurieren → Raumtemperaturen & Anwesenheit → Zeitfenster bearbeiten** legst du pro Profil Zeitblöcke mit Wochentagen, Beginn, Ende und Temperatur an. Innerhalb eines Fensters gilt dessen Temperatur, sonst der Zuhause-Wert. Liegt das Ende vor dem Beginn, läuft das Fenster über Mitternacht; die Tage beziehen sich auf den Beginn. Überschneiden sich Fenster, gilt das erste in der Liste. Abwesenheit, Gerätekomfort, Boost, Fenster und Handbetrieb haben Vorrang. Ein Profil verwendet entweder Zeitfenster oder einen HA-Wochenplan.

### Eigener Wochenplan des Thermostats

Viele Heizkörperthermostate haben einen eigenen Wochenplan (Betriebsart **Automatik** oder ein Programm-Preset wie `week_program_1`). Er überschreibt den Profilsollwert an jedem Schaltpunkt. Im Raumprofil legst du fest, wie HeizkreisPilot damit umgeht:

| Stufe | Verhalten |
|---|---|
| Ignorieren | Keine Meldung. |
| Warnen (Standard) | Ein Reparaturhinweis unter **Einstellungen → Reparaturen** nennt den Thermostat, solange sein Programm läuft. |
| Auf Manuell stellen | Im aktiven Betrieb stellt HeizkreisPilot den Thermostat auf **Heizen** bzw. ein manuelles Preset. Bleibt das Programm länger als fünf Minuten aktiv, erscheint der Reparaturhinweis. Im Beobachtungsmodus wird nur gewarnt. |

Den Geräteplan selbst übernimmt HeizkreisPilot nicht. Lege die Zeiten bei Bedarf als Zeitfenster an.

### Heizkörper nach Raumtemperatur korrigieren

Unter **Konfigurieren → Raumtemperaturen & Anwesenheit → Heizkörperregelung bearbeiten** wählst du einen Heizkörper und dessen separaten Raumfühler. HeizkreisPilot vergleicht den gemessenen Raumwert mit dem Profilsollwert und berücksichtigt die vom Heizkörper gemeldete Temperatur. Bei zu kaltem Raum kann er dem Gerät einen höheren Sollwert senden. Oberhalb des Zielbands drückt er den Gerätesollwert nach unten. Die Korrektur ist auf standardmäßig ±3 °C und den Wertebereich des Geräts begrenzt. Der Gerätesollwert kann deshalb von der Wunschtemperatur im Raum abweichen. Das Ventil folgt weiterhin der Regelung in seinem Thermostat. Eine direkt schreibbare Ventilposition ist für diese Betriebsart daher nicht erforderlich.

Die Profil-Geräteseite zeigt den Raum-Sollwert und den **korrigierten Heizkörper-Sollwert** als getrennte Entitäten. Die Attribute des korrigierten Heizkörper-Sollwerts erfassen den Raumwert, den Thermostatwert und den Grund der Korrektur. Ein ungültiger oder zu alter Raumwert lässt den Regler auf den normalen Profilsollwert zurückfallen. Die Fensterregel verwendet direkt den Lüftungssollwert. Am Heizkörper muss **Heizen** aktiv sein.

Bei Aqara über Zigbee2MQTT kannst du zusätzlich den **Eingang für externe Temperatur** und die **Sensorwahl** desselben Geräts angeben. HeizkreisPilot sendet frische Raumwerte regelmäßig erneut, wählt bei einem Fühlerausfall **Intern** und wechselt erst nach einem passenden Rückmeldewert wieder zu **Extern**. Wenn eine bestehende Automation den Sensor separat überträgt, lässt du die beiden Felder frei oder übergibst diese Aufgabe bei der Aktivierung an HeizkreisPilot. Ein Profil, das denselben Thermostat nur als externe Sollwertquelle beobachtet, benötigt für die Übergabe einen eigenen Sollwert oder eine separate Quelle. Im Beobachtungsmodus sind Gerätekorrektur und Sensorverhalten in den Diagnosen sichtbar.

## Ventile und Pumpen

**Ventile.** Die Integration unterstützt schaltbare, stromlos geschlossene Stellantriebe. Bei Homematic IP Local setzt sie vor jedem Start `homematicip_local.switch_set_on_time`. Ein fehlgeschlagener Timer verhindert den Start. Bei gewöhnlichen `switch`-Ventilen plant HA das Ausschalten. Bei einem HA-Ausfall kann ein gewöhnlicher Ausgang bis zur Rückkehr von HA eingeschaltet bleiben. Für eine autonome Abschaltgrenze braucht er einen Gerätetimer. Modulierende 0–10-V-Ventile benötigen einen anderen Treiber.

**Relaispumpe.** Wähle den Pumpenschalter, die versorgten Kreise und die Öffnungszeit. Die Pumpe startet, sobald mindestens ein Ventilschalter dieser Kreise für die eingestellte Dauer eingeschaltet ist. Meldet kein Ventil mehr einen offenen Weg, bekommt die Pumpe einen Ausschaltbefehl. Das Verfahren setzt Anlagen voraus, bei denen die Umwälzpumpe so geschaltet werden darf. Die Ventilstellung wird aus der Schalterrückmeldung und Öffnungszeit abgeleitet.

**Druckgeregelte Pumpe.** Wähle die vorhandene Soll-Förderhöhe als `number` in Metern, die Entitäten für Betriebs- und Regelungsart und die beiden erlaubten Zustandswerte. Verwende die Rohwerte aus den HA-Entwicklerwerkzeugen. Fördergrenzen, Zuschlag je offenem Ventil und Nachtzeiten sind einstellbar. Die Regelung prüft die Sollwert-Rückmeldung und hält bei manueller Betriebsart, falscher Regelungsart oder unklaren Ventilzuständen weitere Druckänderungen zurück. Optional zeichnet sie Förderhöhe, Durchfluss, Leistung und Drehzahl von vorhandenen Sensoren auf. Die Kommunikation mit der Pumpe übernimmt deren Geräteintegration.

## Raumregelung und Diagnose

Der Regler plant alle fünf Minuten über drei Stunden voraus. Er berücksichtigt die Verzögerung von Ventil und Estrich, Mindestlaufzeit, Schaltpause und freie Plätze am Verteiler. Standardmäßig dauert ein Heizfenster 20 Minuten, ein Impuls mindestens 10 Minuten und die Pause zwischen zwei Impulsen mindestens 5 Minuten. Die Abschaltgrenze für einen zu warmen Raum hat Vorrang. Offene Impulse lassen sich pro Raum bei anhaltendem Bedarf verlängern.

Das Wärmemodell nutzt Außen- und Vorlauftemperatur für das Lernen. Es übernimmt neue Parameter erst nach einem Vergleich mit zeitlich späteren Beobachtungen. Ohne diese Zusatzsensoren arbeitet die Vorhersage mit Ersatzannahmen. Bei einem unbrauchbaren Raumsensor kann der Regler mit einer begrenzten, historisch oder durch das validierte Modell gestützten Grundlast weiterlaufen. Fehlt diese Grundlage, fordert er das Ausschalten des Raums an. Der Notbetrieb ist in der aktuellen Version auf 72 Stunden pro durchgehender Laufzeitepisode und höchstens 50 % Grundlast begrenzt.

Jeder Raum erhält einen Entscheidungssensor. Seine Attribute zeigen unter anderem die vorhergesagte Mindest- und Höchsttemperatur, die geschätzte Wartezeit und die gemeldete Ventilstellung. Der Pumpensensor zeigt den angestrebten Zustand bzw. die Soll-Förderhöhe. Vorhersagen, Wartezeit, angeforderte Impulsdauer sowie Mess- und Korrekturwerte der Pumpe ändern sich fast bei jeder Aktualisierung. Sie sind live sichtbar, werden aber nicht in der HA-Datenbank aufgezeichnet. Den Verlauf der Entscheidungen zeichnet HA weiterhin auf. Eine in HA separat gemessene Leistung oder ein Wärmemengenzähler ist für eine Verbrauchsauswertung aussagekräftiger als Ventillaufzeit.

Unter **Einstellungen → Geräte & Dienste → HeizkreisPilot → ⋮ → Diagnose herunterladen** erhältst du das Profil, die aktuellen Entscheidungen und die gelernten Raummodelle als JSON-Datei. Personen-Entitäten sind darin unkenntlich gemacht. Die laufenden Regelmeldungen jedes Raums erscheinen im HA-Protokoll auf Stufe `debug` für `custom_components.heizkreispilot`.

## Umstieg von einem alten Thermostat

HeizkreisPilot erkennt Thermostate, die ein Ventil der Anlage noch selbst schalten: generische Thermostate aus YAML oder der Oberfläche (`heater`), Thermostate, die das Ventil in ihren Attributen nennen, und die Paare `climate.thermostat_ki_<raum>` / `switch.heizungsaktor_<raum>` der früheren KI-Regelung. Solange ein solcher Thermostat nicht auf **Aus** steht, erscheint der Reparaturhinweis `actuator_conflict_<ventil>`, und die aktive Steuerung lässt sich nicht einschalten.

**Konfigurieren → Raum vom alten Thermostat übernehmen** listet diese Thermostate. Der Assistent übernimmt Fühler, Ventil und Sollwert in einen Raum. Gibt es schon einen Raum mit diesem Ventil, wird er aktualisiert und erhält einen eigenen HeizkreisPilot-Thermostat; ein bisher als Sollwertquelle genutzter alter Thermostat wird dabei abgelöst. Das gelernte Raummodell bleibt erhalten, solange Fühler und Ventil gleich bleiben. Die YAML des alten Thermostats bleibt unverändert. Schalte ihn vor der Übergabe auf **Aus**; danach verschwindet der Hinweis innerhalb einer Minute.

## Übergabe und Rückkehr

Prüfe in der Beobachtung die Raumzuordnungen, Temperaturen, Sollwerte und Pumpenrückmeldungen. Beende für den aktiven Betrieb die bisherigen Regler für genau diese Ventile und Pumpen. Geräteintegrationen für Aktor und Pumpe müssen weiterlaufen. Öffne dann **Konfigurieren → Betriebsart wechseln**, bestätige die Übergabe und aktiviere die Steuerung. Beobachte die erste Anforderung bis zur Ventilrückmeldung und die Reaktion der zugeordneten Pumpe.

Zur Rückkehr zuerst in den Beobachtungsmodus wechseln und anschließend die bisherigen Regler reaktivieren. Beim geordneten Entladen gibt HeizkreisPilot einfache Schaltausgänge durch einen Ausschaltbefehl frei. Ein bereits gestarteter Homematic-Impuls kann bis zu seiner hardwareseitig gesetzten Dauer auslaufen. Eine Druckpumpe behält ihren letzten übernommenen Sollwert.

Private Modelle und Laufzeitprotokolle liegen unter `heizkreispilot_data/<Eintrags-ID>` im HA-Konfigurationsordner. Die Integration benötigt keinen Zugriff auf die Dateien einer bestehenden AppDaemon-Installation. Beim Löschen des Eintrags entfernt HeizkreisPilot diesen Ordner mit allen gelernten Raummodellen. Lade vorher die Diagnose herunter, wenn du die Modelle aufbewahren willst.

## Entwicklung

Der Installationsordner enthält den vollständigen Quellcode. Die Simulationstests laufen ab Python 3.12 mit `python -m unittest discover -s tests -v`. Unter Windows wird zusätzlich das Paket `tzdata` benötigt. Die Tests simulieren Aktoren, Zeiten und Pumpenrückmeldungen. Für Installations- und Hardwaretests ist eine HA-Instanz mit den jeweiligen Geräteintegrationen erforderlich.
