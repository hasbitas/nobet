"""K1: zorunlu kontrol kanıtı ve birleşmeye bağlı teslim kabulü."""

import subprocess
import sys

import pytest
from test_akis import ac, git, ortam, serit

from nobet import akis, bitti

__all__ = ["ortam"]


@pytest.fixture
def kabuksuz_kosum(monkeypatch):
    """Yalnız fixture'ın kontrol komutlarını eşdeğer Python süreçleriyle koş."""
    kontroller = {
        "test -f src/a.py": "Path('src/a.py').is_file()",
        "test -f src/eksik.py": "Path('src/eksik.py').is_file()",
        "grep -q yeni src/a.py": "'yeni' in Path('src/a.py').read_text(encoding='utf-8')",
    }
    popen = subprocess.Popen

    def baslat(argv, *args, **kwargs):
        if isinstance(argv, (list, tuple)) and list(argv[:2]) == ["sh", "-c"]:
            ifade = kontroller[argv[2]]
            argv = [sys.executable, "-B", "-c", f"from pathlib import Path; raise SystemExit(not ({ifade}))"]
        return popen(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", baslat)


def _aday_yaz(ortam, capsys):
    assert ac(ortam) == 0, capsys.readouterr()
    assert akis.main(["yaz", "s1", "b-yazar", str(ortam[3])]) == 0, capsys.readouterr()
    return serit(ortam)


def _durum_metni(metin):
    return metin.translate(str.maketrans("Iİ", "ıi")).casefold()


def _durum_isareti(serit_dizini):
    isaret = serit_dizini / "durum-isaret"
    return _durum_metni(isaret.read_text(encoding="utf-8").strip()) if isaret.is_file() else ""


@pytest.mark.parametrize(
    ("maddeler", "rapor_komutu"),
    [
        ("1. Eksik dosya: `test -f src/eksik.py` → çıkış 0\n", "test -f src/eksik.py"),
        ("1. a.py var: `test -f src/a.py` → çıkış 0\n2. Zorunlu el kontrolü.\n", "test -f src/a.py"),
        ("", None),
    ],
    ids=["kaldi", "olculmedi", "bos"],
)
def test_gp5_dogrulanmamis_sozlesme_kanit_sayilmaz(ortam, kabuksuz_kosum, capsys, maddeler, rapor_komutu):
    tmp, _, sozlesme, *_ = ortam
    sozlesme.write_text(
        f"# Sözleşme\n## Maddeler\n{maddeler}\n```bitti\ngrep -q yeni src/a.py\n```\n",
        encoding="utf-8", newline="\n",
    )
    rapor = tmp / "k1-rapor.md"
    madde = f"madde 1: KARŞILANDI | kanıt: `{rapor_komutu}` → çıkış 0\n" if rapor_komutu else ""
    rapor.write_text(
        madde + "bitti: KARŞILANDI | kanıt: `grep -q yeni src/a.py` → çıkış 0\n",
        encoding="utf-8", newline="\n",
    )
    denetle = ["denetle", "s1", "--rapor", str(rapor)]
    dizin, worktree = _aday_yaz(ortam, capsys)
    git(worktree, "add", "--", "src/a.py", "tests/test_kabul.py")
    git(worktree, "commit", "-qm", "Fixture adayı")
    (worktree / "src" / "a.py").write_bytes(b"yeni\nikinci\n")
    onceki_head = git(worktree, "rev-parse", "HEAD")

    denetim = akis.main(denetle)
    kanit = bitti.bitti_gecerli(dizin, worktree)
    kayit = akis.main(["kaydet", "s1", "-m", "Doğrulanmamış aday"])
    yeni_commit = git(worktree, "rev-parse", "HEAD") != onceki_head

    git(worktree, "restore", "--source=HEAD", "--staged", "--worktree", "--", "src/a.py")
    assert not git(worktree, "status", "--porcelain")
    temiz_denetim = akis.main(denetle)
    akis.main(["kapat", "s1"])

    assert {
        "denetim_reddedildi": denetim != 0,
        "kanıt_geçerli": kanit,
        "kayıt_reddedildi": kayit != 0,
        "yeni_commit": yeni_commit,
        "temiz_denetim_reddedildi": temiz_denetim != 0,
        "doğrulama_veya_teslim_işareti": _durum_isareti(dizin) in {"doğrulandı", "kabul edildi", "teslim", "done"},
    } == {
        "denetim_reddedildi": True,
        "kanıt_geçerli": False,
        "kayıt_reddedildi": True,
        "yeni_commit": False,
        "temiz_denetim_reddedildi": True,
        "doğrulama_veya_teslim_işareti": False,
    }


@pytest.fixture
def yesil_aday(ortam, kabuksuz_kosum, capsys):
    dizin, worktree = _aday_yaz(ortam, capsys)
    assert akis.main(["denetle", "s1"]) == 0, capsys.readouterr()
    assert akis.main(["kaydet", "s1", "-m", "Doğrulanmış aday"]) == 0, capsys.readouterr()
    assert bitti.bitti_gecerli(dizin, worktree)
    return ortam[1], dizin, worktree


def test_birlesmemis_yesil_aday_dogrulandi_teslim_degil(yesil_aday, capsys):
    repo, dizin, _ = yesil_aday
    assert git(repo, "rev-list", "HEAD..nobet/s1", "--count") == "1"
    capsys.readouterr()

    assert akis.main(["kapat", "s1"]) == 0, capsys.readouterr()
    cikti = _durum_metni(capsys.readouterr().out)
    isaret = _durum_isareti(dizin)

    assert isaret not in {"kabul edildi", "teslim", "done"}, cikti
    assert isaret == "doğrulandı" or "doğrulandı" in cikti


def test_eski_teslim_isareti_kanitsiz_gecerli_degil(ortam, capsys):
    assert ac(ortam) == 0, capsys.readouterr()
    dizin, worktree = serit(ortam)
    (worktree / "tests" / "test_kabul.py").unlink()
    (dizin / "durum-isaret").write_bytes(b"teslim\n")
    assert not bitti.bitti_gecerli(dizin, worktree)

    akis.main(["kapat", "s1"])

    assert _durum_isareti(dizin) not in {"kabul edildi", "teslim", "done"}


def test_birlesmis_yesil_aday_teslim(yesil_aday, capsys):
    repo, dizin, _ = yesil_aday
    git(repo, "merge", "--no-ff", "--no-edit", "nobet/s1")
    assert git(repo, "rev-list", "HEAD..nobet/s1", "--count") == "0"

    assert akis.main(["kapat", "s1"]) == 0, capsys.readouterr()

    assert _durum_isareti(dizin) == "teslim"
