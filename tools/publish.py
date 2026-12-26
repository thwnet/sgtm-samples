#!/usr/bin/env python3
"""Lädt neue Pakete als GitHub-Releases hoch und legt manifest.json ins Repo.

  python3 -I tools/publish.py

Jede Paketversion bekommt einen eigenen, unveränderlichen Release `<id>-v<version>`
mit der ZIP-Datei. Schon vorhandene Releases werden nicht angefasst.
Danach liegt dist/manifest.json als manifest.json im Repo-Hauptordner: committen und pushen.
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")


def gh(*args, check=True):
    return subprocess.run(["gh", *args], cwd=ROOT, capture_output=True, text=True, check=check)


def main():
    manifest = json.load(open(os.path.join(DIST, "manifest.json"), encoding="utf-8"))
    existing = set(gh("release", "list", "--limit", "1000", "--json", "tagName", "--jq", ".[].tagName").stdout.split())
    for p in manifest["packages"]:
        tag = f"{p['id']}-v{p['version']}"
        if tag in existing:
            print(f"{tag}: schon da")
            continue
        zip_path = os.path.join(DIST, p["file"])
        if not os.path.exists(zip_path):
            sys.exit(f"{tag}: {zip_path} fehlt, zuerst tools/build.py")
        notes = f"{p['name']['en']}\n\n{p['credit']}\n\nsha256 {p['sha256']}"
        print(f"{tag}: lade hoch ({p['size'] / 1e6:.1f} MB)")
        gh("release", "create", tag, zip_path, "--title", f"{p['name']['en']} v{p['version']}", "--notes", notes)
    shutil.copy2(os.path.join(DIST, "manifest.json"), os.path.join(ROOT, "manifest.json"))
    print("manifest.json liegt im Repo: committen und pushen, dann tools/deploy.py")


if __name__ == "__main__":
    main()
