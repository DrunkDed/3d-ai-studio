"""Карта визарда: пункты, режимы и блокировки. Скрипт project.py берёт порядок и правила только отсюда."""

MODES = {"engineering": "инженерный", "art": "художественный", "mixed": "смешанный"}
E, A, M = "engineering", "art", "mixed"
ALL, ENG, ART = (E, A, M), (E, M), (A, M)

SECTIONS = {
    "base": "Основа", "engineering": "Инженерная часть", "art": "Художественная часть",
    "mix": "Стыковка", "out": "Печать и выпуск",
}

# kind: data   ответ пользователя или измерение
#       work   результат работы Claude, обычно с файлами
#       gate   согласование: закрывается только словами пользователя о показанных файлах
# skip: пункт можно пропустить с причиной, если изделию он не нужен
ITEMS = [
    dict(id="goal", section="base", title="Цель и режим", modes=ALL, needs=[], kind="data",
         how="Что изделие делает, где стоит, какой режим подходит"),
    dict(id="printer", section="base", title="Принтер и сопло", modes=ALL, needs=[], kind="data",
         how="Навык brief. Спросить в каждом проекте вместе с AMS, ничего не подставлять"),
    dict(id="size", section="base", title="Габариты", modes=ALL, needs=["goal"], kind="data",
         how="Навык brief. Предельные размеры или высота фигурки"),
    dict(id="refs", section="base", title="Фото и референсы", modes=ALL, needs=["goal"], kind="data", skip=True,
         how="Навык brief. Фото, эскизы, стиль; сохранить в inputs/"),
    dict(id="material", section="base", title="Материалы", modes=ALL, needs=["goal", "printer"], kind="data",
         how="Навык brief. С AMS: катушки по слотам"),

    dict(id="mating", section="engineering", title="Сопряжения", modes=ENG, needs=["goal"], kind="data", skip=True,
         how="Навык brief. Размеры ответных деталей и чем измерены"),
    dict(id="loads", section="engineering", title="Нагрузки", modes=ENG, needs=["goal"], kind="data", skip=True,
         how="Сила, направление, место, температура"),
    dict(id="model", section="engineering", title="Параметрическая модель", modes=ENG, needs=["mating", "size"],
         kind="work", how="Навык model: model.py, STEP, STL"),
    dict(id="hardware", section="engineering", title="Непечатные детали", modes=ENG, needs=["model"], kind="work", skip=True,
         how="Навык hardware: втулки, штифты, анкеры, магниты, крепёж. Покупные и на изготовление; нет таких, пропустить с причиной"),
    dict(id="strength", section="engineering", title="Расчёт прочности", modes=ENG,
         needs=["model", "loads", "material"], kind="work", skip=True,
         how="Навык strength: расчёт с допущениями и запасом; без нагрузок пропустить с причиной"),
    dict(id="drawing", section="engineering", title="Согласование чертежа", modes=ENG, needs=["model", "hardware", "strength"],
         kind="gate", how="Навык drawings, сборка и задания мастеру, модель в 3D Builds"),

    dict(id="meshes", section="art", title="Исходные STL", modes=ART, needs=["goal"], kind="data",
         how="Навык sculpt. Пользователь загружает один или несколько STL: команды mesh и join, затем set meshes"),
    dict(id="form", section="art", title="Согласование общей формы", modes=ART, needs=["meshes", "size"],
         kind="gate", how="Навык sculpt, этап form. Собранная модель в 3D Builds, сверка с референсами"),
    dict(id="detail", section="art", title="Детализация", modes=ART, needs=["form"], kind="work", skip=True,
         how="Навык sculpt, этап detail. Исходный STL не менять"),
    dict(id="colors", section="art", title="Цвета", modes=ART, needs=["goal"], kind="data", skip=True,
         how="Один цвет на тело, соответствие катушкам"),
    dict(id="look", section="art", title="Согласование итогового вида", modes=ART, needs=["detail", "colors"],
         kind="gate", how="Модель в цвете в 3D Builds"),

    dict(id="zone", section="mix", title="Зона узла внутри формы", modes=(M,), needs=["mating", "form"], kind="work",
         how="Навык sculpt, references/mixed.md: где стоит узел и сколько вокруг стенки"),
    dict(id="merge", section="mix", title="Объединение и проверка стенок", modes=(M,),
         needs=["zone", "drawing", "look"], kind="work", how="Навык sculpt, этап mix: вырез или слияние узла из model.py с сеткой"),
    dict(id="fit", section="mix", title="Согласование стыковки", modes=(M,), needs=["merge"], kind="gate",
         how="Разрез по узлу (sculpt.py section) и модель в 3D Builds"),

    dict(id="print", section="out", title="Проект Bambu Studio", modes=ALL,
         needs=["drawing", "look", "fit", "printer", "material"], kind="work", how="Навык print-project"),
    dict(id="tables", section="out", title="Таблицы", modes=ALL, needs=["print"], kind="work", skip=True,
         how="Навык tables"),
    dict(id="release", section="out", title="Выпуск", modes=ALL, needs=["print", "tables"], kind="gate",
         how="Навык release"),
]
