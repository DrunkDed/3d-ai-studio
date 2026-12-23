#!/usr/bin/env python3
"""Папка изделия <-> папка project/notes/ артефакта 3D Builds.

  store.py pack <изделие> [--view <копия артефакта>/project]   что отправить и что удалить
  store.py saved <изделие>                                     вызвать после успешного сохранения
  store.py fetch <files.json>                                  какие пути читать, по группам
  store.py unpack <files.json> <папка со скачанным> <изделие>  собрать папку и проверить суммы
  store.py hand-edits <files.json> <копия артефакта>/project   что пользователь изменил на странице

Двоичный файл больше 4 МБ из артефакта целиком не читается, поэтому крупные файлы
хранятся сжатыми частями. Скрипт сам в сеть не ходит: файлы передаёт Claude.
"""
import argparse, gzip, hashlib, json, re, sys
from pathlib import Path, PurePosixPath

PREFIX = "project/notes/"
MANIFEST = "files.json"
STATE = ".saved.json"          # что уже лежит в артефакте, только в этой машине
OUTBOX = "_store"
LIMIT = 3_900_000              # предел чтения 4 194 304 байта на файл и на один запрос
BATCH_BYTES, BATCH_FILES = 4_000_000, 32
SEND_BYTES, SEND_FILES = 60_000_000, 250
SKIP_DIRS = {"__pycache__", OUTBOX, "view", "node_modules"}
VIEW_SOURCES = (".part.txt", ".asm.txt", ".step.txt", ".stl.txt")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fail(text):
    sys.exit(f"ОТКАЗ: {text}")


def local_files(root):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_symlink() or not p.is_file() or rel.as_posix() == MANIFEST:
            continue
        if any(x in SKIP_DIRS or x.startswith(".") for x in rel.parts) or p.suffix == ".tmp":
            continue
        yield rel.as_posix(), p


def split(data):
    """Сжатые части, каждая не больше предела и распаковывается отдельно."""
    size = 4 * LIMIT
    while True:
        parts = [gzip.compress(data[i:i + size], 6, mtime=0) for i in range(0, len(data), size)]
        if max(map(len, parts)) <= LIMIT:
            return parts
        size //= 2


def view_hashes(view):
    return {p.name: sha(p.read_bytes()) for p in sorted(Path(view).iterdir())
            if p.is_file() and p.name.endswith(VIEW_SOURCES)}


def batches(files, max_bytes, max_files):
    groups, size = [[]], 0
    for path, n in files:
        if groups[-1] and (size + n > max_bytes or len(groups[-1]) >= max_files):
            groups.append([])
            size = 0
        groups[-1].append(path)
        size += n
    return [g for g in groups if g]


def safe(rel):
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or "\\" in rel or not p.parts:
        fail(f"недопустимый путь в files.json: {rel}")
    return rel


def pack(root, view):
    root = Path(root).resolve()
    odd = [rel for rel, _ in local_files(root) if not re.fullmatch(r"[A-Za-z0-9._/-]+", rel)]
    if odd:
        fail("переименуй латиницей без пробелов: " + ", ".join(odd))
    if not (root / "project.json").is_file():
        fail(f"в {root} нет project.json")
    state = json.loads((root / STATE).read_text()) if (root / STATE).is_file() else {"stored": {}, "manifest": {}}
    known, out = {f["path"]: f for f in state["manifest"].get("files", [])}, root / OUTBOX
    entries, stored, sources = [], {}, {}
    for rel, path in local_files(root):
        data = path.read_bytes()
        digest = sha(data)
        entry = known.get(rel)
        if entry and entry["sha256"] == digest:
            pass
        elif len(data) <= LIMIT:
            entry = {"path": rel, "sha256": digest, "size": len(data)}
        else:
            entry = {"path": rel, "sha256": digest, "size": len(data), "parts": []}
            for n, part in enumerate(split(data), 1):
                name = f"{rel}.p{n:03}.gz"
                (out / name).parent.mkdir(parents=True, exist_ok=True)
                (out / name).write_bytes(part)
                entry["parts"].append({"path": name, "sha256": sha(part), "size": len(part)})
                sources[name] = out / name
        entries.append(entry)
        for piece in entry.get("parts", [entry]):
            if piece["path"] in stored:
                fail(f"два файла претендуют на имя {piece['path']}")
            stored[piece["path"]] = piece["sha256"]
            sources.setdefault(piece["path"], path if "parts" not in entry else out / piece["path"])
    manifest = {"store": 1, "files": entries, "view": view_hashes(view) if view else state["manifest"].get("view", {})}
    out.mkdir(exist_ok=True)
    text = json.dumps(manifest, ensure_ascii=False, indent=1).encode()
    (out / MANIFEST).write_bytes(text)
    changed = [p for p, h in stored.items() if state["stored"].get(p) != h]
    missing = [p for p in changed if not sources[p].is_file()]
    if missing:
        fail(f"нет подготовленных частей: {missing}. Удали {STATE} и повтори")
    removed = [PREFIX + p for p in state["stored"] if p not in stored]
    (out / "pending.json").write_text(json.dumps({"stored": stored, "manifest": manifest}, ensure_ascii=False))
    groups = batches([(p, sources[p].stat().st_size) for p in changed], SEND_BYTES, SEND_FILES) or [[]]
    calls = [[{"as": PREFIX + p, "path": str(sources[p])} for p in g] for g in groups]
    # Список файлов уходит последним: если отправка прервётся, старый список останется верным для старых файлов.
    calls[-1].append({"as": PREFIX + MANIFEST, "path": str(out / MANIFEST)})
    print(json.dumps({"publish": calls, "remove_after": removed}, ensure_ascii=False, indent=1))


