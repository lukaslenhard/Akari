# Teil 2: Weniger Tokens pro Blatt

Ziel: mindestens 40 % weniger Tokens pro ausgefülltem Blatt. Etwas Qualitätsverlust ist erlaubt, aber keine Antwort, die vorher richtig war, darf falsch werden.

Ergebnis: **−70 % Tokens im Schnitt** (55–81 % pro Blatt). Keine vorher richtige Antwort ist falsch geworden.

## Messung

`scripts/token_messung.py blatt.pdf --out messung.json` füllt ein PDF mit dem aktuellen Code aus und schreibt Folgendes als JSON: Tokens pro Claude-Aufruf (input, output, cache_read, cache_write), die Summe, beim Abo das Kosten-Äquivalent in USD laut Claude Code sowie alle Antworten zum Vergleichen.

Alle Läufe nutzen das Abo-Backend (`claude -p`, Opus, Plan mit effort `high`) und echte Blätter aus der Ablage:

| Blatt | Seiten | Art |
|---|---|---|
| `Ethik/…/01_RAF_Skript_mit_Fragen.pdf` | 7 | Freitext, Lückentabelle, Begriffe (auf dem Server schon ausgefüllt) |
| `LF9/…/01_Paketreise_von_PC1_zum_Webserver.pdf` | 2 | Frame-Tabelle, Netzwerk-Fragen, Subnetting |
| `LF9/…/03_Multiple_Choice_Zusatzaufgaben_Subnetting.pdf` | 2 | Ankreuzen, Text nur als Vektorgrafik (keine Layoutliste) |

Auf dem Server gibt es nur zwei ausgefüllte Blätter. Das zweite (`01_Gruppenarbeit_Datenbanktypen`) hat der alte Code im Vergleichslauf als „kein Arbeitsblatt“ eingestuft (nur Namenskästen), deshalb taugt es nicht zum Vergleich. Statt seiner sind zwei Netzwerk-Blätter mit eindeutig prüfbaren Antworten dabei.

## Tokens vorher/nachher

„Summe“ = input + output + cache_read + cache_write über alle Claude-Aufrufe eines Blatts. Der Code wurde nach der Änderung zweimal gemessen (Lauf 1 und Lauf 2).

| Blatt | vorher | nachher Lauf 1 | nachher Lauf 2 | Ersparnis (Lauf 2) |
|---|---:|---:|---:|---:|
| RAF (7 S.) | 342.936 | 62.510 | 65.575 | **−80,9 %** |
| Paketreise (2 S.) | 151.341 | 36.538 | 38.568 | **−74,5 %** |
| Subnetting MC (2 S.) | 57.317 | 25.880 | 25.655 | **−55,2 %** |
| **Schnitt pro Blatt** | | | | **−70,2 %** |

Andere Kennzahlen (vorher → nachher Lauf 2):

| Blatt | Aufrufe | Output-Tokens | Kosten-Äquivalent laut Claude Code |
|---|---|---:|---:|
| RAF | 3 → 2 | 18.516 → 12.814 | 1,25 $ → 0,65 $ (−48 %) |
| Paketreise | 3 → 2 | 10.587 → 9.539 | 0,61 $ → 0,40 $ (−35 %) |
| Subnetting MC | 2 → 2 | 3.492 → 2.926 | 0,28 $ → 0,23 $ (−19 %) |

Die Kosten sinken weniger als die Tokens. Grund: Vorher kam der größte Teil der Tokens aus billigen Cache-Lesezugriffen (jeder Read-Aufruf und jede Prüfrunde las den ganzen Verlauf neu). Jetzt dominieren der Cache-Schreibvorgang einer frischen Claude-Code-Sitzung und die Output-Tokens des Plans. Den Plan (effort `high`) haben wir bewusst nicht angefasst, weil an ihm die Qualität der Antworten hängt.

## Was sich geändert hat

