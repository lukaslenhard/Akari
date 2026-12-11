# Teil 1: Code-Qualität und Bugs

Verhalten bleibt gleich. Jeder Bug hat einen Test, der auf dem alten Code fehlschlägt. Stand: 71 Tests grün, inkl. Browser-Durchlauf (headless Chromium).

## Web, Konten, Claude-Anmeldung (`tests/test_fixes_web.py`)
| Bug | Folge vorher | Fix |
|---|---|---|
| Login-Bremse ignorierte Groß-/Kleinschreibung und Leerzeichen im Namen | Bremse umgehbar | Name normalisiert, Versuch sofort gezählt |
| Eigener erfolgreicher Login setzte die Bremse für alle zurück | Angreifer konnte Bremse leeren | Nur der eigene Versuch wird entfernt |
| `cf-connecting-ip` von jedem Client geglaubt | IP fälschbar | Nur von `AKARI_TRUSTED_PROXIES` |
| Neues Konto erbte alten, nicht leeren Ordner gleichen Namens | Fremde Dateien sichtbar | Freier Ordner mit `-2`, `-3` … |
| HTML/SVG aus der Ablage inline ausgeliefert | Stored XSS | Nur PDF/Bilder inline, Rest als Download, `nosniff` |
| Kaputter Glas-Wert in Einstellungen | 500 | Fallback 0.78 |
| Fehlertext der Anmeldeseite aus der URL übernommen | Text-Injection | Feste Fehlertexte |
| Token/URL aus `setup-token` halb gelesen | Kaputtes Token gespeichert | Nur vollständige Zeilen |
| settings/claude/users.json nicht atomar geschrieben | Kaputte Datei bei Absturz | `jsonio.write_json` (tmp + replace) |

## Ausfüll-Pipeline (`tests/test_fixes_pipeline.py`)
| Bug | Fix |
|---|---|
| Gedrehte Seiten: Antworten im falschen Feld | Layout und Raster in Anzeige-Koordinaten |
| Fehler in der Prüfrunde verwarf das fertige Ergebnis und rechnete neu ab | Ergebnis bleibt, Hinweis in Notizen |
| Leere Korrekturliste löschte alle Antworten | Vorherige Antworten bleiben |
| `APIError` beim Streamen nicht abgefangen | wird zu `FillError` |
| Temp-Ordner und PDF-Dokumente bei Fehlern nicht aufgeräumt | `TemporaryDirectory`, `with`/`finally` |
| Viewer: paralleles Rendern derselben Seite → `FileNotFoundError` | Eindeutige Temp-Namen |
| Fehler beim Verschieben ins `Originale` markierte fertiges Blatt als Fehler | Nur geloggt |

## Ablage (`tests/test_fixes_files.py`)
| Bug | Fix |
|---|---|
| `.directory` im alten Lehrjahr-Ordner: Umstellung lief erneut und nahm alle Fächer aus | Punktdateien zählen nicht, Fächer nie ausgenommen |
| Ordnen: Fehler mittendrin ließ Dateien im Zwischenordner, kein Journal | Journal vorher, vollständiges Zurückrollen |
| Undo konnte neue Dateien überschreiben | Über Zwischenordner, nie überschreiben |
| Watcher-Thread starb bei einem Fehler; folgte Symlinks nach außen | Fehler pro Scan geloggt, Symlinks übersprungen |
| 0-Byte-Datei löste Dauerscan aus | Leere Einträge nicht gemerkt |
| Kaputtes ZIP/abgebrochener Upload ließ Ordner im Eingang | Aufräumen bei jedem Fehler |
| Eingang-Liste: 500 bei verschwundenem Eintrag | Eintrag übersprungen |
| `soffice`: geteiltes Profil, Waisenprozesse bei Timeout | Eigenes Profil je Aufruf, Prozessgruppe beenden |
| Parallele Ablage vergab gleiche Nummern | Lock um Nummernvergabe |
| `_ausgef` als Teilstring („ausgefallen“) | Exaktes Kennzeichen am Ende |
| `set_ausgenommen` nicht atomar | `write_json` |

## Nach dem Deploy
- `/etc/akari.env`: `AKARI_TRUSTED_PROXIES=<IP des cloudflared-LXC>` setzen, sonst teilen sich alle Nutzer die Tunnel-IP in der Login-Bremse.
- Bestehende Daten (Ablage, state.json, users.json, settings.json, claude.json) laden unverändert (`tests/test_compat.py`).
