# Unpacks the .zip on stdin into the empty chamber directory argv[1].
# Runs inside the retinue container (python3 -I), so nothing on the host
# parses the archive. Refuses what could land outside the chamber: absolute
# paths, "..", symbolic links; caps the unpacked size against zip bombs.
import os
import shutil
import stat
import sys
import tempfile
import zipfile

MAX_FILES = 50_000
MAX_BYTES = 2 * 1024**3
JUNK = {".DS_Store", "Thumbs.db", "desktop.ini"}

dest = sys.argv[1]
with tempfile.TemporaryFile() as tmp:
    shutil.copyfileobj(sys.stdin.buffer, tmp)
    tmp.seek(0)
    try:
        z = zipfile.ZipFile(tmp)
    except zipfile.BadZipFile:
        sys.exit("This is not a .zip file.")
    entries = []
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if not parts or parts[0] == "__MACOSX" or parts[-1] in JUNK:
            continue
        if name.startswith("/") or ".." in parts or ":" in parts[0]:
            sys.exit(f"Refused: {info.filename} points outside the chamber.")
        if stat.S_ISLNK(info.external_attr >> 16):
            sys.exit(f"Refused: {info.filename} is a symbolic link.")
        entries.append((parts, info))
    files = [(p, i) for p, i in entries if not i.is_dir()]
    if not files:
        sys.exit("The .zip holds no files.")
    if len(files) > MAX_FILES:
        sys.exit(f"The .zip holds {len(files)} files; at most {MAX_FILES} are taken.")
    total = sum(i.file_size for _, i in files)
    if total > MAX_BYTES:
        sys.exit(f"The .zip unpacks to {total // 1024**2} MiB; at most {MAX_BYTES // 1024**2} MiB are taken.")
    # Zipping a folder wraps everything in it: unwrap that one folder.
    tops = {p[0] for p, _ in entries}
    strip = 1 if len(tops) == 1 and all(len(p) > 1 for p, _ in files) else 0
    for parts, info in entries:
        rel = parts[strip:]
        if not rel:
            continue
        target = os.path.join(dest, *rel)
        if info.is_dir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with z.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        os.chmod(target, 0o755 if (info.external_attr >> 16) & 0o100 else 0o644)
    where = f" from its folder {tops.pop()}/" if strip else ""
    print(f"Unpacked {len(files)} files ({max(1, total // 1024)} KiB){where}.")