| Änderung | Wirkung |
|---|---|
| **Abo: Bilder und Layoutliste direkt in der Nachricht** (`--input-format stream-json`) statt über Dateien und das Read-Werkzeug | Vorher 6–16 Turns pro Aufruf, und jeder Turn las den ganzen Kontext neu. Jetzt 2 Turns. Abo und API bekommen dieselbe Nachricht (`_content`). |
| **Prüfrunde in frischem Kontext**: kein `--resume` bzw. kein Plan-Verlauf, keine Plan-Bilder, keine Layoutliste. Dafür eine kompakte nummerierte Eintragsliste. | Die Prüfrunde liest den Plan nicht mehr mit. |
| **Prüfrunde liefert nur Korrekturen**: `remove` (Nummern) + `items` (nur neue/ersetzende Einträge), `appendix_changed`. | Unveränderte Antworten werden nicht neu erzeugt (weniger Output). Die Prüfrunde kann richtige Antworten nicht mehr versehentlich umschreiben. |
| Die Prüfrunde ändert die Notizen für den Schüler nicht mehr | Sonst standen dort Korrekturhinweise statt Hinweisen für den Schüler (in Lauf 1 aufgefallen) |
| Prüfrunde mit effort `medium` (`AKARI_REVIEW_EFFORT`) | Weniger Denk-Tokens |
| Eine Prüfrunde statt zwei (`AKARI_VERIFY_ROUNDS=1`) | Kein zweiter Durchlauf |
| Geprüft werden nur Seiten mit Einträgen, mit höchstens 85 DPI. Das Lösungsblatt wird nicht mehr als Bild geprüft. | Kleinere und weniger Bilder |
| Layoutliste kürzer: `T …` mit höchstens 80 Zeichen Text, `b=`/`sz=` kurz; `MAX_ITEMS` 400 → 150 | Weniger Input bei textlastigen Seiten |

Sicherung: Will die Prüfrunde alle Einträge löschen, ohne Ersatz zu liefern, bleiben die bisherigen Antworten stehen.

## Vergleich der Antworten

Jeder Eintrag wurde über Seite und Position zugeordnet und der Text verglichen. Unterschiede wurden am Blatt beurteilt.

- **Subnetting MC:** Alle 9 Kreuze sind in beiden Läufen identisch mit vorher (Lage ±3 pt), alle fachlich richtig.
- **Paketreise:** Alle MAC- und IP-Adressen, Ports und Subnetz-Werte (Netz-ID .24, Broadcast .27, 2 Hosts) sind identisch. Die Unterschiede sind nur Formulierungen oder Zusätze, z. B. „AD (R1)“ statt „AD“ oder „HTTP-Anfrage“ statt „HTTP-Request“. In Lauf 2 fehlen bei Zusatz c die (unveränderten) Felder „Daten“ und „FCS“. Das ist weniger vollständig, aber nicht falsch.
- **RAF:** Jahreszahlen, Namen, Opferzahl (34 Morde), Gründungsdatum (14. 5. 1970) und die Lückentabelle sind gleich. Die Namenslisten der Generationen sind teils anders ausgewählt (z. B. Wisniewski und R. C. Wagner statt Hofmann und Albrecht), alle Genannten gehören zur jeweiligen Generation. Neu bei der 3. Generation ist Andrea Klump, die je nach Quelle zur 3. Generation oder zu ihrem Umfeld gezählt wird. Die bisherigen Namen bleiben richtig. Bei Aufgabe 15 gab es in Lauf 1 kein Lösungsblatt, sondern eine kleinere Antwort direkt im Feld. In Lauf 2 gibt es das Lösungsblatt wieder.
- **Ergebnis: keine Antwort, die vorher richtig war, ist jetzt falsch.**

Spürbarer Qualitätsverlust: Die schwächere Prüfrunde ist bei der Platzierung weniger streng. Beim RAF-Blatt hatte die alte Prüfrunde die sehr kleine Schrift bei Aufgabe 10 gekürzt. Die neue lässt sie stehen, die Schrift ist klein, aber lesbar. Die Antworten selbst schwanken zwischen zwei Läufen ohnehin, mit altem wie mit neuem Code.

## Tests

`tests/test_tokens.py` testet ohne Netz mit einem Fake-Client:
- Prüfrunde ohne Plan-Verlauf und Layoutliste, nur Seiten mit Einträgen, kleinere Bilder, `REVIEW_EFFORT`
- Korrekturen ändern nur die genannten Einträge, Lösungsblatt und Notizen bleiben
- Prüfrunde kann nicht alle Antworten löschen
- Eintragsliste gibt den Text exakt wieder
- kurze Layoutzeilen

`tests/test_akari.py`: Der Fake `claude` liest jetzt stream-json von stdin. Geprüft wird: Bilder kommen direkt in der Nachricht, keine Werkzeuge, kein `--resume`.

Stand: 76 Tests grün.
