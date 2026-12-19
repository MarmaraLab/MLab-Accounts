"""Import files, all synthetic. XLS isn't covered: writing .xls needs a library we don't ship."""

import openpyxl
import pytest

from mlab_registry.sources import read_students


def test_english_csv(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("student_number,first_name,last_name,class\n"
                 "1409,Ayşe Nur,Yılmaz,9-A\n663,Işıl,Çelik,10-B\n", encoding="utf-8")
    r = read_students(f)
    assert r.errors == []
    assert [(x.number, x.given, x.surname, x.klass) for x in r.rows] == [
        ("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("663", "Işıl", "Çelik", "10-B")]


def test_turkish_excel_csv_cp1254_semicolons_titles_and_footer(tmp_path):
    f = tmp_path / "liste.csv"
    text = ("ÖRNEK ANADOLU LİSESİ;;;\n"
            "Öğrenci Listesi;;;\n"
            ";;;\n"
            "Öğrenci No;Adı;Soyadı;Sınıfı/Şubesi\n"
            "1409;AYŞE NUR;YILMAZ;9. Sınıf / A Şubesi\n"
            " 328 ;  mehmet ; yılmaz ;9/a\n"
            ";;;\n"
            "Toplam: 2;;;\n")
    f.write_bytes(text.encode("cp1254"))
    r = read_students(f)
    assert r.errors == []
    assert [(x.number, x.given, x.surname, x.klass) for x in r.rows] == [
        ("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("328", "Mehmet", "Yılmaz", "9-A")]
    assert r.skipped == 2


def test_xlsx_class_from_title_full_name_column_and_float_numbers(tmp_path):
    f = tmp_path / "9a.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "9A"
    ws.append(["9. Sınıf / A Şubesi Öğrenci Listesi"])
    ws.append([])
    ws.append(["S.No", "Öğrenci No", "Adı Soyadı"])
    ws.append([1, 1409.0, "Ayşe Nur Yılmaz"])
    ws.append([2, 663, "IŞIL ÇELİK"])
    wb.save(f)
    r = read_students(f)
    assert r.errors == []
    assert [(x.number, x.given, x.surname, x.klass) for x in r.rows] == [
        ("1409", "Ayşe Nur", "Yılmaz", "9-A"), ("663", "Işıl", "Çelik", "9-A")]


def test_missing_class_needs_override(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("No,Adı,Soyadı\n12,Ali,Kaya\n", encoding="utf-8")
    assert read_students(f).errors
    r = read_students(f, default_class="11 c")
    assert r.errors == [] and r.rows[0].klass == "11-C"


def test_bad_rows_are_errors(tmp_path):
    f = tmp_path / "s.csv"
    f.write_text("No,Adı,Soyadı,Sınıf\nabc,Ali,Kaya,9-A\n12,Veli,,9-A\n13,Can,Er,9\n", encoding="utf-8")
    errors = read_students(f).errors
    assert len(errors) == 3
    assert "geçersiz okul numarası" in errors[0]


def test_unsupported_file(tmp_path):
    with pytest.raises(ValueError):
        read_students(tmp_path / "s.pdf")
