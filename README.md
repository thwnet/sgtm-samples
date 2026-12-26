# SGTM Samples

Freie Sample-Instrumente (SFZ mit FLAC) für die Musiker-Apps von SGTM, zuerst NS4 Buddy.
Die Apps laden ein Instrument erst, wenn jemand es wählt.

Hier liegen nur Rezept und Werkzeuge. Die Samples selbst stehen als ZIP in den Releases
und auf dem Webserver der Apps.

## Ablauf

1. **`catalog.json`** pflegen: pro Paket Quelle (GitHub-Repo und fester Commit), welche Dateien,
   Haupt-SFZ, Lizenz und Namensnennung. Ändert sich der Inhalt eines Pakets, `version` erhöhen.
2. **Bauen:** `python3 -I tools/build.py` holt die Quellen nach `cache/`, wandelt WAV in FLAC,
   prüft, dass jede `.sfz` alle Samples findet, und schreibt `dist/packages/<id>-<version>.zip`
   und `dist/manifest.json`.
   Steht im Paket `"autoloop": {"crossfade": 0.4}`, bekommt jedes Sample der Haupt-SFZ eine Schleife mit
   Überblendung (`tools/autoloop.c`, baut sich selbst nach `cache/`): für gehaltene Klänge ohne Schleife,
   die sonst nach ein paar Sekunden verstummen. Der Build zeigt pro Sample Lage und Korrelation der Schleife.
   Seit 26.12.2026 sucht das Werkzeug zuerst Start und Ende, vor denen die Hüllkurve gleich verläuft (1,2 s in dB),
   und passt erst dann den Start an die Wellenform an: Flächen, die langsam an- und abschwellen (Soft Strings etwa
   9 dB alle 0,9 s), klangen sonst an der Schleife wie neu angespielt. Soft Strings, String Section Large und
   Stringesque sind damit als v3 mit 0,9 s Überblendung gebaut (Wahl Thomas nach Hörprobe); die übrigen
   Pakete mit Schleife sind noch v2 mit der alten Suche und bekommen die neue erst beim nächsten Build.
3. **Veröffentlichen:** `python3 -I tools/publish.py` legt für jede neue Paketversion einen Release
   `<id>-v<version>` mit der ZIP an und kopiert `manifest.json` in den Hauptordner.
   Committen und pushen.
4. **Auf den Server:** `python3 -I tools/deploy.py --site <domain>` lässt den Webserver per `wget`
   die neuen ZIPs und das Manifest holen und prüft die Grössen.

## Was die App sieht

```
https://<domain>/manifest.json
https://<domain>/packages/<id>-<version>.zip
```

`manifest.json` (Format 1) enthält `categories` (feste Liste, Reihenfolge = Menü, die App blendet leere aus) und listet pro Paket: `id`, `version`, `name` (de, en, it, es), `category`,
`apps`, `main` (Haupt-SFZ im ZIP), `license`, `credit`, `file` (relativ zum Manifest), `size`,
`unpacked_size`, `sha256`, `files`, `source`.
Im ZIP liegt alles unter `<id>/`, dazu `package.json` und die Lizenztexte der Quelle (`SOURCE-*`).
Dateinamen mit Version ändern sich nie: neue Inhalte bekommen eine neue Version.

## Regeln

- Nur Samples mit Lizenz, die Weitergabe in Apps erlaubt (CC0, CC BY). Lizenz vorher lesen.
- Bei CC BY gehört `credit` in die App (Lizenzseite).
- Jedes Paket hat genau eine `category` aus der Liste in `catalog.json`. Neue Kategorien hinten oder an passender Stelle ergänzen, Codes nie umbenennen.
- Keine Markennamen in `name`. In `credit` nur, wo die Namensnennung es verlangt.

## Lizenzen

Die Werkzeuge in diesem Repo: MIT. Die Samples behalten ihre eigene Lizenz, siehe `catalog.json`
und die `SOURCE-*`-Dateien in jedem Paket.
