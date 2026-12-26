#!/usr/bin/env python3
"""Baut aus catalog.json die Pakete (ZIP) und manifest.json.

  python3 -I tools/build.py            # alle Pakete
  python3 -I tools/build.py tine-ep-77 # nur einzelne (manifest enthält trotzdem alle schon gebauten)

Quellen kommen von einem festen Stand und bleiben in cache/:
  {"repo", "commit"}                 Tarball von GitHub
  {"repo", "commit", "sparse": [..]} nur diese Pfade (git sparse checkout), für grosse Repos wie VCSL
  {"hf", "revision", "path"}         Ordner eines Datensatzes auf Hugging Face
  {"url", "sha256"}                  Archiv (.tar.xz, .tar.gz, .zip) von einer festen Adresse, Prüfsumme Pflicht
Ergebnis in dist/: packages/<id>-<version>.zip und manifest.json.
WAV wird mit `flac` nach FLAC gewandelt, die .sfz-Verweise werden angepasst.
Mit "autoloop": {"crossfade": 0.4} im Paket bekommt jedes Sample der Haupt-SFZ eine Schleife mit
Überblendung (tools/autoloop.c), für gehaltene Klänge, deren Samples sonst nach ein paar Sekunden enden.
"""
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache")
DIST = os.path.join(ROOT, "dist")
PACKAGES = os.path.join(DIST, "packages")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
AUDIO = (".flac", ".wav", ".ogg", ".aif", ".aiff")


