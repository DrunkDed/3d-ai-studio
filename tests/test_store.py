"""Сохранение папки изделия в артефакт и восстановление. Артефакт заменяет обычная папка."""
import json
import random
import shutil
from pathlib import Path

import pytest

from conftest import run

S, P = "start/scripts/store.py", "start/scripts/project.py"
READ_LIMIT = 4_194_304


@pytest.fixture
def item(tmp_path):
    root = tmp_path / "item"
    run(P, "-C", root, "init", "Кот", "--mode", "art")
    (root / "inputs").mkdir()
    (root / "inputs/cat.stl").write_bytes(random.Random(1).randbytes(9_000_000))   # не сжимается
    (root / "inputs/ref.jpg").write_bytes(b"jpg")
    run(P, "-C", root, "set", "goal", "фигурка", "--files", "inputs/ref.jpg")
    return root


def publish(item, remote, *args):
    """Отправить то, что просит pack, как это сделал бы инструмент артефактов."""
    plan = json.loads(run(S, "pack", item, *args))
    sent = [f for call in plan["publish"] for f in call]
    for f in sent:
        (remote / f["as"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(f["path"], remote / f["as"])
    for path in plan["remove_after"]:
        (remote / path).unlink()
    run(S, "saved", item)
    return [f["as"] for f in sent], plan["remove_after"]


def restore(remote, tmp_path, name):
    """Скачать группами из fetch под чужими именами и собрать заново."""
    downloads = tmp_path / f"{name}-downloads"
    downloads.mkdir()
    manifest = remote / "project/notes/files.json"
    n = 0
    for group in json.loads(run(S, "fetch", manifest)):
        sizes = [(remote / p).stat().st_size for p in group]
        assert len(group) <= 32 and sum(sizes) <= READ_LIMIT
        for p in group:
            n += 1
            shutil.copy(remote / p, downloads / f"blob-{n}.bin")
    out = run(S, "unpack", manifest, downloads, tmp_path / name)
    assert "Восстановлено" in out
    return tmp_path / name


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in Path(root).rglob("*")
            if p.is_file() and "_store" not in p.parts and p.name != ".saved.json"}


def test_round_trip_and_continue(item, tmp_path):
    remote = tmp_path / "remote"
    publish(item, remote)
    again = restore(remote, tmp_path, "again")
    assert files(again) == files(item)
    status = json.loads(run(P, "-C", again, "status", "--json"))
    assert status["items"]["goal"]["state"] == "done"
    # Новая сессия продолжает работу и отправляет только изменённое, большой STL не повторяется.
    run(P, "-C", again, "set", "size", "34 мм")
    sent, removed = publish(again, remote)
    assert sorted(sent) == ["project/notes/design.md", "project/notes/files.json", "project/notes/project.json"]
    assert not removed
    assert files(restore(remote, tmp_path, "third")) == files(again)


def test_removed_file_leaves_artifact(item, tmp_path):
    remote = tmp_path / "remote"
    publish(item, remote)
    (item / "inputs/cat.stl").unlink()
    _, removed = publish(item, remote)
    assert removed and all(p.startswith("project/notes/inputs/cat.stl.p") for p in removed)
    assert "inputs/cat.stl" not in files(restore(remote, tmp_path, "again"))


def test_damaged_download_is_refused(item, tmp_path):
    remote = tmp_path / "remote"
    publish(item, remote)
    out = run(S, "unpack", remote / "project/notes/files.json", tmp_path / "item/inputs", tmp_path / "x", ok=False)
    assert "не скачаны или повреждены" in out and not (tmp_path / "x").exists()


def test_does_not_overwrite_existing_project(item, tmp_path):
    remote = tmp_path / "remote"
    publish(item, remote)
    assert "уже есть проект" in run(S, "unpack", remote / "project/notes/files.json", remote, item, ok=False)


def test_path_outside_folder_is_refused(tmp_path):
    bad = tmp_path / "files.json"
    bad.write_text(json.dumps({"store": 1, "files": [{"path": "../x", "sha256": "0", "size": 1}], "view": {}}))
    assert "недопустимый путь" in run(S, "fetch", bad, ok=False)


def test_non_latin_name_is_refused(item):
    (item / "inputs/фото 1.jpg").write_bytes(b"1")
    assert "переименуй" in run(S, "pack", item, ok=False)


def test_hand_edits_on_page(item, tmp_path):
    remote, view = tmp_path / "remote", tmp_path / "view"
    view.mkdir()
    (view / "main.asm.txt").write_text("a")
    (view / "old.stl.txt").write_text("b")
    (view / "design.mesh.txt").write_text("картинку страница пересобирает сама")
    publish(item, remote, "--view", view)
    manifest = remote / "project/notes/files.json"
    assert "правок на странице нет" in run(S, "hand-edits", manifest, view)
    (view / "design.mesh.txt").write_text("2")
    (view / "main.asm.txt").write_text("a2")
    (view / "old.stl.txt").unlink()
    (view / "part_1.part.txt").write_text("c")
    out = run(S, "hand-edits", manifest, view).splitlines()
    assert out == ["изменён main.asm.txt", "добавлен part_1.part.txt", "удалён old.stl.txt"]
