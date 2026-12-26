#!/usr/bin/env python3
"""Lässt den Webserver die Pakete und manifest.json von GitHub holen.

  python3 -I tools/deploy.py --site samples.example.com [--dir samples] [--host sgtm] [--prune] [--dry-run]

Gedacht für Webspace mit eingeschränkter Shell (kein scp/sftp/rsync, keine Befehle direkt an ssh):
Das Skript öffnet eine interaktive Sitzung (`ssh -tt`) und schickt nur einfache Befehle
(ls, mkdir, wget, mv, rm). Jede Zeile einzeln, ohne ; | > &.

Ablage auf dem Server:  ~/web/<site>/public_html/manifest.json
                        ~/web/<site>/public_html/packages/<id>-<version>.zip
Quelle: Releases `<id>-v<version>` und manifest.json des gepushten Stands von origin/main.
"""
import argparse
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "thwnet/sgtm-samples"


def shell(host, lines):
    """Schickt Zeilen an eine interaktive Sitzung und gibt die Ausgabe zurück."""
    script = "\n".join(lines + ["exit"]) + "\n"
    r = subprocess.run(["ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host],
                       input=script, capture_output=True, text=True, timeout=3600)
    out = r.stdout + r.stderr
    if "forbidden" in out or "warning(s) left" in out:
        print(out)
        sys.exit("Der Server hat einen Befehl verweigert (siehe oben).")
    if not re.search(r"^\S+:~\$", out, re.M):
        print(out)
        sys.exit("Keine Verbindung. Ist SSH im Hoststar-Kundencenter freigeschaltet (Zeit, IP)?")
    return out


def output_lines(out):
    """Zeilen der Ausgabe ohne die Befehlszeilen (Echo und Prompt)."""
    lines = [l.strip() for l in out.replace("\r", "").splitlines()]
    return [l for l in lines if l and not re.match(r"^\S+:~\$", l)]


def pushed_commit():
    subprocess.run(["git", "fetch", "-q", "origin"], cwd=ROOT, check=True)
    return subprocess.run(["git", "rev-parse", "origin/main"], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", required=True, help="Domain-Ordner unter ~/web, z. B. samples.sgtm-apps.com")
    ap.add_argument("--host", default="sgtm", help="SSH-Host aus ~/.ssh/config")
    ap.add_argument("--dir", default="", help="Unterordner in public_html, z. B. samples")
    ap.add_argument("--prune", action="store_true", help="ZIPs löschen, die nicht im Manifest stehen")
    ap.add_argument("--dry-run", action="store_true", help="nur anzeigen, was geschickt würde")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9.-]+", a.site):
        sys.exit("Ungültiger Domain-Name")
    if a.dir and not re.fullmatch(r"[A-Za-z0-9_-]+", a.dir):
        sys.exit("Ungültiger Ordnername")

    commit = pushed_commit()
    manifest_path = os.path.join(ROOT, "manifest.json")
    local = subprocess.run(["git", "show", f"{commit}:manifest.json"], cwd=ROOT, capture_output=True, text=True)
    if local.returncode != 0:
        sys.exit("manifest.json ist auf origin/main nicht vorhanden: zuerst publish.py, committen, pushen")
    if open(manifest_path, encoding="utf-8").read() != local.stdout:
        print("Hinweis: lokales manifest.json weicht vom gepushten ab, verwendet wird der gepushte Stand.")
    manifest = json.loads(local.stdout)

    root = f"web/{a.site}/public_html" + (f"/{a.dir}" if a.dir else "")
    out = shell(a.host, [f"ls -1 web/{a.site}", f"ls -1 {root}/packages"])
    # Nur eine eigene Zeile «public_html» zählt; der Ordnername steht auch im Echo des Befehls.
    if "public_html" not in output_lines(out):
        sys.exit(f"~/web/{a.site}/public_html fehlt. Ist die Domain als eigene Website im Hosting angelegt?")
    on_server = set(re.findall(r"^([A-Za-z0-9._-]+\.zip)\s*$", out, re.M))

    wanted = {os.path.basename(p["file"]): p for p in manifest["packages"]}
    lines = [f"mkdir -p {root}/packages"]
    for name, p in wanted.items():
        if name in on_server:
            continue
        url = f"https://github.com/{REPO}/releases/download/{p['id']}-v{p['version']}/{name}"
        lines += [f"wget -q -O {root}/packages/{name}.part {url}",
                  f"mv {root}/packages/{name}.part {root}/packages/{name}"]
    if a.prune:
        for name in sorted(on_server - set(wanted)):
            lines.append(f"rm {root}/packages/{name}")
    raw = f"https://raw.githubusercontent.com/{REPO}/{commit}/manifest.json"
    lines += [f"wget -q -O {root}/manifest.json.part {raw}",
              f"mv {root}/manifest.json.part {root}/manifest.json",
              f"ls -l {root}/packages"]

    new = [n for n in wanted if n not in on_server]
    print(f"Server hat {len(on_server)} ZIPs, neu: {len(new)}" + (f" ({', '.join(new)})" if new else ""))
    if a.dry_run:
        print("\n".join(lines))
        return
    out = shell(a.host, lines)
    if "Permission denied" in out or "No such file or directory" in out:
        print(out)
        sys.exit("Der Server konnte nicht schreiben (siehe oben).")

    sizes = dict((m.group(2), int(m.group(1))) for m in
                 re.finditer(r"\s(\d+)\s+\w{3}\s+\d+\s+[\d:]+\s+([A-Za-z0-9._-]+\.zip)\s*$", out, re.M))
    bad = [n for n, p in wanted.items() if sizes.get(n) != p["size"]]
    if bad:
        print(out)
        sys.exit(f"Grösse stimmt nicht oder Datei fehlt: {', '.join(bad)}")
    print(f"Fertig: {len(wanted)} Pakete und manifest.json ({commit[:7]}) auf {a.site}")


if __name__ == "__main__":
    main()
