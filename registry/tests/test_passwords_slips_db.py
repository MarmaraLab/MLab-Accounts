import re
import stat

from mlab_registry import passwords, slips
from mlab_registry.db import Database


def test_word_list():
    words = passwords.words()
    assert len(words) >= 1000
    assert all(re.fullmatch(r"[a-z]{3,8}", w) for w in words)
    assert passwords.entropy_bits() > 27


def test_generate_format_and_name_tokens():
    for _ in range(2000):
        pw = passwords.generate("1409", "Deniz Kalem Yıldız")
        assert re.fullmatch(r"[a-z]{3,8}-[a-z]{3,8}-[0-9]{2}", pw)
        assert "deniz" not in pw and "kalem" not in pw and "yildiz" not in pw


def test_forbidden_tokens():
    assert passwords.forbidden_tokens("1409", "Ali Su Işıl") == {"1409", "ali", "ışıl", "isil"}


def test_slips_file_is_private_and_escaped(tmp_path):
    issued = [slips.Slip("26-2", "elma-armut-01", "Zeynep", "<Ak>", "9-B"),
              slips.Slip("26-1", "kalem-deniz-47", "Ayşe", "Çelik", "9-A"),
              slips.Slip("26-3", "orman-kedi-73", "Ali", "Cem", "9-A")]
    path = slips.write(issued, tmp_path / "slips", "test", school="Örnek Lisesi")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    html = path.read_text(encoding="utf-8")
    assert "&lt;Ak&gt;" in html and "<Ak>" not in html
    assert html.index("Cem") < html.index("Çelik") < html.index("&lt;Ak&gt;")  # class, then Turkish order
    assert html.count("<section>") == 2
    second = slips.write(issued, tmp_path / "slips", "test")
    assert second != path


def test_db_file_private_and_a_number_has_one_holder(tmp_path):
    db = Database(tmp_path / "data" / "r.sqlite3")
    assert stat.S_IMODE((tmp_path / "data" / "r.sqlite3").stat().st_mode) == 0o600
    assert db.number_holder("1409") is None
    p = db.add_person(username="26-1409", number="1409", given="A", surname="B", year=2026,
                      ad_guid="g1", ad_sid="S-1-5-21-1-2-3-1107")
    assert p.rid == 1107
    db.set_status(p.id, "left")
    assert db.number_holder("1409").id == p.id  # disabled, but still there
    db.remove_person(db.person(id=p.id))
    assert db.number_holder("1409") is None
