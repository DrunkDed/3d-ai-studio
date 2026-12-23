#!/usr/bin/env python3
"""Состояние изделия: карта визарда, блокировки, устаревание, согласования, журнал решений.

  project.py init "Кронштейн" [--mode engineering]
  project.py status [--json]
  project.py mode mixed
  project.py set size "90 × 60 × 30 мм" --source "от пользователя"
  project.py set model "Корпус и крышка" --files models/model.py models/body.step
  project.py skip loads --reason "декоративная деталь"
  project.py approve drawing --quote "да, всё верно" --files drawings/body.pdf
  project.py reopen drawing --note "сдвинуть вырез на 5 мм"
  project.py mesh body --file inputs/cat.stl --role "фигура" --size z=34 --source "скачан пользователем"
  project.py mesh hat --remove
  project.py join body hat --how pin --note "штифт 3 мм"
  project.py decide "Крышка на винтах" --why "нужно открывать"
  project.py ask "Какой кабель?"          |  project.py answer 1 "USB-C"
  project.py next "Показать чертёж крышки"
  project.py artifact https://claude.ai/artifact/...

Папка изделия берётся из -C, по умолчанию текущая. Данные лежат в project.json,
сводка для людей и новой сессии пишется в design.md между метками.
"""
import argparse, datetime, hashlib, json, os, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wizard_map import ITEMS, MODES, SECTIONS

SCHEMA = 1
BY_ID = {i["id"]: i for i in ITEMS}
JOINS = {"merge": "слить в одно тело", "pin": "отдельные детали со штифтом или гнездом", "separate": "стоят рядом"}
BEGIN, END = "<!-- wizard:begin, пишет project.py -->", "<!-- wizard:end -->"
TEMPLATE = Path(__file__).resolve().parents[2] / "brief/references/design-template.md"
STATE_NAMES = {"done": "готово", "skipped": "не нужен", "open": "можно делать", "blocked": "закрыт", "stale": "устарело"}


class Refused(Exception):
    pass


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


