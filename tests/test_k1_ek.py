"""K1 review bulgularının regresyonları."""

import pytest
from test_akis import git, ortam, serit

from nobet import akis, bitti, kapi

__all__ = ["ortam"]


@pytest.fixture
def serit_ac(ortam, monkeypatch):
    tmp, repo, sozlesme, *_ = ortam
    rapor = tmp / "rapor.md"
    rapor.write_text("bitti: KARŞILANDI | kanıt: `bitti-kontrol` → çıkış 0\n", encoding="utf-8")
    monkeypatch.setattr(akis, "calistir", lambda *args: (0, b""))

    def ac(metin="```bitti\nbitti-kontrol\n```\n"):
        sozlesme.write_text(metin, encoding="utf-8")
        sonuc = akis.main(["ac", str(repo), "s1", "--sahiplik", "src/**", "--sozlesme", str(sozlesme)])
        return sonuc, ["denetle", "s1", "--rapor", str(rapor)]

    return ac


def _kanitla(ortam, denetim, *, commit):
    dizin, worktree = serit(ortam)
    if commit:
        (worktree / "src" / "a.py").write_bytes(b"degisti\n")
    assert akis.main(denetim) == 0
    assert akis.main(["kaydet", "s1", "-m", "Doğrulanmış aday"]) == 0
    return dizin, worktree


def test_tabandaki_bos_serit_teslim_olmaz(ortam, serit_ac, capsys):
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, worktree = _kanitla(ortam, denetim, commit=False)
    assert git(worktree, "rev-parse", "HEAD") == (dizin / "taban").read_text(encoding="utf-8").strip()
    assert akis.main(["kapat", "s1"]) == 0
    assert (dizin / "durum-isaret").read_bytes().strip() in (b"dogrulandi", b"taslak")
    assert "görev: done" not in capsys.readouterr().out


def test_ana_dali_ileri_saran_bos_serit_teslim_olmaz(ortam, serit_ac, capsys):
    repo = ortam[1]
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    (repo / "src" / "a.py").write_bytes(b"ana dal ilerledi\n")
    git(repo, "add", "src/a.py")
    git(repo, "commit", "-qm", "Ana dal değişikliği")
    ana_commit = git(repo, "rev-parse", "HEAD")
    dizin, worktree = serit(ortam)
    git(worktree, "merge", "--ff-only", ana_commit)
    _kanitla(ortam, denetim, commit=False)
    assert not (dizin / "kaydet.log").exists()
    assert akis.main(["kapat", "s1"]) == 0
    assert (dizin / "durum-isaret").read_bytes() == b"dogrulandi\n"
    assert "görev: done" not in capsys.readouterr().out


def test_kapali_seritte_bozuk_taban_kayitsiz_commit_ile_gizlenmez(ortam, serit_ac, capsys):
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, _ = _kanitla(ortam, denetim, commit=False)
    assert akis.main(["kapat", "s1"]) == 0
    assert not (dizin / "kaydet.log").exists()
    for taban in (b"\n", b"bozuk\n"):
        (dizin / "taban").write_bytes(taban)
        assert akis.main(["durum", "s1"]) == 2
        assert "taban commit kaydı bozuk" in capsys.readouterr().err


def test_kaydet_kaydi_tam_sha_ve_gecerli_zaman_damgasi_ister(tmp_path):
    sha = "a" * 40
    damga = "2026-12-05T12:34:56+03:00"
    log = tmp_path / "kaydet.log"
    bozuk = [f"{damga}\t{sha[:7]}", f"\t{sha}", f"bozuk\t{sha}", f"2026-02-30T12:34:56+03:00\t{sha}",
             f"2026-12-05T12:34:56\t{sha}", f"{damga}\t{sha}\tfazla"]
    log.write_bytes(("\n".join(bozuk) + "\n").encode())
    assert not akis._kaydedilen_commit_mi(tmp_path, sha)
    assert not akis._kaydedilen_commit_mi(tmp_path, sha[:7])
    with log.open("ab") as akis_log:
        akis_log.write(f"{damga}\t{sha}\n".encode())
    assert akis._kaydedilen_commit_mi(tmp_path, sha)