def fetch_source(repo, commit):
    """Holt den Tarball eines Commits und entpackt ihn, gibt den Quellordner zurück."""
    os.makedirs(CACHE, exist_ok=True)
    key = repo.replace("/", "__") + "-" + commit[:12]
    folder = os.path.join(CACHE, key)
    if os.path.isdir(folder):
        return folder
    tarball = folder + ".tar.gz"
    if not os.path.exists(tarball):
        url = f"https://codeload.github.com/{repo}/tar.gz/{commit}"
        print(f"  lade {url}")
        with urllib.request.urlopen(url) as r, open(tarball + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.rename(tarball + ".part", tarball)
    tmp = folder + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with tarfile.open(tarball) as t:
        t.extractall(tmp, filter="data")
    inner = os.listdir(tmp)
    if len(inner) != 1:
        sys.exit(f"Unerwarteter Tarball-Aufbau: {inner}")
    os.rename(os.path.join(tmp, inner[0]), folder)
    os.rmdir(tmp)
    return folder


def fetch_sparse(repo, commit, paths):
    """Holt nur die angegebenen Pfade eines Commits (ohne die übrigen Blobs), gibt den Ordner zurück."""
    os.makedirs(CACHE, exist_ok=True)
    tag = hashlib.sha256("\n".join(paths).encode()).hexdigest()[:8]
    folder = os.path.join(CACHE, repo.replace("/", "__") + "-" + commit[:12] + "-" + tag)
    if os.path.isdir(folder):
        return folder
    tmp = folder + ".part"
    shutil.rmtree(tmp, ignore_errors=True)
    git = ["git", "-C", tmp]
    subprocess.run(["git", "init", "-q", tmp], check=True)
    subprocess.run(git + ["remote", "add", "origin", f"https://github.com/{repo}.git"], check=True)
    subprocess.run(git + ["sparse-checkout", "set", "--no-cone", *paths], check=True)
    print(f"  lade {repo}@{commit[:12]} (nur {len(paths)} Pfade)")
    subprocess.run(git + ["fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit], check=True)
    subprocess.run(git + ["checkout", "-q", "FETCH_HEAD"], check=True)
    shutil.rmtree(os.path.join(tmp, ".git"))
    os.rename(tmp, folder)
    return folder


def fetch_hf(dataset, revision, path):
    """Holt einen Ordner eines Hugging-Face-Datensatzes zu einem festen Stand, gibt den Ordner zurück."""
    os.makedirs(CACHE, exist_ok=True)
    folder = os.path.join(CACHE, "hf__" + dataset.replace("/", "__") + "-" + revision[:12] + "-" + path.replace("/", "_"))
    if os.path.isdir(folder):
        return folder
    tmp = folder + ".part"
    os.makedirs(tmp, exist_ok=True)
    api = f"https://huggingface.co/api/datasets/{dataset}/tree/{revision}/{urllib.parse.quote(path)}?recursive=true"
    files = []
    while api:
        with urllib.request.urlopen(api) as r:
            files += [x for x in json.load(r) if x["type"] == "file"]
            links = r.headers.get("Link") or ""
        m = re.search(r'<([^>]+)>;\s*rel="next"', links)
        api = m.group(1) if m else None
    print(f"  lade {len(files)} Dateien von huggingface.co/datasets/{dataset}@{revision[:12]}/{path}")
    for x in files:
        rel = os.path.relpath(x["path"], path)
        if rel.startswith("..") or os.path.isabs(rel):
            sys.exit(f"Unerwarteter Pfad: {x['path']}")
        dest = os.path.join(tmp, rel)
        if os.path.exists(dest) and os.path.getsize(dest) == x["size"]:
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        url = f"https://huggingface.co/datasets/{dataset}/resolve/{revision}/{urllib.parse.quote(x['path'])}"
        with urllib.request.urlopen(url) as r, open(dest + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        if os.path.getsize(dest + ".part") != x["size"]:
            sys.exit(f"Grösse stimmt nicht: {x['path']}")
        os.rename(dest + ".part", dest)
    os.rename(tmp, folder)
    return folder


def fetch_url(url, sha256):
    """Holt ein Archiv, prüft die Prüfsumme und entpackt es. Hat es genau einen Ordner, ist der die Wurzel."""
    os.makedirs(CACHE, exist_ok=True)
    folder = os.path.join(CACHE, "url-" + sha256[:16])
    if not os.path.isdir(folder):
        archive = folder + "-" + os.path.basename(urllib.parse.urlparse(url).path)
        if not os.path.exists(archive):
            print(f"  lade {url}")
            with urllib.request.urlopen(url) as r, open(archive + ".part", "wb") as f:
                shutil.copyfileobj(r, f)
            os.rename(archive + ".part", archive)
        if hashlib.sha256(open(archive, "rb").read()).hexdigest() != sha256:
            sys.exit(f"Prüfsumme stimmt nicht: {url}")
        tmp = folder + ".part"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        if archive.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                for name in z.namelist():
                    if name.startswith("/") or ".." in name.split("/"):
                        sys.exit(f"Unsicherer Pfad im Archiv: {name}")
                z.extractall(tmp)
        else:
            with tarfile.open(archive) as t:
                t.extractall(tmp, filter="data")
        os.rename(tmp, folder)
    inner = [n for n in os.listdir(folder) if not n.startswith(".")]
    return os.path.join(folder, inner[0]) if len(inner) == 1 and os.path.isdir(os.path.join(folder, inner[0])) else folder


def source_dir(src):
    """Ordner der Quelle; `path` darin ist die Wurzel des Pakets."""
    if "hf" in src:
        return fetch_hf(src["hf"], src["revision"], src["path"]), ""
    if "url" in src:
        return fetch_url(src["url"], src["sha256"]), src.get("path", "")
    if "sparse" in src:
        return fetch_sparse(src["repo"], src["commit"], src["sparse"]), src.get("path", "")
    return fetch_source(src["repo"], src["commit"]), src.get("path", "")


def source_info(src):
    if "hf" in src:
        return {"hf": src["hf"], "revision": src["revision"], "path": src["path"]}
    if "url" in src:
        return {"url": src["url"], "sha256": src["sha256"]}
    return {"repo": src["repo"], "commit": src["commit"]}


def matches(rel, patterns):
    name = os.path.basename(rel)
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(rel, p) for p in patterns)


DEFINE_RE = re.compile(r"\s*#define\s+(\$[A-Za-z0-9_]+)\s+(\S+)")
SAMPLE_RE = re.compile(r"\b(sample|default_path)=(.+?)(?=\s+[A-Za-z0-9_]+=|\s*<|\s*$)")


INCLUDE_RE = re.compile(r'\s*#include\s+"([^"]+)"')


def sfz_lines(path, root, defines, depth=0):
    """Zeilen einer .sfz-Datei mit aufgelösten #define und #include (relativ zum Ordner der Haupt-SFZ, wie im Leser der App)."""
    if depth > 8:
        sys.exit(f"#include zu tief: {path}")
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.split("//", 1)[0]
            m = DEFINE_RE.match(line)
            if m:
                defines[m.group(1)] = m.group(2)
                continue
            for name in sorted(defines, key=len, reverse=True):
                line = line.replace(name, defines[name])
            m = INCLUDE_RE.match(line)
            if m:
                inc = os.path.normpath(os.path.join(root, m.group(1).replace("\\", "/")))
                if not os.path.exists(inc):
                    sys.exit(f"#include fehlt: {m.group(1)} in {path}")
                out += sfz_lines(inc, root, defines, depth + 1)
                continue
            out.append(line)
    return out


def sfz_references(sfz_path):
    """Liefert alle Sample-Pfade einer .sfz-Datei samt #include, relativ zu ihrem Ordner."""
    refs = []
    default_path = ""
    for line in sfz_lines(sfz_path, os.path.dirname(sfz_path), {}):
        for key, value in SAMPLE_RE.findall(line):
            value = value.strip().replace("\\", "/")
            if key == "default_path":
                default_path = value
            elif not value.startswith("*"):  # *sine, *noise usw. sind eingebaut
                refs.append(os.path.normpath(default_path + value))
    return refs


AUTOLOOP_SRC = os.path.join(ROOT, "tools", "autoloop.c")
AUTOLOOP_BIN = os.path.join(CACHE, "autoloop")


def autoloop_tool():
    """Baut tools/autoloop.c nach cache/autoloop, wenn nötig."""
    if not os.path.exists(AUTOLOOP_BIN) or os.path.getmtime(AUTOLOOP_BIN) < os.path.getmtime(AUTOLOOP_SRC):
        os.makedirs(CACHE, exist_ok=True)
        subprocess.run(["cc", "-O2", "-o", AUTOLOOP_BIN, AUTOLOOP_SRC, "-lm"], check=True)
    return AUTOLOOP_BIN


def loop_sample(path, crossfade):
    """Schleife mit Überblendung in ein FLAC rechnen. Gibt (start, ende exklusiv, korrelation, rate) zurück."""
    tool = autoloop_tool()
    wav_in, wav_out = path + ".in.wav", path + ".out.wav"
    try:
        subprocess.run(["flac", "-s", "-d", "-f", "-o", wav_in, path], check=True)
        r = subprocess.run([tool, wav_in, wav_out, str(crossfade)], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f"autoloop: {r.stderr.strip()}")
        start, end, corr = r.stdout.split()
        subprocess.run(["flac", "-s", "--best", "-f", "-o", path, wav_out], check=True)
        rate = int(subprocess.run(["metaflac", "--show-sample-rate", path], capture_output=True, text=True, check=True).stdout)
        return int(start), int(end), float(corr), rate
    finally:
        for p in (wav_in, wav_out):
            if os.path.exists(p):
                os.remove(p)


def apply_autoloop(main, crossfade):
    """Jedes Sample der Haupt-SFZ bekommt eine Schleife; hinter jede `sample=`-Zeile kommen loop_mode, loop_start, loop_end."""
    root = os.path.dirname(main)
    done = {}
    out = []
    default_path = ""
    for line in open(main, encoding="utf-8", errors="replace").read().split("\n"):
        code = line.split("//", 1)[0]
        if INCLUDE_RE.match(code) or DEFINE_RE.match(code):
            sys.exit(f"autoloop kann noch kein #include/#define: {main}")
        extra = ""
        for key, value in SAMPLE_RE.findall(code):
            value = value.strip().replace("\\", "/")
            if key == "default_path":
                default_path = value
            elif not value.startswith("*"):
                path = os.path.normpath(os.path.join(root, default_path + value))
                if path not in done:
                    done[path] = loop_sample(path, crossfade)
                    s, e, corr, rate = done[path]
                    note = "" if (e - s) / rate >= 1 else "  (kurz!)"
                    print(f"  Schleife {os.path.basename(path)}: {s / rate:.2f}–{e / rate:.2f} s, Korrelation {corr:.2f}{note}")
                s, e, _, _ = done[path]
                extra += f"\nloop_mode=loop_continuous loop_start={s} loop_end={e - 1}"
        out.append(line + extra)
    open(main, "w", encoding="utf-8").write("\n".join(out))
    return len(done)


def stage_package(pkg):
    src = pkg["source"]
    repo_dir, sub = source_dir(src)
    base = os.path.join(repo_dir, sub)
    if not os.path.isdir(base):
        sys.exit(f"{pkg['id']}: Pfad fehlt in der Quelle: {src.get('path')}")

    stage = os.path.join(DIST, "stage", pkg["id"])
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)

    for dirpath, _, files in os.walk(base):
        for name in files:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, base)
            if matches(rel, src["include"]):
                dest = os.path.join(stage, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(full, dest)

    for lic in src.get("license_files", []):
        p = os.path.join(repo_dir, lic)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(stage, "SOURCE-" + os.path.basename(lic)))

    # WAV -> FLAC
    wavs = [os.path.join(d, n) for d, _, fs in os.walk(stage) for n in fs if n.lower().endswith(".wav")]
    if wavs:
        if not shutil.which("flac"):
            sys.exit("flac fehlt (brew install flac)")
        for w in wavs:
            r = subprocess.run(["flac", "-s", "--best", "-f", "-o", w[:-4] + ".flac", w], capture_output=True, text=True)
            if r.returncode != 0:
                # FLAC kennt keine Gleitkomma-WAV: erst nach 24 Bit Ganzzahl wandeln (macOS afconvert).
                tmp = w[:-4] + ".int24.wav"
                subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI24", w, tmp], check=True)
                subprocess.run(["flac", "-s", "--best", "-f", "-o", w[:-4] + ".flac", tmp], check=True)
                os.remove(tmp)
                print(f"  {os.path.basename(w)}: Gleitkomma, als 24 Bit gewandelt")
            os.remove(w)
        for d, _, fs in os.walk(stage):
            for n in fs:
                if n.lower().endswith(".sfz"):
                    p = os.path.join(d, n)
                    text = open(p, encoding="utf-8", errors="replace").read()
                    open(p, "w", encoding="utf-8").write(re.sub(r"\.wav\b", ".flac", text, flags=re.I))

    main = os.path.join(stage, pkg["main"])
    if not os.path.exists(main):
        sys.exit(f"{pkg['id']}: Haupt-SFZ fehlt: {pkg['main']}")
    if "autoloop" in pkg:
        n = apply_autoloop(main, pkg["autoloop"].get("crossfade", 0.4))
        print(f"  {n} Samples mit Schleife")

    # Jedes Sample, das die Haupt-SFZ (mit #include) braucht, muss da sein
    missing = []
    used = set()
    d = os.path.dirname(main)
    for ref in sfz_references(main):
        target = os.path.normpath(os.path.join(d, ref))
        used.add(target)
        if not os.path.exists(target):
            missing.append(f"{pkg['main']} -> {ref}")
    if missing:
        sys.exit(f"{pkg['id']}: {len(missing)} Samples fehlen, z. B.\n  " + "\n  ".join(missing[:10]))
    unused = [os.path.relpath(os.path.join(d, n), stage) for d, _, fs in os.walk(stage) for n in fs
              if n.lower().endswith(AUDIO) and os.path.normpath(os.path.join(d, n)) not in used]
    if unused:
        print(f"  Hinweis: {len(unused)} Audiodateien werden von keiner .sfz benutzt (z. B. {unused[0]})")

    info = {k: pkg[k] for k in ("id", "version", "name", "category", "main", "license", "credit")}
    info["source"] = source_info(src)
    with open(os.path.join(stage, "package.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    return stage


def write_zip(stage, pkg):
    os.makedirs(PACKAGES, exist_ok=True)
    name = f"{pkg['id']}-{pkg['version']}.zip"
    out = os.path.join(PACKAGES, name)
    files = sorted(os.path.relpath(os.path.join(d, n), stage) for d, _, fs in os.walk(stage) for n in fs)
    unpacked = 0
    with zipfile.ZipFile(out + ".part", "w") as z:
        for rel in files:
            full = os.path.join(stage, rel)
            data = open(full, "rb").read()
            unpacked += len(data)
            zi = zipfile.ZipInfo(f"{pkg['id']}/{rel}", ZIP_TIME)
            zi.external_attr = 0o644 << 16
            zi.compress_type = zipfile.ZIP_STORED if rel.lower().endswith(AUDIO) else zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    os.replace(out + ".part", out)
    h = hashlib.sha256(open(out, "rb").read()).hexdigest()
    return {"file": f"packages/{name}", "size": os.path.getsize(out), "unpacked_size": unpacked,
            "sha256": h, "files": len(files)}


def main():
    catalog = json.load(open(os.path.join(ROOT, "catalog.json"), encoding="utf-8"))
    wanted = set(sys.argv[1:])
    ids = [p["id"] for p in catalog["packages"]]
    if len(ids) != len(set(ids)):
        sys.exit("Doppelte id in catalog.json")
    cat_ids = [c["id"] for c in catalog["categories"]]
    if len(cat_ids) != len(set(cat_ids)):
        sys.exit("Doppelte Kategorie in catalog.json")
    wrong = [f"{p['id']}: {p['category']}" for p in catalog["packages"] if p["category"] not in cat_ids]
    if wrong:
        sys.exit("Unbekannte Kategorie: " + ", ".join(wrong))
    unknown = wanted - set(ids)
    if unknown:
        sys.exit(f"Unbekannt: {', '.join(sorted(unknown))}")

    manifest_path = os.path.join(DIST, "manifest.json")
    old = {}
    if os.path.exists(manifest_path):
        old = {p["id"]: p for p in json.load(open(manifest_path, encoding="utf-8"))["packages"]}

    entries = []
    for pkg in catalog["packages"]:
        zip_name = os.path.join(PACKAGES, f"{pkg['id']}-{pkg['version']}.zip")
        if wanted and pkg["id"] not in wanted:
            prev = old.get(pkg["id"])
            if prev and prev["version"] == pkg["version"] and os.path.exists(zip_name):
                entries.append(prev)
            continue
        print(f"{pkg['id']} v{pkg['version']}")
        stage = stage_package(pkg)
        z = write_zip(stage, pkg)
        print(f"  {z['files']} Dateien, ZIP {z['size'] / 1e6:.1f} MB, entpackt {z['unpacked_size'] / 1e6:.1f} MB")
        entry = {k: pkg[k] for k in ("id", "version", "name", "category", "apps", "main", "license", "credit")}
        entry.update(z)
        entry["source"] = source_info(pkg["source"])
        entries.append(entry)

    manifest = {
        "format": 1,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "categories": catalog["categories"],
        "packages": entries,
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    total = sum(e["size"] for e in entries)
    print(f"manifest.json: {len(entries)} Pakete, zusammen {total / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
