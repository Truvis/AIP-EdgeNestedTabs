#!/usr/bin/env python3
"""Build release artifacts for TabTint. The same package works in Chrome and Edge.

  dist/tabtint-<ver>.zip   -> upload to the Chrome Web Store and/or Edge Add-ons
                              (Partner Center), or unzip and "Load unpacked"
  dist/tabtint-<ver>.crx   -> self-hosted forced install (only with --crx; needs a Chromium binary)
  dist/update.xml          -> update manifest for self-hosting (only with --crx --base-url URL)

The CRX signing key (keys/tabtint.pem) defines the extension ID. Generate it once,
keep it out of git, and store it like any other signing secret: lose it and you
can no longer ship updates under the same ID.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
DIST = ROOT / "dist"
KEY = ROOT / "keys" / "tabtint.pem"

# Stores reject or ignore these in an uploaded manifest; they belong to other install paths.
STORE_FORBIDDEN_KEYS = ("update_url", "key")


def ext_id_from_pem(pem: Path) -> str:
    """Chromium extension ID = first 16 bytes of SHA-256(SubjectPublicKeyInfo DER), hex mapped a-p."""
    der = subprocess.run(
        ["openssl", "pkey", "-in", str(pem), "-pubout", "-outform", "DER"],
        check=True, capture_output=True,
    ).stdout
    h = hashlib.sha256(der).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in h)


def check_source(manifest: dict) -> None:
    """Fail the build on anything that must not ship."""
    problems = []
    for key in STORE_FORBIDDEN_KEYS:
        if key in manifest:
            problems.append(f'manifest.json contains "{key}"')
    referenced = [manifest["background"]["service_worker"], manifest["action"]["default_popup"],
                  manifest["side_panel"]["default_path"], *manifest["icons"].values()]
    for rel in referenced:
        if not (SRC / rel).is_file():
            problems.append(f"manifest.json points at a missing file: {rel}")
    for f in SRC.rglob("*.js"):
        if "__tabtintTest" in f.read_text(encoding="utf-8"):
            problems.append(f"{f.relative_to(SRC)} contains the test hook")
    if problems:
        sys.exit("package.py: " + "; ".join(problems))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--crx", action="store_true", help="also build a signed CRX for self-hosting")
    ap.add_argument("--chrome", default=os.environ.get("CHROME", "google-chrome"),
                    help="Chrome, Chromium or Edge binary used to pack the CRX (default: $CHROME or google-chrome)")
    ap.add_argument("--base-url", help="https URL where the .crx and update.xml will be hosted")
    a = ap.parse_args()

    manifest = json.loads((SRC / "manifest.json").read_text(encoding="utf-8"))
    check_source(manifest)
    ver = manifest["version"]
    DIST.mkdir(exist_ok=True)

    zpath = DIST / f"tabtint-{ver}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(SRC.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(SRC).as_posix())  # manifest.json at zip root
    print(f"zip  {zpath}")

    if not a.crx:
        return
    if not KEY.exists():
        KEY.parent.mkdir(exist_ok=True)
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                        "rsa_keygen_bits:2048", "-out", str(KEY)], check=True)
        print(f"key  generated {KEY}  (back it up; it defines the extension ID)")
    stage = DIST / "tabtint"
    if stage.exists():
        shutil.rmtree(stage)
    shutil.copytree(SRC, stage)
    m = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
    if a.base_url:
        m["update_url"] = a.base_url.rstrip("/") + "/update.xml"
    (stage / "manifest.json").write_text(json.dumps(m, indent=2), encoding="utf-8")
    subprocess.run([a.chrome, "--headless=new", "--no-sandbox",
                    f"--pack-extension={stage}", f"--pack-extension-key={KEY}"],
                   check=True, capture_output=True)
    crx = DIST / f"tabtint-{ver}.crx"
    (DIST / "tabtint.crx").replace(crx)
    shutil.rmtree(stage)
    eid = ext_id_from_pem(KEY)
    print(f"crx  {crx}\nid   {eid}")
    if a.base_url:
        base = a.base_url.rstrip("/")
        (DIST / "update.xml").write_text(
            "<?xml version='1.0' encoding='UTF-8'?>\n"
            "<gupdate xmlns='http://www.google.com/update2/response' protocol='2.0'>\n"
            f"  <app appid='{eid}'>\n"
            f"    <updatecheck codebase='{base}/{crx.name}' version='{ver}' />\n"
            "  </app>\n</gupdate>\n", encoding="utf-8")
        print(f"xml  {DIST / 'update.xml'}")


if __name__ == "__main__":
    sys.exit(main())
