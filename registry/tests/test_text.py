import pytest

from mlab_registry.classes import find_class_in_title, normalize_class
from mlab_registry.names import (ascii_fold, name_key, sort_key, split_full_name, tidy_name,
                                 title_tr, tr_lower, tr_upper)


def test_turkish_casing():
    assert tr_lower("IŞIL İPEK") == "ışıl ipek"
    assert tr_upper("işıl ılgaz") == "İŞIL ILGAZ"
    assert title_tr("AYŞE NUR YILMAZ") == "Ayşe Nur Yılmaz"
    assert title_tr("IŞIL ÇELİK") == "Işıl Çelik"
    assert title_tr("ayşe-nur İLKER") == "Ayşe-Nur İlker"


def test_tidy_name_fixes_all_caps_and_spacing_but_keeps_mixed_case():
    assert tidy_name("  AYŞE  NUR ") == "Ayşe Nur"
    assert tidy_name("ışıl") == "Işıl"
    assert tidy_name("McKenzie") == "McKenzie"


def test_name_key_ignores_case_and_spacing_but_not_letters():
    assert name_key("AYŞE  NUR", "YILMAZ") == name_key("Ayşe Nur", "Yılmaz")
    assert name_key("Isil", "Celik") != name_key("Işıl", "Çelik")


def test_ascii_fold():
    assert ascii_fold("Işıl Çelik Öğüt Şen İnce") == "Isil Celik Ogut Sen Ince"


def test_split_full_name():
    assert split_full_name(" Ayşe  Nur Yılmaz ") == ("Ayşe Nur", "Yılmaz")
    with pytest.raises(ValueError):
        split_full_name("Tek")


def test_turkish_sort_order():
    assert sorted(["Dede", "Çelik", "Cem"], key=sort_key) == ["Cem", "Çelik", "Dede"]
    assert sorted(["İnce", "Işık", "Ilgaz"], key=sort_key) == ["Ilgaz", "Işık", "İnce"]


@pytest.mark.parametrize("raw, expected", [
    ("9-A", "9-A"), ("9/A", "9-A"), ("9 a", "9-A"), ("9A", "9-A"), ("09-a", "9-A"),
    ("10-B", "10-B"), ("12 / Ç", "12-Ç"), ("9. Sınıf / A Şubesi", "9-A"),
    ("11. SINIF - C ŞUBESİ", "11-C"), ("Hazırlık-B", "HAZ-B"), ("hazırlık / ş", "HAZ-Ş"),
])
def test_normalize_class(raw, expected):
    assert normalize_class(raw) == expected


@pytest.mark.parametrize("raw", ["", "10", "A", "13-A", "Sınıf", "9-ABC"])
def test_normalize_class_rejects(raw):
    with pytest.raises(ValueError):
        normalize_class(raw)


def test_find_class_in_title():
    assert find_class_in_title("9. Sınıf / A Şubesi Öğrenci Listesi") == "9-A"
    assert find_class_in_title("ÖRNEK ANADOLU LİSESİ") is None