def test_logda_zorunlu_alanlar_birlikte_ve_tekil(tmp_path):
    (tmp_path / "bitti.cmd").write_bytes(b"bitti-kontrol\n")
    alanlar = ["sonuc: GEÇTİ", "cikis: 0", f"komut_hash: {bitti.komut_hash('bitti-kontrol')}",
               f"durum_hash: {'a' * 40}", "sozlesme_hash: -"]
    tam = "\n".join(alanlar) + "\n"
    assert bitti.olumlu_log(tmp_path, tam)
    for alan in alanlar:
        assert not bitti.olumlu_log(tmp_path, tam.replace(alan + "\n", ""))
        assert not bitti.olumlu_log(tmp_path, tam + alan + "\n")
    assert not bitti.olumlu_log(tmp_path, "\n".join(alanlar[1:-1]))
    assert not bitti.olumlu_log(tmp_path, tam.replace("a" * 40, "bozuk"))


@pytest.mark.parametrize(("olcum", "cikis"), [(124, 0), (akis.KomutKesintisi.ZAMAN_ASIMI, 2)])
def test_madde_124_cikisi_ile_zaman_asimi_farkli(ortam, serit_ac, monkeypatch, olcum, cikis):
    sonuc, denetim = serit_ac("## Maddeler\n1. `madde-kontrol` → çıkış 124\n\n```bitti\nbitti-kontrol\n```\n")
    assert sonuc == 0
    rapor = ortam[0] / "rapor.md"
    rapor.write_text("madde 1: KARŞILANDI | kanıt: `madde-kontrol` → çıkış 124\n"
                     + rapor.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(akis, "calistir", lambda argv, *args: (olcum if argv[-1] == "madde-kontrol" else 0, b""))
    dizin, worktree = serit(ortam)
    assert akis.main(denetim) == cikis
    assert bitti.bitti_gecerli(dizin, worktree) == (cikis == 0)
    assert (dizin / "madde.log").read_bytes() == (b"1\t124\t124\n" if cikis == 0 else b"")
    if cikis:
        assert "zaman aşımı" in (dizin / "madde-cikti.log").read_text(encoding="utf-8")
        assert bitti.bitti_alan((dizin / "bitti.log").read_text(encoding="utf-8"), "sonuc") == akis.OLCULMEDI


@pytest.mark.parametrize("maddeler", [
    "## Maddeler\n1. `madde-kontrol` → çıkış 0.5\n",
    "## Maddeler\n1. `madde-kontrol` → çıkış 256\n",
    "  ## Maddeler\n  1. `madde-kontrol` → çıkış 0\n",
    "## Maddeler\n1. `madde-kontrol` → çıkış 0\n- Numarasız kontrol\n",
    "## Maddeler\n\n## Kabul maddeleri\n1. `madde-kontrol` → çıkış 0\n",
    "1. `madde-kontrol` → çıkış 0\n  2. `atlanmamali` → çıkış 1\n",
    "1. `madde-kontrol` → çıkış 0\n## `atlanmamali` → çıkış 1\n",
])
def test_ac_ve_denetle_ayni_bozuk_sozlesmeyi_reddeder(ortam, serit_ac, maddeler):
    bozuk = maddeler + "\n```bitti\nbitti-kontrol\n```\n"
    assert serit_ac(bozuk)[0] == 2
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, worktree = serit(ortam)
    (dizin / "sozlesme.md").write_text(bozuk, encoding="utf-8")
    assert akis.main(denetim) == 2
    assert not bitti.bitti_gecerli(dizin, worktree)


@pytest.mark.parametrize("cit", ["```metin\n", "````metin\n```\n", "~~~metin\n```\n"])
def test_kapanmamis_cit_maddeleri_gizleyemez(ortam, serit_ac, capsys, cit):
    sozlesme = "```bitti\nbitti-kontrol\n```\n" + cit + "## Maddeler\n1. `madde-kontrol` → çıkış 0\n"
    assert serit_ac(sozlesme)[0] == 2
    assert "kapanmamış kod çiti" in capsys.readouterr().out
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, worktree = serit(ortam)
    assert akis.main(denetim) == 0
    (dizin / "sozlesme.md").write_text(sozlesme, encoding="utf-8")
    assert akis.main(denetim) == 2
    assert "kapanmamış kod çiti" in capsys.readouterr().err
    assert not bitti.bitti_gecerli(dizin, worktree)


def test_virgullu_oksuz_komut_iki_dogrulayicida_da_reddedilir(serit_ac):
    sozlesme = "## Maddeler\n1. `madde-kontrol`, çıkış 0\n\n```bitti\nbitti-kontrol\n```\n"
    assert kapi.sozlesme_dogrula(sozlesme)
    assert serit_ac(sozlesme)[0] == 2


def test_noktali_cikis_ve_madde_bolumu_disindaki_ornekler_gecer(ortam, serit_ac):
    sozlesme = ("````metin\n```\n## Örnek Maddeler\n```\n````\n"
                "## Maddeler\n1. `madde-kontrol` → çıkış 0.\n"
                "## Notlar\nÖrnek: `ornek-kontrol`, çıkış 0\n2. `ornek-kontrol` → çıkış 99\n"
                "```bitti\nbitti-kontrol\n```\n")
    sonuc, denetim = serit_ac(sozlesme)
    assert sonuc == 0
    dizin, worktree = serit(ortam)
    assert kapi.calisir_maddeler(dizin) == {1: ("madde-kontrol", 0)}
    rapor = ortam[0] / "rapor.md"
    rapor.write_text("madde 1: KARŞILANDI | kanıt: `madde-kontrol` → çıkış 0\n"
                     + rapor.read_text(encoding="utf-8"), encoding="utf-8")
    assert akis.main(denetim) == 0
    assert bitti.bitti_gecerli(dizin, worktree)


@pytest.mark.parametrize(("ornek_citi", "bitti_citi"), [("~~~~", "```"), ("````", "~~~")])
def test_ornek_sozlesmedeki_bitti_ve_maddeler_secilemez(ortam, serit_ac, ornek_citi, bitti_citi):
    sozlesme = (f"{ornek_citi}markdown\n## Maddeler\n1. `ornek-kontrol` → çıkış 1\n"
                f"```bitti\nornek-bitti\n```\n{ornek_citi}\n"
                f"## Maddeler\n1. `madde-kontrol` → çıkış 0\n{bitti_citi}bitti\nbitti-kontrol\n{bitti_citi}\n")
    sonuc, denetim = serit_ac(sozlesme)
    assert sonuc == 0
    dizin, _ = serit(ortam)
    assert bitti.bitti_komutu(dizin) == "bitti-kontrol"
    assert kapi.calisir_maddeler(dizin) == {1: ("madde-kontrol", 0)}
    rapor = ortam[0] / "rapor.md"
    rapor.write_text("madde 1: KARŞILANDI | kanıt: `madde-kontrol` → çıkış 0\n"
                     + rapor.read_text(encoding="utf-8"), encoding="utf-8")
    assert akis.main(denetim) == 0


@pytest.mark.parametrize("cit", ["```", "~~~"])
def test_dort_boslukla_girintili_cit_isareti_aradaki_maddeyi_gizlemez(ortam, serit_ac, cit):
    sozlesme = (f"    {cit}bitti\n## Maddeler\n1. `madde-kontrol` → çıkış 1\n    {cit}\n"
                f"{cit}bitti\nbitti-kontrol\n{cit}\n")
    sonuc, denetim = serit_ac(sozlesme)
    assert sonuc == 0
    dizin, _ = serit(ortam)
    assert bitti.bitti_komutu(dizin) == "bitti-kontrol"
    assert akis.main(denetim) == 1
    assert (dizin / "madde.log").read_bytes() == b"1\t0\t1\n"


@pytest.mark.parametrize(("origin", "ana"), [(True, "trunk"), (False, "main")])
def test_ana_dal_gecici_dal_degil(ortam, serit_ac, capsys, origin, ana):
    repo = ortam[1]
    git(repo, "switch", "-c", "deneme")
    git(repo, "branch", "-f", "main", "HEAD")
    if origin:
        git(repo, "branch", "trunk")
        git(repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, _ = _kanitla(ortam, denetim, commit=True)
    assert (dizin / "ana-dal").read_text(encoding="utf-8").strip() == f"refs/heads/{ana}"
    git(repo, "merge", "--ff-only", "nobet/s1")
    assert akis.main(["kapat", "s1"]) == 0
    assert (dizin / "durum-isaret").read_bytes() == b"dogrulandi\n"
    git(repo, "switch", ana)
    git(repo, "merge", "--ff-only", "nobet/s1")
    assert akis.main(["durum", "s1"]) == 0
    assert "görev: done" in capsys.readouterr().out


@pytest.mark.parametrize("eski_serit", [False, True])
def test_belirsiz_ana_dal_uyarir_ve_teslim_etmez(ortam, serit_ac, capsys, eski_serit):
    repo = ortam[1]
    git(repo, "branch", "-m", "deneme")
    if not eski_serit:
        git(repo, "switch", "--detach")
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    if not eski_serit:
        assert "ana dal belirlenemedi" in capsys.readouterr().err
    dizin, _ = _kanitla(ortam, denetim, commit=True)
    if eski_serit:
        (dizin / "ana-dal").unlink()
        git(repo, "merge", "--ff-only", "nobet/s1")
    assert akis.main(["kapat", "s1"]) == 0
    assert "ana dal belirlenemedi" in capsys.readouterr().err
    assert (dizin / "durum-isaret").read_bytes() == b"dogrulandi\n"


def test_durum_birlesmemis_dal_ile_cozulemeyen_refi_ayirir(ortam, serit_ac, capsys):
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    dizin, _ = _kanitla(ortam, denetim, commit=True)
    assert akis.main(["kapat", "s1"]) == 0
    assert akis.main(["durum", "s1"]) == 0
    capsys.readouterr()
    (dizin / "ana-dal").write_bytes(b"refs/heads/silinmis\n")
    assert akis.main(["durum", "s1"]) == 2
    cikti = capsys.readouterr()
    assert "görev: done" not in cikti.out
    assert "merge-base (çıkış 128)" in cikti.err and "refs/heads/silinmis" in cikti.err


@pytest.mark.parametrize("neden", ["bitti-zaman-asimi", "son-ozet"])
def test_denetlenemeyen_bitti_veya_son_ozet_cikis_iki(ortam, serit_ac, monkeypatch, neden):
    sonuc, denetim = serit_ac()
    assert sonuc == 0
    if neden == "bitti-zaman-asimi":
        monkeypatch.setattr(akis, "calistir", lambda *args: (akis.KomutKesintisi.ZAMAN_ASIMI, b""))
    else:
        asil_ozet = bitti.durum_hash
        olcumler = []

        def ozet(worktree):
            if olcumler:
                raise bitti.DurumHashHatasi("Son ölçüm hatası")
            olcumler.append(worktree)
            return asil_ozet(worktree)

        monkeypatch.setattr(bitti, "durum_hash", ozet)
    assert akis.main(denetim) == 2
    dizin, _ = serit(ortam)
    assert bitti.bitti_alan((dizin / "bitti.log").read_text(encoding="utf-8"), "sonuc") == akis.OLCULMEDI
