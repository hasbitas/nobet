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


def _durum_isareti(serit_dizini):
    isaret = serit_dizini / "durum-isaret"
    if not isaret.exists():
        return None
    deger = isaret.read_text(encoding="utf-8").removesuffix("\n")
    return "dogrulandi" if deger == "doğrulandı" else deger


def _kapat(worktree, capsys):
    assert worktree.is_dir()
    assert akis.main(["kapat", "s1"]) == 0, capsys.readouterr()
    assert not worktree.exists()


def _denetim_hazirla(ortam, maddeler, rapor_maddeleri="", *, bitti_komutu="grep -q yeni src/a.py"):
    tmp, _, sozlesme, *_ = ortam
    baslik = f"# Sözleşme\n## Maddeler\n{maddeler}\n" if maddeler is not None else ""
    sozlesme.write_text(f"{baslik}```bitti\n{bitti_komutu}\n```\n", encoding="utf-8", newline="\n")
    rapor = tmp / "k1-rapor.md"
    rapor.write_text(
        rapor_maddeleri + f"bitti: KARŞILANDI | kanıt: `{bitti_komutu}` → çıkış 0\n",
        encoding="utf-8", newline="\n",
    )
    return ["denetle", "s1", "--rapor", str(rapor)]


def _aday_kaydet(capsys):
    assert akis.main(["kaydet", "s1", "-m", "Doğrulanmış aday"]) == 0, capsys.readouterr()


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
    rapor_maddesi = f"madde 1: KARŞILANDI | kanıt: `{rapor_komutu}` → çıkış 0\n" if rapor_komutu else ""
    denetle = _denetim_hazirla(ortam, maddeler, rapor_maddesi)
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
    if not maddeler:
        log = (dizin / "bitti.log").read_text(encoding="utf-8")
        assert bitti.bitti_alan(log, "sonuc") == "ÖLÇÜLMEDİ"
    _kapat(worktree, capsys)
    isaret = _durum_isareti(dizin)

    assert {
        "denetim_reddedildi": denetim != 0,
        "kanıt_geçerli": kanit,
        "kayıt_reddedildi": kayit != 0,
        "yeni_commit": yeni_commit,
        "temiz_denetim_reddedildi": temiz_denetim != 0,
        "işaret": "taslak" if isaret is None else isaret,
    } == {
        "denetim_reddedildi": True,
        "kanıt_geçerli": False,
        "kayıt_reddedildi": True,
        "yeni_commit": False,
        "temiz_denetim_reddedildi": True,
        "işaret": "taslak",
    }


def test_kaldi_olculmediye_onceliklidir(ortam, kabuksuz_kosum, capsys):
    denetle = _denetim_hazirla(
        ortam,
        "1. Zorunlu el kontrolü.\n2. Eksik dosya: `test -f src/eksik.py` → çıkış 0\n",
        "madde 2: KARŞILANMADI | neden: src/eksik.py yok\n",
    )
    dizin, _ = _aday_yaz(ortam, capsys)

    assert akis.main(denetle) != 0, capsys.readouterr()

    log = (dizin / "bitti.log").read_text(encoding="utf-8")
    assert bitti.bitti_alan(log, "sonuc") == "KALDI"


def test_yalniz_bitti_blogu_yesilken_dogrulandi(ortam, kabuksuz_kosum, capsys):
    denetle = _denetim_hazirla(ortam, None)
    dizin, worktree = _aday_yaz(ortam, capsys)

    assert akis.main(denetle) == 0, capsys.readouterr()
    _aday_kaydet(capsys)
    _kapat(worktree, capsys)

    assert _durum_isareti(dizin) == "dogrulandi"


@pytest.fixture
def yesil_aday(ortam, kabuksuz_kosum, capsys):
    dizin, worktree = _aday_yaz(ortam, capsys)
    assert akis.main(["denetle", "s1"]) == 0, capsys.readouterr()
    _aday_kaydet(capsys)
    assert bitti.bitti_gecerli(dizin, worktree)
    return ortam[1], dizin, worktree


def test_birlesmemis_yesil_aday_dogrulandi_teslim_degil(yesil_aday, capsys):
    repo, dizin, worktree = yesil_aday
    assert git(repo, "rev-list", "HEAD..nobet/s1", "--count") == "1"

    _kapat(worktree, capsys)

    assert _durum_isareti(dizin) == "dogrulandi"


def test_eski_teslim_isareti_kanitsiz_gecerli_degil(ortam, capsys):
    assert ac(ortam) == 0, capsys.readouterr()
    dizin, worktree = serit(ortam)
    (worktree / "tests" / "test_kabul.py").unlink()
    (dizin / "durum-isaret").write_bytes(b"teslim\n")
    assert not bitti.bitti_gecerli(dizin, worktree)

    _kapat(worktree, capsys)

    assert _durum_isareti(dizin) in {None, "taslak"}


def test_commit_uretmeyen_yesil_serit_teslim_degil(ortam, kabuksuz_kosum, capsys):
    _, repo, sozlesme, *_ = ortam
    komut = "test -f src/a.py"
    denetle = _denetim_hazirla(
        ortam,
        f"1. a.py var: `{komut}` → çıkış 0\n",
        f"madde 1: KARŞILANDI | kanıt: `{komut}` → çıkış 0\n",
        bitti_komutu=komut,
    )
    assert akis.main(["ac", str(repo), "s1", "--sahiplik", "src/**", "--sozlesme", str(sozlesme)]) == 0
    dizin, worktree = serit(ortam)

    assert akis.main(denetle) == 0, capsys.readouterr()
    _aday_kaydet(capsys)
    assert not git(worktree, "status", "--porcelain")
    assert git(repo, "rev-list", "HEAD..nobet/s1", "--count") == "0"
    _kapat(worktree, capsys)

    assert _durum_isareti(dizin) in {None, "taslak", "dogrulandi"}


def test_sonucsuz_eski_bitti_log_kanit_degil(yesil_aday, capsys):
    _, dizin, worktree = yesil_aday
    komut_hash = bitti.komut_hash(bitti.bitti_komutu(dizin))
    durum_hash = bitti.durum_hash(worktree)
    (dizin / "bitti.log").write_text(
        f"komut_hash: {komut_hash}\ncikis: 0\ndurum_hash: {durum_hash}\n",
        encoding="utf-8", newline="\n",
    )

    kanit = bitti.bitti_gecerli(dizin, worktree)
    _kapat(worktree, capsys)

    assert (kanit, _durum_isareti(dizin)) in {(False, None), (False, "taslak")}


def test_birlesmis_yesil_aday_teslim(yesil_aday, capsys):
    repo, dizin, worktree = yesil_aday
    git(repo, "merge", "--no-ff", "--no-edit", "nobet/s1")
    assert git(repo, "rev-list", "HEAD..nobet/s1", "--count") == "0"

    _kapat(worktree, capsys)

    assert _durum_isareti(dizin) == "teslim"
