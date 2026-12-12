from mlab_registry.db import Person
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row


def row(number, given, surname, klass):
    return Row(number, given, surname, klass, "test")


def person(username, number, given, surname, klass=None, status="active", year=2026):
    return Person(f"id-{username}", username, number, given, surname, status, year, None,
                  None, None, klass)


def test_lifecycle_cases():
    people = [
        person("26-1", "1", "Ayşe", "Yılmaz", "9-A"),          # same class -> keep
        person("26-2", "2", "Mehmet", "Kaya", "9-A"),          # new class -> move
        person("26-3", "3", "Işıl", "Çelik", "9-B"),           # missing -> disable
        person("26-4", "4", "Ali", "Demir", "9-B"),            # number now has another name -> review
        person("25-5", "5", "Can", "Er", status="left"),       # same name again -> reactivate
        person("25-6", "6", "Ece", "Su", status="left"),       # number reused by someone new -> create
    ]
    rows = [
        row("1", "AYŞE", "YILMAZ", "9-A"),
        row("2", "Mehmet", "Kaya", "10-A"),
        row("4", "Veli", "Demir", "9-B"),
        row("5", "Can", "Er", "11-A"),
        row("6", "Ela", "Tan", "9-C"),
        row("7", "Deniz", "Ak", "9-C"),
    ]
    plan = make_plan(rows, people, 2026)
    assert [p.username for p, _ in plan.keep] == ["26-1"]
    assert [(p.username, r.klass) for p, r in plan.move] == [("26-2", "10-A")]
    assert [p.username for p in plan.disable] == ["26-3"]
    assert [(i.row.number, i.person.username) for i in plan.review] == [("4", "26-4")]
    assert [(p.username, r.klass) for p, r in plan.reactivate] == [("25-5", "11-A")]
    assert [r.number for r in plan.create] == ["6", "7"]


def test_partial_import_never_disables():
    people = [person("26-3", "3", "Işıl", "Çelik", "9-B")]
    plan = make_plan([row("7", "Deniz", "Ak", "9-C")], people, 2026, partial=True)
    assert plan.disable == [] and len(plan.create) == 1


def test_duplicates():
    people = [person("26-8", "8", "Ada", "Kar", "9-A")]
    rows = [row("1", "Ayşe", "Yılmaz", "9-A"), row("1", "Ayşe", "Yılmaz", "9-A"),
            row("8", "Ada", "Kar", "9-A"), row("8", "Ada", "Kara", "9-A")]
    plan = make_plan(rows, people, 2026)
    assert plan.duplicates == 1
    assert len(plan.create) == 1
    assert [i.row.number for i in plan.review] == ["8", "8"]
    assert plan.disable == []  # 8 is in the file, just ambiguous


def test_new_school_year_sets_every_class_again():
    people = [person("26-1", "1", "Ayşe", "Yılmaz", klass=None)]  # not enrolled in 2027 yet
    plan = make_plan([row("1", "Ayşe", "Yılmaz", "10-A")], people, 2027)
    assert [(p.username, r.klass) for p, r in plan.move] == [("26-1", "10-A")]