class Project:
    def __init__(self, root, data):
        self.root, self.data = Path(root), data

    @classmethod
    def load(cls, root):
        path = Path(root) / "project.json"
        if not path.is_file():
            raise Refused(f"Нет {path}. Начни проект командой init или восстанови его из артефакта")
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") != SCHEMA:
            raise Refused(f"project.json версии {data.get('schema')}, этот плагин понимает версию {SCHEMA}. Обнови плагин")
        cls.upgrade(data["items"])
        return cls(root, data)

    @staticmethod
    def upgrade(items):
        """До 0.4.0 пункта hardware не было. Чертёж, согласованный тогда, не должен устареть из-за обновления плагина."""
        drawing = items.get("drawing", {})
        if "hardware" in items or drawing.get("status") != "done" or "model" not in items:
            return
        why = "проект начат до версии 0.4.0; если такие детали есть, открой пункт через reopen"
        items["hardware"] = {"status": "skipped", "value": why, "files": {}, "content": digest(["skipped", why, {}]), "date": today(),
                             "rev": 1, "basis": {"model": drawing["basis"].get("model", items["model"]["rev"])}}
        drawing["basis"]["hardware"] = 1

    # --- карта ---
    def items(self):
        """Пункты выбранного режима. Пока режима нет, видны только общие."""
        mode = self.data["mode"]
        return [i for i in ITEMS if (mode in i["modes"] if mode else len(i["modes"]) == len(MODES) and i["section"] == "base")]

    def needs(self, item):
        shown = {i["id"] for i in self.items()}
        return [n for n in item["needs"] if n in shown]

    def item(self, id_):
        if id_ not in BY_ID:
            raise Refused(f"Нет пункта «{id_}». Есть: {', '.join(BY_ID)}")
        if id_ not in {i["id"] for i in self.items()}:
            mode = self.data["mode"]
            raise Refused(f"Пункта «{BY_ID[id_]['title']}» нет в режиме «{MODES[mode]}»" if mode
                          else "Сначала выбери режим командой mode")
        return BY_ID[id_]

    # --- состояние ---
    def states(self):
        out = {}

        def visit(item):
            id_ = item["id"]
            if id_ in out:
                return out[id_]
            saved, why, needs = self.data["items"].get(id_, {}), [], self.needs(item)
            closed = saved.get("status") in ("done", "skipped")
            for n in needs:
                dep = visit(BY_ID[n])
                title = BY_ID[n]["title"]
                if not closed:
                    if dep["state"] not in ("done", "skipped"):
                        why.append(title + (" (устарело)" if dep["state"] == "stale" else ""))
                elif dep["state"] == "stale":
                    why.append(f"устарело: {title}")
                elif dep["state"] not in ("done", "skipped"):
                    why.append(f"снова открыт: {title}")
                elif saved["basis"].get(n) != self.data["items"][n]["rev"]:
                    why.append(f"изменилось: {title}")
            if closed:
                why += self.file_changes(saved.get("files", {}))
                if id_ == "meshes" and saved["status"] == "done" and saved["content"] != self.meshes_content():
                    why.append("изменился набор STL или их стыки")
                state = "stale" if why else saved["status"]
            else:
                state = "blocked" if why else "open"
            out[id_] = {"state": state, "why": why}
            return out[id_]

        for i in self.items():
            visit(i)
        return out

    def file_changes(self, files):
        out = []
        for rel, known in files.items():
            path = self.root / rel
            if not path.is_file():
                out.append(f"нет файла {rel}")
            elif sha(path) != known:
                out.append(f"изменён файл {rel}")
        return out

    def hashes(self, files):
        out = {}
        for f in files:
            path = Path(f) if os.path.isabs(f) else self.root / f
            try:
                rel = path.resolve().relative_to(self.root.resolve()).as_posix()
            except ValueError:
                raise Refused(f"{f} лежит вне папки изделия: скопируй его внутрь, иначе он не сохранится")
            if not path.is_file():
                raise Refused(f"Нет файла {f}")
            out[rel] = sha(path)
        return out

    # --- изменения ---
    def close(self, id_, status, value, files=(), **extra):
        item, states = self.item(id_), self.states()
        missing = [BY_ID[n]["title"] + (" (устарело)" if states[n]["state"] == "stale" else "")
                   for n in self.needs(item) if states[n]["state"] not in ("done", "skipped")]
        if missing:
            raise Refused(f"«{item['title']}» закрыт. Сначала: {', '.join(missing)}")
        old = self.data["items"].get(id_, {})
        files = self.hashes(files)
        content = self.meshes_content() if id_ == "meshes" and status == "done" else digest([status, value, files])
        self.data["items"][id_] = {
            "status": status, "value": value, "files": files, "content": content, "date": today(),
            # Та же версия при том же содержании: зависимые пункты не устаревают зря.
            "rev": old.get("rev", 0) + (content != old.get("content")),
            "basis": {n: self.data["items"][n]["rev"] for n in self.needs(item)},
            **{k: v for k, v in extra.items() if v},
        }

    def set(self, id_, value, files=(), source=None):
        item = self.item(id_)
        if item["kind"] == "gate":
            raise Refused(f"«{item['title']}» закрывает только пользователь: команда approve с его словами")
        if id_ == "goal" and not self.data["mode"]:
            raise Refused("Сначала выбери режим командой mode")
        if id_ == "meshes":
            self.check_meshes()
            files = [*files, *(m["file"] for m in self.data["meshes"].values())]
        self.close(id_, "done", value, files, source=source)

    def skip(self, id_, reason):
        item = self.item(id_)
        if not item.get("skip"):
            raise Refused(f"«{item['title']}» пропустить нельзя")
        self.close(id_, "skipped", reason)

    def approve(self, id_, quote, files):
        item = self.item(id_)
        if item["kind"] != "gate":
            raise Refused(f"«{item['title']}» не согласование, используй set")
        if not quote.strip():
            raise Refused("Нужны слова пользователя. Молчание не согласие")
        if not files:
            raise Refused("Укажи файлы, которые видел пользователь")
        self.close(id_, "done", "согласовано", files, quote=quote.strip())

    def reopen(self, id_, note):
        self.item(id_)
        saved = self.data["items"].setdefault(id_, {"rev": 0})
        saved.pop("quote", None)
        # content сбрасывается: после замечания пункт считается новым даже с тем же текстом.
        saved.update(status="open", note=note, content=None, date=today())

    # --- несколько STL ---
    def meshes_content(self):
        return digest([self.data["meshes"], self.data["joins"]])

    def mesh(self, name, file=None, role=None, size=None, source=None):
        if not re.fullmatch(r"[a-z0-9_-]+", name):
            raise Refused("Имя STL: латинские строчные буквы, цифры, _ и -")
        old = self.data["meshes"].get(name)
        if not old and not (file and role):
            raise Refused("Для нового STL нужны --file и --role")
        if size and not re.fullmatch(r"[xyz]=\d+([.,]\d+)?", size):
            raise Refused("Размер пиши как z=34: ось и миллиметры. В STL единиц нет, спроси пользователя")
        new = dict(old or {"rev": 0, "size": None, "source": None})
        if file:
            (rel, value), = self.hashes([file]).items()
            new.update(file=rel, sha256=value)
        for key, value in (("role", role), ("size", size and size.replace(",", ".")), ("source", source)):
            if value:
                new[key] = value
        shape = ("sha256", "size")
        if not old or any(old.get(k) != new.get(k) for k in shape):
            new["rev"] += 1
        self.data["meshes"][name] = new

    def remove_mesh(self, name):
        if name not in self.data["meshes"]:
            raise Refused(f"Нет STL «{name}»")
        del self.data["meshes"][name]
        self.data["joins"] = [j for j in self.data["joins"] if name not in (j["a"], j["b"])]

    def join(self, a, b, how, note=""):
        for name in (a, b):
            if name not in self.data["meshes"]:
                raise Refused(f"Нет STL «{name}»")
        if a == b:
            raise Refused("Нужны два разных STL")
        a, b = sorted((a, b))
        self.data["joins"] = [j for j in self.data["joins"] if (j["a"], j["b"]) != (a, b)]
        self.data["joins"].append({"a": a, "b": b, "how": how, "note": note,
                                   "basis": {n: self.data["meshes"][n]["rev"] for n in (a, b)}})

    def stale_joins(self):
        return [j for j in self.data["joins"]
                if any(self.data["meshes"][n]["rev"] != r for n, r in j["basis"].items())]

    def check_meshes(self):
        meshes, problems = self.data["meshes"], []
        if not meshes:
            raise Refused("Нет ни одного STL: добавь командой mesh")
        problems += [f"не указан размер «{n}»" for n, m in meshes.items() if not m["size"]]
        problems += [f"после замены STL пересмотри стык {j['a']} + {j['b']}" for j in self.stale_joins()]
        seen, queue = set(), [next(iter(meshes))]
        while queue:
            n = queue.pop()
            if n not in seen:
                seen.add(n)
                queue += [j["b"] if j["a"] == n else j["a"] for j in self.data["joins"] if n in (j["a"], j["b"])]
        problems += [f"не решено, как «{n}» соединяется с остальными" for n in meshes if n not in seen]
        if problems:
            raise Refused("Исходные STL не готовы: " + "; ".join(problems))

    # --- вывод ---
    def save(self):
        self.data["updated"] = today()
        text = json.dumps(self.data, ensure_ascii=False, indent=1) + "\n"
        tmp = self.root / "project.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.root / "project.json")
        self.render()

    def summary(self):
        d, states, cell = self.data, self.states(), lambda s: str(s).replace("|", "\\|").replace("\n", " ")
        out = ["## Состояние", "", f"- Режим: {MODES.get(d['mode'], 'не выбран')}"]
        out += [f"- Артефакт: {d['artifact']}"] if d["artifact"] else []
        out += [f"- Следующий шаг: {d['next']}"] if d["next"] else []
        out += ["", "| Пункт | Состояние | Данные | Источник или причина |", "|---|---|---|---|"]
        for i in self.items():
            s, saved = states[i["id"]], d["items"].get(i["id"], {})
            if s["state"] == "blocked":
                note = "сначала: " + ", ".join(s["why"])
            else:
                note = "; ".join([*s["why"], *filter(None, [saved.get("quote") and f"«{saved['quote']}», {saved['date']}",
                                                             saved.get("source"), saved.get("note")])])
            value = saved.get("value", "") if s["state"] in ("done", "skipped", "stale") else ""
            out.append(f"| {i['title']} | {STATE_NAMES[s['state']]} | {cell(value)} | {cell(note)} |")
        if d["meshes"]:
            out += ["", "### Исходные STL", "", "| Имя | Файл | Роль | Размер, мм | Источник |", "|---|---|---|---|---|"]
            out += [f"| {n} | `{m['file']}` | {cell(m['role'])} | {m['size'] or 'спросить'} | {cell(m['source'] or '')} |"
                    for n, m in d["meshes"].items()]
            stale = self.stale_joins()
            out += [""] * bool(d["joins"])
            out += [f"- {j['a']} + {j['b']}: {JOINS[j['how']]}" + (f", {j['note']}" if j["note"] else "") +
                    (" (пересмотреть после замены STL)" if j in stale else "") for j in d["joins"]]
        if d["decisions"]:
            out += ["", "### Решения", ""] + [f"- {x['date']}: {x['text']}. Почему: {x['why']}" for x in d["decisions"]]
        opened = [(n, q) for n, q in enumerate(d["questions"], 1) if not q["answer"]]
        if opened:
            out += ["", "### Открытые вопросы", ""] + [f"- {n}. {q['text']}" for n, q in opened]
        answered = [q for q in d["questions"] if q["answer"]]
        if answered:
            out += ["", "### Ответы", ""] + [f"- {q['text']} {q['answer']}" for q in answered]
        return "\n".join(out)

    def render(self):
        path = self.root / "design.md"
        text = path.read_text(encoding="utf-8") if path.is_file() else \
            TEMPLATE.read_text(encoding="utf-8").replace("<изделие>", self.data["title"]).replace("<дата>", today())
        block = f"{BEGIN}\n{self.summary()}\n{END}"
        if text.count(BEGIN) == 1 and text.count(END) == 1 and text.index(BEGIN) < text.index(END):
            text = text[:text.index(BEGIN)] + block + text[text.index(END) + len(END):]
        elif BEGIN in text or END in text:
            raise Refused("В design.md повреждены метки wizard:begin и wizard:end. Оставь по одной каждой")
        else:
            head, _, rest = text.partition("\n")
            text = f"{head}\n\n{block}\n{rest}"
        path.write_text(text, encoding="utf-8")

    def status(self):
        states, lines = self.states(), [f"{self.data['title']}: режим {MODES.get(self.data['mode'], 'не выбран')}"]
        for state, title in (("stale", "Устарело, пересмотреть"), ("open", "Можно делать сейчас"),
                             ("blocked", "Закрыто"), ("done", "Готово"), ("skipped", "Не нужно")):
            rows = []
            for i in self.items():
                s, saved = states[i["id"]], self.data["items"].get(i["id"], {})
                if s["state"] != state:
                    continue
                text = {"stale": "; ".join(s["why"]), "blocked": "сначала: " + ", ".join(s["why"]),
                        "open": i["how"] + (f". Замечание: {saved['note']}" if saved.get("note") else "")}.get(state, saved.get("value", ""))
                rows.append(f"  {i['id']:<9} {i['title']}: {text}")
            lines += ["", title, *rows] if rows else []
        opened = [f"  {n}. {q['text']}" for n, q in enumerate(self.data["questions"], 1) if not q["answer"]]
        lines += ["", "Вопросы без ответа", *opened] if opened else []
        lines += ["", f"Следующий шаг: {self.data['next']}"] if self.data["next"] else []
        lines += ["", f"Артефакт: {self.data['artifact'] or 'ещё не создан, прогресс не сохранён'}"]
        return "\n".join(lines)