def saved(root):
    root = Path(root)
    pending = root / OUTBOX / "pending.json"
    if not pending.is_file():
        fail("сначала pack")
    pending.replace(root / STATE)
    print("Отмечено: проект сохранён")


def read_manifest(path):
    m = json.loads(Path(path).read_text(encoding="utf-8"))
    if m.get("store") != 1:
        fail("это не files.json плагина или он от более новой версии")
    for f in m["files"]:
        safe(f["path"])
        for part in f.get("parts", []):
            safe(part["path"])
    return m


def fetch(manifest):
    pieces = [(PREFIX + p["path"], p["size"]) for f in read_manifest(manifest)["files"] for p in f.get("parts", [f])]
    print(json.dumps(batches(pieces, BATCH_BYTES, BATCH_FILES), ensure_ascii=False, indent=1))


def unpack(manifest, downloads, root):
    m, root = read_manifest(manifest), Path(root)
    if (root / "project.json").exists():
        fail(f"в {root} уже есть проект: восстанавливай в новую папку")
    # Имена скачанных файлов выбирает клиент, поэтому файлы находятся по контрольной сумме.
    wanted = {p["size"] for f in m["files"] for p in f.get("parts", [f])}
    found = {}
    for p in Path(downloads).rglob("*"):
        if p.is_file() and p.stat().st_size in wanted:
            found[sha(p.read_bytes())] = p
    missing = [PREFIX + p["path"] for f in m["files"] for p in f.get("parts", [f]) if p["sha256"] not in found]
    if missing:
        fail("не скачаны или повреждены: " + ", ".join(missing))
    ready = {}
    for f in m["files"]:
        if "parts" in f:
            data = b"".join(gzip.decompress(found[p["sha256"]].read_bytes()) for p in f["parts"])
        else:
            data = found[f["sha256"]].read_bytes()
        if sha(data) != f["sha256"]:
            fail(f"не сошлась контрольная сумма {f['path']}")
        ready[f["path"]] = data
    for rel, data in ready.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    for f in m["files"]:
        for p in f.get("parts", []):       # чтобы не сжимать заново при следующем сохранении
            (root / OUTBOX / p["path"]).parent.mkdir(parents=True, exist_ok=True)
            (root / OUTBOX / p["path"]).write_bytes(found[p["sha256"]].read_bytes())
    stored = {p["path"]: p["sha256"] for f in m["files"] for p in f.get("parts", [f])}
    (root / STATE).write_text(json.dumps({"stored": stored, "manifest": m}, ensure_ascii=False))
    print(f"Восстановлено файлов: {len(ready)}. Дальше: project.py -C {root} status")


def hand_edits(manifest, view):
    old, new = read_manifest(manifest)["view"], view_hashes(view)
    rows = [f"изменён {n}" for n in new if n in old and old[n] != new[n]]
    rows += [f"добавлен {n}" for n in new if n not in old] + [f"удалён {n}" for n in old if n not in new]
    print("\n".join(rows) if rows else "Ручных правок на странице нет")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("pack"); s.add_argument("root"); s.add_argument("--view")
    s = sub.add_parser("saved"); s.add_argument("root")
    s = sub.add_parser("fetch"); s.add_argument("manifest")
    s = sub.add_parser("unpack"); s.add_argument("manifest"); s.add_argument("downloads"); s.add_argument("root")
    s = sub.add_parser("hand-edits"); s.add_argument("manifest"); s.add_argument("view")
    a = ap.parse_args()
    if a.cmd == "pack":
        pack(a.root, a.view)
    elif a.cmd == "saved":
        saved(a.root)
    elif a.cmd == "fetch":
        fetch(a.manifest)
    elif a.cmd == "unpack":
        unpack(a.manifest, a.downloads, a.root)
    else:
        hand_edits(a.manifest, a.view)


if __name__ == "__main__":
    main()