def init(root, title, mode):
    root = Path(root)
    if (root / "project.json").exists():
        raise Refused("Здесь уже есть проект: смотри status")
    root.mkdir(parents=True, exist_ok=True)
    p = Project(root, {"schema": SCHEMA, "title": title, "mode": mode, "created": today(), "updated": today(),
                       "artifact": None, "next": "", "items": {}, "meshes": {}, "joins": [], "decisions": [], "questions": []})
    p.save()
    return p


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-C", dest="root", default=".", help="папка изделия")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name, *args):
        s = sub.add_parser(name)
        for a in args:
            flags, kw = (a, {}) if isinstance(a, str) else a
            s.add_argument(flags, **kw)
    need = {"required": True}
    many = {"nargs": "+", "default": []}
    cmd("init", "title", ("--mode", {"choices": MODES}))
    cmd("status", ("--json", {"action": "store_true"}))
    cmd("mode", ("mode", {"choices": MODES}))
    cmd("set", "id", "value", ("--files", many), "--source")
    cmd("skip", "id", ("--reason", need))
    cmd("approve", "id", ("--quote", need), ("--files", {**many, **need}))
    cmd("reopen", "id", ("--note", need))
    cmd("mesh", "name", "--file", "--role", "--size", "--source", ("--remove", {"action": "store_true"}))
    cmd("join", "a", "b", ("--how", {"choices": JOINS, **need}), ("--note", {"default": ""}))
    cmd("decide", "text", ("--why", need))
    cmd("ask", "text")
    cmd("answer", ("number", {"type": int}), "text")
    cmd("next", "text")
    cmd("artifact", "url")
    a = ap.parse_args(argv)

    if a.cmd == "init":
        print(init(a.root, a.title, a.mode).status())
        return
    p = Project.load(a.root)
    before = {k: v["state"] for k, v in p.states().items()}
    if a.cmd == "status":
        if a.json:
            print(json.dumps({"title": p.data["title"], "mode": p.data["mode"], "items": p.states()}, ensure_ascii=False, indent=1))
        else:
            print(p.status())
        return
    if a.cmd == "mode":
        p.data["mode"] = a.mode
    elif a.cmd == "set":
        p.set(a.id, a.value, a.files, a.source)
    elif a.cmd == "skip":
        p.skip(a.id, a.reason)
    elif a.cmd == "approve":
        p.approve(a.id, a.quote, a.files)
    elif a.cmd == "reopen":
        p.reopen(a.id, a.note)
    elif a.cmd == "mesh":
        p.remove_mesh(a.name) if a.remove else p.mesh(a.name, a.file, a.role, a.size, a.source)
    elif a.cmd == "join":
        p.join(a.a, a.b, a.how, a.note)
    elif a.cmd == "decide":
        p.data["decisions"].append({"date": today(), "text": a.text.rstrip("."), "why": a.why.rstrip(".")})
    elif a.cmd == "ask":
        p.data["questions"].append({"text": a.text, "answer": ""})
        print(f"Вопрос {len(p.data['questions'])}")
    elif a.cmd == "answer":
        if not 1 <= a.number <= len(p.data["questions"]):
            raise Refused(f"Нет вопроса {a.number}")
        p.data["questions"][a.number - 1]["answer"] = a.text
    elif a.cmd == "next":
        p.data["next"] = a.text
    elif a.cmd == "artifact":
        p.data["artifact"] = a.url
    p.save()
    after = p.states()
    for state, title in (("stale", "Устарело"), ("open", "Открылось")):
        rows = [f"{BY_ID[k]['title']} ({'; '.join(v['why'])})" if v["why"] else BY_ID[k]["title"]
                for k, v in after.items() if v["state"] == state and before.get(k) != state]
        if rows:
            print(f"{title}: {', '.join(rows)}")
    print("Записано. Не забудь сохранить проект в артефакт")


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"ОТКАЗ: {e}")
