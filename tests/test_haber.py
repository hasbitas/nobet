"""nobet-haber: zarf şeması, dosya posta kutusu, ayar.toml'dan yönlendirme, sahte sağlayıcı komutuyla adaptör.

Model çağrısı yok: sağlayıcı komutu tmp_path'teki küçük bir Python betiğidir.
"""
import errno
import io
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from nobet import akis, ayar, haber

SAHTE = r'''
import argparse, json, os, pathlib, sys
a = argparse.ArgumentParser()
for ad in ("--rol", "--model", "--istem", "--cikti"):
    a.add_argument(ad)
a = a.parse_args()
istem = pathlib.Path(a.istem).read_text(encoding="utf-8") if a.istem else sys.stdin.read()
if os.environ.get("SAHTE_IZ"):
    with open(os.environ["SAHTE_IZ"], "a", encoding="utf-8") as f:
        f.write(f"{a.rol} {a.model}\n")
if os.environ.get("SAHTE_ORTAM"):
    pathlib.Path(os.environ["SAHTE_ORTAM"]).write_text(json.dumps(dict(os.environ)), encoding="utf-8")
if a.model in os.environ.get("SAHTE_KOTA", "").split(","):
    print("hata: rate limit exceeded, sonra dene")
    sys.exit(3)
mod = os.environ.get("SAHTE_MOD", "")
if mod == "agac":
    (pathlib.Path.cwd() / "src" / "a.py").write_text("reviewer yazdi\n")
if mod == "serit-boz":
    (pathlib.Path(os.environ["SAHTE_SERIT"]) / "sahiplik").write_text("**\n")
if mod == "hata":
    print("bozuldu")
    sys.exit(5)
govde = istem.split("----- mesaj -----")[1].split("----- mesaj sonu -----")[0].strip()
cevap = f"cevap {a.model} {a.rol}\nmesaj: {govde}"
if mod == "sir":
    cevap += "\nanahtar: sk-" + "A1b2C3d4" * 4
if mod == "ansi":
    cevap += "\n\x1b[31mkirmizi\x1b[0m\x07"
if mod == "konu":
    cevap += "\nrate limit kodunu inceledim"
print("gunluk satiri " + ("sk-" + "Z9y8X7w6" * 4 if mod == "sir" else ""))
if a.cikti:
    pathlib.Path(a.cikti).write_text(cevap, encoding="utf-8")
else:
    print(cevap)
'''

GUVENLI_AD = re.compile(r"[A-Za-z0-9._-]+")


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    """Üç cli sağlayıcı: sag-a (yazar + inceler), sag-b ve sag-c (yalnız reviewer). Posta tmp altında."""
    for ad in ("SAHTE_MOD", "SAHTE_KOTA", "SAHTE_IZ", "SAHTE_ORTAM", "SAHTE_SERIT"):
        monkeypatch.delenv(ad, raising=False)
    monkeypatch.setenv("NOBET_HABER_DIZIN", str(tmp_path / "posta"))
    sahte = tmp_path / "sahte.py"
    sahte.write_text(SAHTE, encoding="utf-8")
    py = shlex.quote(sys.executable) + " " + shlex.quote(str(sahte))
    dosya_ile = json.dumps(py + " --rol {rol} --model {model} --istem {istem} --cikti {cikti}")
    stdin_ile = json.dumps(py + " --rol {rol} --model {model}")
    ayar_f = tmp_path / "ayar.toml"
    ayar_f.write_text(
        f'[[saglayici]]\nad = "sag-a"\ntur = "cli"\nkomut = {dosya_ile}\nmodeller = ["a-yazar", "a-inceler"]\n\n'
        f'[[saglayici]]\nad = "sag-b"\ntur = "cli"\nkomut = {stdin_ile}\nmodeller = ["b-inceler"]\n'
        'roller = ["reviewer"]\n\n'
        f'[[saglayici]]\nad = "sag-c"\ntur = "cli"\nkomut = {dosya_ile}\nmodeller = ["c-inceler"]\n'
        'roller = ["reviewer"]\n',
        encoding="utf-8")
    monkeypatch.setenv("NOBET_AYAR", str(ayar_f))
    calisma = tmp_path / "calisma"
    calisma.mkdir()
    return tmp_path, ayar_f, calisma


def taslak(**kw):
    z = {"is_id": "is-1", "tur": "gorev", "gonderen": {"profil": "yonetici", "rol": "yonetici"},
         "alici": {"profil": None, "rol": "yazici"}, "govde": {"metin": "merhaba"}}
    z.update(kw)
    return z


def tam(**kw):
    return haber.taslak_tamamla(taslak(**kw))


def sag():
    return ayar.saglayicilar()


def cli(capsys, *argv, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8"))
    kod = haber.main(["--json", *argv])
    cikti = capsys.readouterr()
    satirlar = [s for s in cikti.out.splitlines() if s.strip()]
    return kod, (json.loads(satirlar[-1]) if satirlar else None), cikti.err


def gonder_dosya(tmp_path, zarf, ad="zarf.json"):
    f = tmp_path / ad
    f.write_text(json.dumps(zarf, ensure_ascii=False), encoding="utf-8")
    return str(f)


# --- şema -----------------------------------------------------------------------------------

def test_gecerli_zarf_ve_sema_ayni_alanlar():
    z = haber.olustur(is_id="is-1", tur="soru", gonderen={"profil": "a-yazar", "rol": "yazici"},
                      alici={"profil": "yonetici", "rol": "yonetici"}, metin="çok satırlı\n\tmetin",
                      govde={"ek_bilgi": {"liste": [1, 2.5, None, True]}},
                      ekler=[{"yol": "docs/fark.txt", "sha256": "a" * 64}])
    assert haber.dogrula(z) is z
    s = haber.sema()
    assert s["required"] == list(haber.ZARF_ALANLARI)
    assert set(s["properties"]) == set(haber.ZARF_ALANLARI)
    assert s["properties"]["tur"]["enum"] == list(haber.TURLER)
    assert s["$defs"]["taraf"]["properties"]["rol"]["enum"] == list(haber.ROLLER)
    json.dumps(s)


def _bozuk(**degisen):
    z = tam()
    for yol, deger in degisen.items():
        hedef = z
        parcalar = yol.split("__")
        for p in parcalar[:-1]:
            hedef = hedef[p]
        if deger is KALDIR:
            del hedef[parcalar[-1]]
        else:
            hedef[parcalar[-1]] = deger
    return z


KALDIR = object()


@pytest.mark.parametrize("degisen", [
    {"fazla": 1},
    {"govde": KALDIR},
    {"surum": True},
    {"surum": 2},
    {"id": "../../etc/passwd"},
    {"id": "A" * 32},
    {"ebeveyn": ""},
    {"is_id": "../x"},
    {"is_id": "a" * 65},
    {"tur": "komut"},
    {"gonderen__komut": "rm"},
    {"gonderen__rol": "kok"},
    {"gonderen__profil": "a\x1b[2Jb"},
    {"gonderen__profil": "a\u202eb"},
    {"gonderen__profil": " bosluk"},
    {"gonderen__profil": "baskasi"},             # yonetici rolü yalnız 'yonetici' profiliyle
    {"alici__rol": "reviewer"},                   # yazici alanı yok
    {"zaman": "2026-13-40T00:00:00Z"},
    {"zaman": "2026-01-01 00:00:00"},
    {"govde": {"baska": "x"}},
    {"govde": {"metin": 5}},
    {"govde__Kotu-Anahtar": 1},
    {"govde__metin": "x" * (haber.METIN_SINIRI + 1)},
    {"govde__metin": "nul\x00karakter"},
    {"govde__metin": "yarim \ud800 vekil"},
    {"govde__sayi": float("nan")},
    {"govde__nesne": object()},
    {"govde__derin": {"a": {"b": {"c": {"d": {"e": {"f": {"g": 1}}}}}}}},
    {"ekler": [{"yol": "../disari", "sha256": "a" * 64}]},
    {"ekler": [{"yol": "/etc/passwd", "sha256": "a" * 64}]},
    {"ekler": [{"yol": "C:/Windows/x", "sha256": "a" * 64}]},
    {"ekler": [{"yol": "a\\..\\b", "sha256": "a" * 64}]},
    {"ekler": [{"yol": "a//b", "sha256": "a" * 64}]},
    {"ekler": [{"yol": "a", "sha256": "A" * 64}]},
    {"ekler": [{"yol": "a", "sha256": "a" * 64, "komut": "x"}]},
    {"ekler": [{"yol": f"d/{i}", "sha256": "a" * 64} for i in range(haber.EK_SINIRI + 1)]},
    {"govde__liste": ["x" * 1000] * 600},         # boyut sınırı
])
def test_gecersiz_zarf_reddedilir(degisen):
    with pytest.raises(haber.ZarfHatasi):
        haber.dogrula(_bozuk(**degisen))


def test_ebeveyn_kendisi_olamaz():
    z = tam()
    z["ebeveyn"] = z["id"]
    with pytest.raises(haber.ZarfHatasi, match="kendisi"):
        haber.dogrula(z)


@pytest.mark.parametrize("veri", [
    b'{"a": 1, "a": 2}',
    b'{"a": NaN}',
    b'{"a": Infinity}',
    b"[" * 200_000,
    b"\xff\xfe{}",
    b'{"a": ' + b"9" * 5000 + b"}",
    b"x" * (haber.ZARF_SINIRI + 1),
    b"{bozuk",
# Kısa kimlik: pytest test kimliğini PYTEST_CURRENT_TEST ortam değişkenine yazar; Windows 32767 karakter sınırı.
], ids=["yinelenen-anahtar", "nan", "infinity", "derin-ic-ice", "utf16-bom", "uzun-sayi", "boyut-asimi", "bozuk"])
def test_coz_saldiri_girdileri(veri):
    with pytest.raises(haber.ZarfHatasi):
        haber.coz(veri)


def test_coz_bom_kabul():
    assert haber.coz(b"\xef\xbb\xbf{\"a\": 1}") == {"a": 1}


# --- posta kutusu ---------------------------------------------------------------------------

def test_posta_gidis_donus(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z = haber.dogrula(tam(alici={"profil": "a-yazar", "rol": "yazici"}))
    yol = posta.birak("a-yazar", z)
    assert yol.parent.name == "gelen" and yol.name == f"{z['id']}.json"
    assert not list((yol.parent.parent / ".gecici").iterdir())
    [(durum, _, okunan, hata)] = posta.liste("a-yazar")
    assert (durum, okunan, hata) == ("gelen", z, "")
    with pytest.raises(haber.ZarfVar):
        posta.birak("a-yazar", z)
    assert posta.onayla("a-yazar", z["id"]) == "gelen"
    assert posta.bul("a-yazar", z["id"])[0] == "islenen"
    with pytest.raises(haber.ZarfVar):  # işlenmiş zarf tekrar gönderilemez
        posta.birak("a-yazar", z)
    assert posta.liste("a-yazar") == []
    assert [k[1] for k in posta.kutular()] == ["a-yazar"]


def test_es_zamanli_yazim_atomik_ve_eksiksiz(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    hatalar, bitti = [], threading.Event()

    def yazar(n):
        try:
            for i in range(25):
                posta.birak("ortak", haber.dogrula(tam(alici={"profil": "a-yazar", "rol": "yazici"},
                                                        govde={"metin": f"{n}-{i} " + "y" * 4000})))
        except Exception as e:  # noqa: BLE001 - testte her hata toplanır
            hatalar.append(e)

    def okur():
        while not bitti.is_set():
            for _, _, zarf, hata in posta.liste("ortak"):
                if zarf is None:
                    hatalar.append(AssertionError(hata))  # yarım dosya görünmemeli

    iplikler = [threading.Thread(target=yazar, args=(n,)) for n in range(8)]
    o = threading.Thread(target=okur)
    o.start()
    for t in iplikler:
        t.start()
    for t in iplikler:
        t.join()
    bitti.set()
    o.join()
    assert hatalar == []
    liste = posta.liste("ortak")
    assert len(liste) == 200 and all(z is not None for _, _, z, _ in liste)
    assert not list((posta.kutu("ortak") / ".gecici").iterdir())


def test_ayni_zarf_es_zamanli_bir_kez_yazilir_ve_bir_kez_alinir(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z = haber.dogrula(tam())
    sonuc, kilit = [], threading.Lock()

    def yaz():
        try:
            posta.birak("ortak", z)
            r = "tamam"
        except haber.ZarfVar:
            r = "var"
        with kilit:
            sonuc.append(r)

    def al():
        r = posta.tasi("ortak", z["id"], "gelen", "isleniyor")
        with kilit:
            sonuc.append(r)

    for hedef in (yaz, al):
        sonuc.clear()
        iplikler = [threading.Thread(target=hedef) for _ in range(16)]
        for t in iplikler:
            t.start()
        for t in iplikler:
            t.join()
        assert sonuc.count("tamam" if hedef is yaz else True) == 1


# Alt süreç işçisi: argv = src, kip, posta kökü, [kimlikler]. "yaris": stdin'deki her "<kimlik> <an_ns>" satırında o
# ana dek döner, zarfı almayı dener, 1/0 basar. "dongu": öldürülene dek zarfları gelen <-> isleniyor arasında taşır.
ISCI = r'''
import sys, threading, time
sys.path.insert(0, sys.argv[1])
from nobet import haber
kip, posta, kimlikler = sys.argv[2], haber.Posta(sys.argv[3]), sys.argv[4:]
if kip == "yaris":
    print("hazir", flush=True)
    for satir in sys.stdin:
        kimlik, an = satir.split()
        while time.time_ns() < int(an):
            pass
        print(int(posta.tasi("ortak", kimlik, "gelen", "isleniyor")), flush=True)
else:
    tasinan = [0]
    def dongu():
        while True:
            for k in kimlikler:
                if posta.tasi("ortak", k, "gelen", "isleniyor") or posta.tasi("ortak", k, "isleniyor", "gelen"):
                    tasinan[0] += 1
    for _ in range(4):
        threading.Thread(target=dongu, daemon=True).start()
    while tasinan[0] < 40:
        time.sleep(0.001)
    print("hazir", flush=True)
    time.sleep(120)
'''


def _isci(tmp_path, kip, posta, *kimlikler):
    betik = tmp_path / "isci.py"
    betik.write_text(ISCI, encoding="utf-8")
    src = str(Path(haber.__file__).resolve().parents[1])
    p = subprocess.Popen([sys.executable, "-B", str(betik), src, kip, str(posta.kok), *kimlikler],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    _hazir_bekle(p)
    return p


def _satir(p, sure=60):
    """Alt sürecin stdout'undan bir satır; sure saniyede gelmezse süreci öldürür ve testi düşürür."""
    kutu = []
    t = threading.Thread(target=lambda: kutu.append(p.stdout.readline()), daemon=True)
    t.start()
    t.join(sure)
    if t.is_alive():
        p.kill()  # stdout kapanır, okuyan iplik döner
        t.join(10)
        pytest.fail(f"alt süreç {sure} sn içinde satır yazmadı")
    return kutu[0].strip()


def _hazir_bekle(p):
    try:
        assert _satir(p) == "hazir"
    except BaseException:
        _kapat([p])
        raise


def _kapat(surecler):
    for p in surecler:
        p.kill()
        p.wait()
        p.stdin.close()
        p.stdout.close()


def _ortak_zarf(posta):
    z = haber.dogrula(tam())
    return z, posta.birak("ortak", z)


def _konumlar(posta, zarf_id):
    return [d for d in haber.DURUMLAR if os.path.lexists(posta._yol("ortak", d, zarf_id))]


def _gecici_bos(posta):
    return not list((posta.kutu("ortak") / ".gecici").iterdir())


def test_tasi_bariyerli_yarista_her_turda_tam_bir_kazanan(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    for _ in range(60):
        z, _ = _ortak_zarf(posta)
        bariyer, sonuc = threading.Barrier(16), []

        def al(kimlik=z["id"], bariyer=bariyer, sonuc=sonuc):
            bariyer.wait()
            sonuc.append(posta.tasi("ortak", kimlik, "gelen", "isleniyor"))

        iplikler = [threading.Thread(target=al) for _ in range(16)]
        for t in iplikler:
            t.start()
        for t in iplikler:
            t.join()
        assert sorted(sonuc) == [False] * 15 + [True]
        assert _konumlar(posta, z["id"]) == ["isleniyor"]
    assert _gecici_bos(posta)


def _dizin_sayisi(posta, durum):
    return len(list((posta.kutu("ortak") / durum).iterdir()))


def test_tasi_farkli_hedef_yarisinda_tam_bir_kazanan_ve_tek_durum(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    for tur in range(60):
        z, _ = _ortak_zarf(posta)
        bariyer, sonuc = threading.Barrier(16), []

        def al(hedef, kimlik=z["id"], bariyer=bariyer, sonuc=sonuc):
            bariyer.wait()
            sonuc.append((posta.tasi("ortak", kimlik, "gelen", hedef), hedef))

        iplikler = [threading.Thread(target=al, args=(hedef,)) for hedef in ("isleniyor", "islenen") * 8]
        for t in iplikler:
            t.start()
        for t in iplikler:
            t.join()
        kazananlar = [hedef for alindi, hedef in sonuc if alindi]
        assert len(sonuc) == 16 and len(kazananlar) == 1  # iki hedeften yalnız biri, yalnız bir çağırana
        assert posta.bul("ortak", z["id"])[0] == kazananlar[0]
        assert _konumlar(posta, z["id"]) == kazananlar  # zarf kazananın hedefinde, başka yerde değil
        assert _dizin_sayisi(posta, "gelen") == 0
        assert _dizin_sayisi(posta, "isleniyor") + _dizin_sayisi(posta, "islenen") == tur + 1  # ne kayıp ne çift
    assert _gecici_bos(posta)


def test_tasi_ile_onayla_yarisinda_zarf_tek_durumda(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    for tur in range(60):
        z, _ = _ortak_zarf(posta)
        bariyer, alanlar, onaylar = threading.Barrier(16), [], []

        def al(kimlik=z["id"], bariyer=bariyer, alanlar=alanlar):
            bariyer.wait()
            alanlar.append(posta.tasi("ortak", kimlik, "gelen", "isleniyor"))

        def onayla(kimlik=z["id"], bariyer=bariyer, onaylar=onaylar):
            bariyer.wait()
            onaylar.append(posta.onayla("ortak", kimlik))

        iplikler = [threading.Thread(target=hedef) for hedef in (al, onayla) * 8]
        for t in iplikler:
            t.start()
        for t in iplikler:
            t.join()
        [durum] = _konumlar(posta, z["id"])  # ne kayıp ne çift
        assert posta.bul("ortak", z["id"])[0] == durum and durum in ("isleniyor", "islenen")
        assert len(alanlar) == len(onaylar) == 8 and alanlar.count(True) <= 1
        assert onaylar.count("gelen") <= 1  # gelen/'den doğrudan onay en çok bir çağıranda
        if durum == "isleniyor":  # hiçbir onay taşıyamadı: zarfı alan tek çağıran var
            assert alanlar.count(True) == 1 and set(onaylar) == {None}
        assert _dizin_sayisi(posta, "gelen") == 0
        assert _dizin_sayisi(posta, "isleniyor") + _dizin_sayisi(posta, "islenen") == tur + 1
    assert _gecici_bos(posta)


def test_tasi_surecler_arasi_yarista_tam_bir_kazanan(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    surecler = []
    try:
        surecler.extend(_isci(tmp_path, "yaris", posta) for _ in range(4))
        for _ in range(30):
            z, _ = _ortak_zarf(posta)
            an = time.time_ns() + 5_000_000
            for p in surecler:
                p.stdin.write(f"{z['id']} {an}\n")
                p.stdin.flush()
            assert sorted(_satir(p) for p in surecler) == ["0", "0", "0", "1"]
            assert _konumlar(posta, z["id"]) == ["isleniyor"]
    finally:
        _kapat(surecler)


def test_tasi_ortasinda_olen_surec_zarfi_kaybetmez_ve_kilitlemez(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    zarflar = [_ortak_zarf(posta)[0] for _ in range(6)]
    for gecikme in (0.0, 0.02, 0.05, 0.09):
        p = _isci(tmp_path, "dongu", posta, *(z["id"] for z in zarflar))
        time.sleep(gecikme)
        _kapat([p])  # taşıma döngüsünün ortasında öldür
        for z in zarflar:
            [durum] = _konumlar(posta, z["id"])  # ne kayıp ne çift
            oteki = "isleniyor" if durum == "gelen" else "gelen"
            assert posta.tasi("ortak", z["id"], durum, oteki) and posta.tasi("ortak", z["id"], oteki, durum)
            assert posta.oku(posta.bul("ortak", z["id"])[1]) == z
    assert _gecici_bos(posta)
    assert {f.name for d in ("gelen", "isleniyor") for f in (posta.kutu("ortak") / d).iterdir()} \
        == {f"{z['id']}.json" for z in zarflar}


def test_tasi_dosya_acikken(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z, yol = _ortak_zarf(posta)
    with open(yol, "rb"):
        alindi = posta.tasi("ortak", z["id"], "gelen", "isleniyor")
        if sys.platform == "win32":  # Windows: başka yerde açık dosya taşınmaz, yerinde kalır
            assert alindi is False and _konumlar(posta, z["id"]) == ["gelen"]
    if sys.platform == "win32":
        assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is True  # kapanınca kilit kalmaz
    else:
        assert alindi is True  # POSIX: açık dosyanın adı değişebilir
    assert _konumlar(posta, z["id"]) == ["isleniyor"]
    assert posta.oku(posta.bul("ortak", z["id"])[1]) == z and _gecici_bos(posta)


def test_tasi_kutu_ya_da_kaynak_yoksa_ve_hedef_doluysa_false(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    yok = haber.yeni_id()
    assert posta.tasi("yok", yok, "gelen", "isleniyor") is False
    assert not (tmp_path / "p").exists()  # taşıma kutu oluşturmaz
    z, yol = _ortak_zarf(posta)
    assert posta.tasi("ortak", yok, "gelen", "isleniyor") is False  # kutu var, zarf yok
    assert posta.tasi("ortak", z["id"], "isleniyor", "islenen") is False  # zarf o durumda değil
    assert posta.tasi("ortak", z["id"], "gelen", "gelen") is False  # kaynak == hedef
    rakip = yol.parent.parent / "isleniyor" / yol.name
    rakip.write_bytes(b"rakip")
    assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is False  # hedefte aynı kimlik: üzerine yazılmaz
    assert rakip.read_bytes() == b"rakip" and posta.oku(yol) == z


def test_tasi_beklenmeyen_hatayi_yutmaz(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z, _ = _ortak_zarf(posta)

    def bozuk(kaynak, hedef):
        raise OSError(errno.EIO, "aygıt hatası")

    monkeypatch.setattr(haber, "_adlandir", bozuk)
    with pytest.raises(OSError, match="aygıt hatası"):
        posta.tasi("ortak", z["id"], "gelen", "isleniyor")
    assert _konumlar(posta, z["id"]) == ["gelen"]


def test_geri_kuyruk_ile_yarista_zarfin_tek_sahibi_olur(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z, _ = _ortak_zarf(posta)
    durum, ihlal, kilit, son = {"sahip": 0, "alim": 0}, [], threading.Lock(), time.monotonic() + 60

    def isleyici():
        while time.monotonic() < son:
            with kilit:
                if durum["alim"] >= 150 or ihlal:
                    return
            if not posta.tasi("ortak", z["id"], "gelen", "isleniyor"):
                continue
            with kilit:
                durum["sahip"] += 1
                durum["alim"] += 1
                if durum["sahip"] != 1:
                    ihlal.append("aynı zarf iki işleyicide")
            if _konumlar(posta, z["id"]) != ["isleniyor"]:
                ihlal.append("alınan zarf isleniyor/'da değil")
            with kilit:
                durum["sahip"] -= 1
            if not posta.tasi("ortak", z["id"], "isleniyor", "gelen"):  # işlenemedi: kuyruğa geri
                ihlal.append("sahibin geri kuyruğu reddedildi")

    iplikler = [threading.Thread(target=isleyici) for _ in range(8)]
    for t in iplikler:
        t.start()
    for t in iplikler:
        t.join()
    assert ihlal == [] and durum["alim"] >= 150
    assert _konumlar(posta, z["id"]) == ["gelen"] and posta.oku(posta.bul("ortak", z["id"])[1]) == z


def test_birakirken_alma_yarisinda_birak_hatasiz_ve_tek_alan(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    for _ in range(40):
        z = haber.dogrula(tam())
        alanlar, alindi, son = [], threading.Event(), time.monotonic() + 30

        def al(kimlik=z["id"], alanlar=alanlar, alindi=alindi, son=son):
            while not alindi.is_set() and time.monotonic() < son:
                if posta.tasi("ortak", kimlik, "gelen", "isleniyor"):
                    alanlar.append(1)
                    alindi.set()

        iplikler = [threading.Thread(target=al) for _ in range(4)]
        for t in iplikler:
            t.start()
        try:
            posta.birak("ortak", z)  # alıcı zarfı görünür görünmez kapar; geçici adın silinmesi bundan etkilenmez
        finally:
            for t in iplikler:
                t.join()
        assert alanlar == [1] and _konumlar(posta, z["id"]) == ["isleniyor"]
        assert _gecici_bos(posta)


def test_hard_link_yoksa_birak_yine_uzerine_yazmaz(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z = haber.dogrula(tam())

    def link_yok(*a, **kw):
        raise OSError(errno.EPERM, "hard link desteklenmiyor")

    monkeypatch.setattr(haber.os, "link", link_yok)
    yol = posta.birak("ortak", z)
    assert posta.oku(yol) == z and _gecici_bos(posta)
    monkeypatch.setattr(posta, "bul", lambda *a: None)  # ilk kontrol ile yazım arasına giren aynı kimlikli zarf
    with pytest.raises(haber.ZarfVar):
        posta.birak("ortak", haber.dogrula({**z, "govde": {"metin": "ikinci"}}))
    assert posta.oku(yol) == z and _gecici_bos(posta)


def _cift_gonderim_turu(posta, z, alan=0, donduren=0, yazan=8):
    """Aynı zarfı `yazan` iplik bırakır; `alan` iplik gelen -> isleniyor alır, `donduren` iplik gelen <-> isleniyor
    döndürür. (birak sonuçları, beklenmeyen hatalar)."""
    dur, sonuc, hatalar, bariyer = threading.Event(), [], [], threading.Barrier(yazan)

    def yaz(i):
        try:
            bariyer.wait(30)
            time.sleep(0.0005 * (i % 4))  # yeniden deneme: kopyaların bir kısmı biraz geriden gelir
            posta.birak("ortak", z)
            sonuc.append(True)
        except haber.ZarfVar:
            sonuc.append(False)
        except Exception as e:  # noqa: BLE001 - testte her hata toplanır
            hatalar.append(e)

    def al():
        while not dur.is_set():
            posta.tasi("ortak", z["id"], "gelen", "isleniyor")

    def dondur():
        while not dur.is_set():
            if not posta.tasi("ortak", z["id"], "isleniyor", "gelen"):
                posta.tasi("ortak", z["id"], "gelen", "isleniyor")

    hareket = [threading.Thread(target=hedef) for hedef in [al] * alan + [dondur] * donduren]
    yazanlar = [threading.Thread(target=yaz, args=(i,)) for i in range(yazan)]
    try:
        for t in hareket + yazanlar:
            t.start()
        for t in yazanlar:
            t.join(60)
        time.sleep(0.002)  # varsa ikinci kopya da dolaşıma girsin
    finally:
        dur.set()
        for t in hareket:
            t.join(60)
    assert not any(t.is_alive() for t in hareket + yazanlar)
    return sonuc, hatalar


def test_cift_gonderim_es_zamanli_almada_tam_bir_basari_ve_tek_durum(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    for _ in range(40):
        z = haber.dogrula(tam())
        sonuc, hatalar = _cift_gonderim_turu(posta, z, alan=4)
        # ilk kopya isleniyor/'a alınınca boşalan gelen/<id>'ye ikinci kopya bağlanmamalı
        assert hatalar == [] and len(sonuc) == 8 and sonuc.count(True) == 1
        assert _konumlar(posta, z["id"]) == ["isleniyor"]
    assert _gecici_bos(posta)


def test_cift_gonderim_geri_kuyruk_dongusunde_tam_bir_basari_ve_tek_durum(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    for _ in range(40):
        z = haber.dogrula(tam())
        sonuc, hatalar = _cift_gonderim_turu(posta, z, alan=2, donduren=4)
        # geri kuyruk, kilit altındaki taramayı atlatıp var olan zarfı gizlememeli
        assert hatalar == [] and len(sonuc) == 8 and sonuc.count(True) == 1
        assert len(_konumlar(posta, z["id"])) == 1
    assert _gecici_bos(posta)


def test_hard_link_yokken_es_zamanli_birak_tam_bir_basari(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    monkeypatch.setattr(haber.os, "link", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EPERM, "yok")))
    for _ in range(20):
        z = haber.dogrula(tam())
        sonuc, hatalar = _cift_gonderim_turu(posta, z, yazan=16)
        assert hatalar == [] and len(sonuc) == 16 and sonuc.count(True) == 1
        assert _konumlar(posta, z["id"]) == ["gelen"] and posta.oku(posta.bul("ortak", z["id"])[1]) == z
    assert _gecici_bos(posta)


def test_kilit_tutulurken_birak_sure_asiminda_hata_verir_zarf_yazilmaz(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z = haber.dogrula(tam())
    monkeypatch.setattr(haber, "KILIT_SURESI", 0.2)
    with haber._kutu_kilidi(posta.kutu("ortak", olustur_=True)):
        with pytest.raises(haber.HaberHatasi, match="kutu kilidi") as e:
            posta.birak("ortak", z)
        assert not isinstance(e.value, haber.Ret)  # "zarf zaten var" değil: gönderen yeniden deneyebilir
        assert posta.bul("ortak", z["id"]) is None and _gecici_bos(posta)
    assert posta.oku(posta.birak("ortak", z)) == z and _gecici_bos(posta)  # kilit bırakılınca yazılır


def test_kilit_tutulurken_tasi_ve_onayla_beklemez(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    (z1, _), (z2, _), (z3, _) = _ortak_zarf(posta), _ortak_zarf(posta), _ortak_zarf(posta)
    with haber._kutu_kilidi(posta.kutu("ortak")):
        t0 = time.monotonic()
        assert posta.tasi("ortak", z1["id"], "gelen", "isleniyor") is True
        assert posta.onayla("ortak", z2["id"]) == "gelen" and posta.onayla("ortak", z1["id"]) == "isleniyor"
        assert posta.bul("ortak", z1["id"])[0] == posta.bul("ortak", z2["id"])[0] == "islenen"
        assert posta.tasi("ortak", z3["id"], "gelen", "isleniyor") is True
        assert time.monotonic() - t0 < haber.KILIT_SURESI / 2  # ileri geçişler kilidi beklemez
        # geri kuyruk kilidi bekler ama alamazsa da taşır: işlenemeyen zarf isleniyor/'da kalmaz, hata çıkmaz
        monkeypatch.setattr(haber, "KILIT_SURESI", 0.2)
        assert posta.tasi("ortak", z3["id"], "isleniyor", "gelen") is True
        assert _konumlar(posta, z3["id"]) == ["gelen"]


def test_kilit_tutulurken_geri_kuyruk_kisa_bekler_ve_kilitsiz_tasir(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z, _ = _ortak_zarf(posta)
    assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is True
    assert haber.GERI_KILIT_SURESI < 1 < haber.KILIT_SURESI  # birak uzun bekler, geri kuyruk kısa
    with haber._kutu_kilidi(posta.kutu("ortak")):
        t0 = time.monotonic()
        assert posta.tasi("ortak", z["id"], "isleniyor", "gelen") is True
        gecen = time.monotonic() - t0
    assert haber.GERI_KILIT_SURESI * 0.8 <= gecen < 3  # kilidi kısa süre bekledi, KILIT_SURESI kadar değil
    assert _konumlar(posta, z["id"]) == ["gelen"]


KILIT_ISCI = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from nobet import haber
with haber._kutu_kilidi(haber.Posta(sys.argv[2]).kutu("ortak")):
    print("hazir", flush=True)
    time.sleep(120)
"""


def test_kilidi_tutan_surec_oldurulunce_birak_calisir(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("ortak", olustur_=True)
    z = haber.dogrula(tam())
    betik = tmp_path / "kilit_isci.py"
    betik.write_text(KILIT_ISCI, encoding="utf-8")
    src = str(Path(haber.__file__).resolve().parents[1])
    p = subprocess.Popen([sys.executable, "-B", str(betik), src, str(posta.kok)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    try:
        assert _satir(p) == "hazir"
        monkeypatch.setattr(haber, "KILIT_SURESI", 0.2)
        with pytest.raises(haber.HaberHatasi, match="kutu kilidi"):  # kilit başka süreçte
            posta.birak("ortak", z)
        assert posta.bul("ortak", z["id"]) is None
    finally:
        _kapat([p])
    monkeypatch.setattr(haber, "KILIT_SURESI", 10.0)
    assert posta.oku(posta.birak("ortak", z)) == z and _gecici_bos(posta)  # ölen sürecin kilidi kalmaz


def test_kilit_dosyasi_kutu_kokunde_ve_zarf_sayilmaz(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z, yol = _ortak_zarf(posta)
    kilit = posta.kutu("ortak") / haber.KILIT_ADI
    assert kilit.is_file() and not kilit.is_symlink() and kilit.stat().st_size == 0
    assert kilit.parent == yol.parent.parent and _gecici_bos(posta)  # durum dizinlerinin ve .gecici'nin dışında
    assert [(d, o) for d, _, o, _ in posta.liste("ortak", haber.DURUMLAR)] == [("gelen", z)]
    assert posta.kutular() == [(posta.kutu("ortak").name, "ortak",
                                {"gelen": 1, "isleniyor": 0, "islenen": 0, "reddedilen": 0})]


def test_kilit_duzenli_dosya_degilse_birak_hata_verir_tasi_calisir(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z, _ = _ortak_zarf(posta)
    kilit = posta.kutu("ortak") / haber.KILIT_ADI
    kilit.unlink()
    kilit.mkdir()
    yeni = haber.dogrula(tam())
    t0 = time.monotonic()
    with pytest.raises(haber.HaberHatasi, match="kilit düzenli dosya değil") as e:
        posta.birak("ortak", yeni)
    assert not isinstance(e.value, haber.Ret) and time.monotonic() - t0 < haber.KILIT_SURESI / 2  # yoklamadan
    assert posta.bul("ortak", yeni["id"]) is None and _gecici_bos(posta) and kilit.is_dir()
    # taşıma kilide bağlı değil: ileri de geri de çalışır, yeni hata yolu yok
    assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is True
    assert posta.tasi("ortak", z["id"], "isleniyor", "gelen") is True
    assert posta.onayla("ortak", z["id"]) == "gelen"


@pytest.mark.skipif(sys.platform == "win32", reason="sembolik bağ yetkisi gerekir")
def test_kilit_sembolik_bagsa_reddedilir_ve_hedefe_dokunulmaz(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    kilit = posta.kutu("ortak", olustur_=True) / haber.KILIT_ADI
    dis = tmp_path / "dis"
    for hedef_var in (True, False):  # var olan dosyaya bağ ve boşa bağ (açış hedefi oluşturmamalı)
        if hedef_var:
            dis.write_bytes(b"dokunma")
        else:
            dis.unlink()
        kilit.unlink(missing_ok=True)
        kilit.symlink_to(dis)
        z = haber.dogrula(tam())
        with pytest.raises(haber.HaberHatasi, match="kilit"):
            posta.birak("ortak", z)
        assert posta.bul("ortak", z["id"]) is None and _gecici_bos(posta)
        assert (dis.read_bytes() == b"dokunma") if hedef_var else not dis.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="açışta geçici paylaşım ihlali yalnız Windows'ta olur")
def test_kilit_dosyasi_acilirken_gecici_paylasim_ihlali_yoklanir(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z, yeni = haber.dogrula(tam()), haber.dogrula(tam())
    gercek, denemeler = os.open, []

    def ac(yol, *a, **kw):
        if os.path.basename(yol) == haber.KILIT_ADI:
            denemeler.append(yol)
            if len(denemeler) <= 3:
                raise PermissionError(errno.EACCES, "paylaşım ihlali", None, 32)
        return gercek(yol, *a, **kw)

    def hep_ihlal(yol, *a, **kw):
        if os.path.basename(yol) == haber.KILIT_ADI:
            raise PermissionError(errno.EACCES, "paylaşım ihlali", None, 32)
        return gercek(yol, *a, **kw)

    monkeypatch.setattr(haber.os, "open", ac)
    assert posta.oku(posta.birak("ortak", z)) == z and len(denemeler) == 4 and _gecici_bos(posta)
    monkeypatch.setattr(haber, "KILIT_SURESI", 0.2)
    monkeypatch.setattr(haber.os, "open", hep_ihlal)
    with pytest.raises(haber.HaberHatasi, match="kutu kilidi"):  # ihlal sürerse süre sonunda hata
        posta.birak("ortak", yeni)
    assert posta.bul("ortak", yeni["id"]) is None and _gecici_bos(posta)


@pytest.mark.skipif(sys.platform != "win32", reason="winerror yalnız Windows'ta vardır")
def test_kilit_dosyasi_erisim_engelliyse_yoklamadan_hata_verir(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z, _ = _ortak_zarf(posta)
    yeni, gercek, denemeler = haber.dogrula(tam()), os.open, []

    def engelli(yol, *a, **kw):
        if os.path.basename(yol) == haber.KILIT_ADI:
            denemeler.append(yol)
            raise PermissionError(errno.EACCES, "erişim engellendi", None, 5)
        return gercek(yol, *a, **kw)

    monkeypatch.setattr(haber.os, "open", engelli)
    t0 = time.monotonic()
    with pytest.raises(haber.HaberHatasi, match="kutu kilidi açılamadı") as e:
        posta.birak("ortak", yeni)
    assert not isinstance(e.value, haber.Ret) and len(denemeler) == 1  # paylaşım ihlali değil: yeniden denenmez
    assert time.monotonic() - t0 < haber.KILIT_SURESI / 2
    assert posta.bul("ortak", yeni["id"]) is None and _gecici_bos(posta)
    assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is True  # taşıma kilide bağlı değil
    assert posta.tasi("ortak", z["id"], "isleniyor", "gelen") is True


@pytest.mark.skipif(sys.platform != "win32", reason="POSIX'te üzerine yazmama ön kontrole dayanır (rename hedefi ezer)")
def test_kontrol_eskise_bile_yeniden_adlandirma_uzerine_yazmaz(tmp_path, monkeypatch):
    posta = haber.Posta(tmp_path / "p")
    z, yol = _ortak_zarf(posta)
    rakip = yol.parent.parent / "isleniyor" / yol.name
    rakip.write_bytes(b"rakip")
    with monkeypatch.context() as m:
        m.setattr(haber.os.path, "lexists", lambda yol: False)  # kontrolden hemen sonra gelen rakip
        m.setattr(haber.os, "link", lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EPERM, "yok")))
        assert posta.tasi("ortak", z["id"], "gelen", "isleniyor") is False
        with pytest.raises(haber.ZarfVar):
            posta.birak("ortak", haber.dogrula({**z, "govde": {"metin": "ikinci"}}))
    assert rakip.read_bytes() == b"rakip" and posta.oku(yol) == z and _gecici_bos(posta)


@pytest.mark.skipif(sys.platform != "win32", reason="eşsiz vekilli ad ve UTF-16 kodlaması yalnız Windows dalında")
def test_adlandir_essiz_vekilli_yolu_tasir(tmp_path):
    dizin = tmp_path / "d\udc80"  # eşsiz vekil: UTF-16'ya yalnız surrogatepass ile kodlanır
    try:
        dizin.mkdir()
        (dizin / "sonda").write_bytes(b"")
    except OSError:
        pytest.skip("dosya sistemi eşsiz vekilli adı kabul etmiyor")
    kaynak, hedef = dizin / "k.json", dizin / "h\udfff.json"
    kaynak.write_bytes(b"zarf")
    haber._adlandir(kaynak, hedef)
    assert not os.path.lexists(kaynak) and hedef.read_bytes() == b"zarf"
    kaynak.write_bytes(b"ikinci")
    with pytest.raises(FileExistsError):  # vekilli hedefte de üzerine yazma yok
        haber._adlandir(kaynak, hedef)
    assert hedef.read_bytes() == b"zarf" and kaynak.read_bytes() == b"ikinci"


@pytest.mark.skipif(sys.platform != "win32", reason="silme reddi yalnız Windows'ta paylaşım çakışmasıdır")
def test_gecici_dosya_silmesi_kisa_sureli_retten_sonra_yeniden_dener(tmp_path, monkeypatch):
    dosya = tmp_path / "z.tmp"
    dosya.write_bytes(b"x")
    gercek, denemeler = os.unlink, []

    def unlink(yol):
        denemeler.append(yol)
        if len(denemeler) < 3:
            raise PermissionError(errno.EACCES, "başka yerde açık")
        gercek(yol)

    monkeypatch.setattr(haber.os, "unlink", unlink)
    haber._sil(dosya)
    haber._sil(dosya)  # yoksa sessiz
    monkeypatch.undo()
    assert len(denemeler) == 4 and not dosya.exists()


@pytest.mark.parametrize("ad", ["../../etc", "..", ".", "CON", "nul", "a/b\\c:d*?", "çok uzun " * 20,
                                "kötü\u202ead", "x\x00y"])
def test_kutu_adi_guvenli_ve_windows_uyumlu(tmp_path, ad):
    k = haber.kutu_adi(ad)
    assert re.fullmatch(r"p-[a-z0-9_-]+-[0-9a-f]{12}", k) and len(k) <= 60
    assert k.split(".")[0].upper() not in {"CON", "PRN", "AUX", "NUL", "COM1", "LPT1"}
    posta = haber.Posta(tmp_path / "p")
    assert posta.kutu(ad, olustur_=True).parent == tmp_path / "p" / "kutular"
    assert haber.kutu_adi(ad) != haber.kutu_adi(ad + "x")


def test_kimlik_ile_yol_kurulamaz(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    for kotu in ("../../x", "..", "a" * 31 + "/", "A" * 32):
        with pytest.raises(haber.ZarfHatasi):
            posta.bul("a-yazar", kotu)


def test_kutuda_bozuk_ve_sahte_dosya(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    z = haber.dogrula(tam())
    posta.birak("a-yazar", z)
    gelen = posta.kutu("a-yazar") / "gelen"
    baska = haber.dogrula(tam())
    (gelen / f"{'b' * 32}.json").write_bytes(haber.serilestir(baska))  # ad ile kimlik farklı
    (gelen / f"{'c' * 32}.json").write_text("{bozuk", encoding="utf-8")
    (gelen / "notlar.txt").write_text("x", encoding="utf-8")
    satirlar = posta.liste("a-yazar")
    gecerli = [s for s in satirlar if s[2] is not None]
    assert [s[2]["id"] for s in gecerli] == [z["id"]]
    assert len(satirlar) == 4


@pytest.mark.skipif(sys.platform == "win32", reason="sembolik bağ yetkisi gerekir")
def test_sembolik_bag_okunmaz_ve_kutu_bagi_reddedilir(tmp_path):
    posta = haber.Posta(tmp_path / "p")
    posta.kutu("a-yazar", olustur_=True)
    gizli = tmp_path / "gizli.json"
    z = haber.dogrula(tam())
    gizli.write_bytes(haber.serilestir(z))
    os.symlink(gizli, posta.kutu("a-yazar") / "gelen" / f"{z['id']}.json")
    [(_, _, zarf, hata)] = posta.liste("a-yazar")
    assert zarf is None and "düzenli dosya değil" in hata
    os.symlink(tmp_path, tmp_path / "p" / "kutular" / haber.kutu_adi("b-inceler"))
    with pytest.raises(haber.HaberHatasi):
        posta.kutu("b-inceler", olustur_=True)


# --- yönlendirici ---------------------------------------------------------------------------

def test_yazici_rolle_adreslenir_ve_ilk_cli_yazici_secilir(ortam):
    h, z = haber.yonlendir(haber.dogrula(tam()), sag())
    assert (h.profil, h.rol, h.saglayici.ad) == ("a-yazar", "yazici", "sag-a")
    assert z["alici"] == {"profil": "a-yazar", "rol": "yazici"}


def test_reviewer_baska_saglayicidan_secilir(ortam):
    z = haber.dogrula(tam(alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar"))
    h, _ = haber.yonlendir(z, sag())
    assert (h.profil, h.saglayici.ad, h.ayni_saglayici) == ("b-inceler", "sag-b", False)


def test_zarf_ayni_saglayicidan_kolay_reviewer_secemez(ortam):
    z = haber.dogrula(tam(alici={"profil": "a-inceler", "rol": "reviewer"}, yazici="a-yazar"))
    with pytest.raises(haber.YonlendirmeHatasi, match="reviewer olamaz"):
        haber.yonlendir(z, sag())
    z = haber.dogrula(tam(alici={"profil": "a-yazar", "rol": "reviewer"}, yazici="a-yazar"))
    with pytest.raises(haber.YonlendirmeHatasi):
        haber.yonlendir(z, sag())


def test_tek_saglayicida_ayni_saglayici_reviewer_ve_capraz_zorunlu():
    s = ayar.saglayicilari_ayikla({"saglayici": [
        {"ad": "tek", "tur": "cli", "komut": "x {istem}", "modeller": ["m-1", "m-2"]}]})
    z = haber.dogrula(tam(alici={"profil": None, "rol": "reviewer"}, yazici="m-1"))
    h, _ = haber.yonlendir(z, s)
    assert (h.profil, h.ayni_saglayici) == ("m-2", True)
    with pytest.raises(haber.YonlendirmeHatasi, match="uygun profil yok"):
        haber.yonlendir(z, s, capraz_zorunlu=True)


def test_kotasi_biten_saglayici_secilmez(ortam):
    z = haber.dogrula(tam(alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar"))
    h, _ = haber.yonlendir(z, sag(), haric=frozenset({"sag-b"}))
    assert h.profil == "c-inceler"
    h, _ = haber.yonlendir(z, sag(), haric=frozenset({"sag-b", "sag-c"}))
    assert (h.profil, h.ayni_saglayici) == ("a-inceler", True)
    with pytest.raises(haber.YonlendirmeHatasi):
        haber.yonlendir(haber.dogrula(tam()), sag(), haric=frozenset({"sag-a"}))


def test_api_saglayici_yazici_olamaz_bilinmeyen_profil_ve_sahte_gonderen():
    s = ayar.saglayicilari_ayikla({"saglayici": [
        {"ad": "uzak", "tur": "api", "taban_url": "https://ornek.example/v1", "modeller": ["u-1"]},
        {"ad": "yerel", "tur": "cli", "komut": "x", "modeller": ["y-1"], "roller": ["reviewer"]}]})
    for alici in ({"profil": "u-1", "rol": "yazici"}, {"profil": "hayali", "rol": "yazici"},
                  {"profil": None, "rol": "yazici"}):
        with pytest.raises(haber.YonlendirmeHatasi):
            haber.yonlendir(haber.dogrula(tam(alici=alici)), s)
    sahte = tam(gonderen={"profil": "y-1", "rol": "yazici"}, alici={"profil": "yonetici", "rol": "yonetici"})
    with pytest.raises(haber.YonlendirmeHatasi, match="yazici rolü yok"):
        haber.yonlendir(haber.dogrula(sahte), s)
    h, z = haber.yonlendir(haber.dogrula(tam(gonderen={"profil": "y-1", "rol": "reviewer"},
                                              alici={"profil": None, "rol": "yonetici"})), s)
    assert (h.profil, h.saglayici, z["alici"]["profil"]) == ("yonetici", None, "yonetici")


def test_haber_ayari_dogrulanir(tmp_path):
    f = tmp_path / "a.toml"
    for metin, hata in (("[haber]\nbilinmeyen = 1\n", "bilinmeyen haber"),
                        ("[haber]\ndevir = true\n", "devir"),
                        ("[haber]\ndevir = 9\n", "devir"),
                        ("[haber]\ncapraz_zorunlu = \"evet\"\n", "capraz_zorunlu")):
        f.write_text(metin, encoding="utf-8")
        with pytest.raises(ValueError, match=hata):
            ayar.toml_oku(f)
    f.write_text("[haber]\ncapraz_zorunlu = true\ndevir = 0\n", encoding="utf-8")
    assert haber.ayar_ayikla(ayar.toml_oku(f)["haber"]) == haber.HaberAyari(True, 0)


# --- adaptör ve isle ------------------------------------------------------------------------

def test_gorev_gonder_isle_cevap_yoneticiye(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_" + "q1W2e3R4" * 5)
    monkeypatch.setenv("OZEL_SECRET", "gizli-deger-123456")
    monkeypatch.setenv("SAHTE_ORTAM", str(tmp / "ortam.json"))
    monkeypatch.setenv("SAHTE_MOD", "sir")
    zarf = taslak(govde={"metin": "src'yi düzelt; anahtar gizli-deger-123456"})
    kod, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, zarf))
    assert kod == 0 and veri["profil"] == "a-yazar" and veri["saglayici"] == "sag-a"
    disk = Path(veri["dosya"]).read_text(encoding="utf-8")
    assert "gizli-deger-123456" not in disk and "[gizli]" in disk  # diske maskeli yazılır

    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 0, veri
    assert veri["sonuc"] == "sonuc" and veri["cevap_kutu"] == "yonetici"
    ortam_ = json.loads((tmp / "ortam.json").read_text(encoding="utf-8"))
    assert "GITHUB_TOKEN" not in ortam_ and "OZEL_SECRET" not in ortam_
    posta = haber.Posta()
    assert posta.bul("a-yazar", veri["id"])[0] == "islenen"
    [(_, _, cevap, _)] = posta.liste("yonetici")
    assert cevap["tur"] == "sonuc" and cevap["ebeveyn"] == veri["id"]
    assert cevap["gonderen"] == {"profil": "a-yazar", "rol": "yazici"}
    assert cevap["govde"]["cikis"] == 0
    assert "cevap a-yazar yazici" in cevap["govde"]["metin"] and "sk-A1b2" not in cevap["govde"]["metin"]
    gunluk = (posta.kutu("a-yazar") / "gunluk" / f"{veri['id']}-1.log").read_text(encoding="utf-8")
    assert "sk-Z9y8" not in gunluk and "[gizli]" in gunluk and "saglayici: sag-a" in gunluk
    for kok_, dizinler, dosyalar in os.walk(tmp / "posta"):
        for ad in dizinler + dosyalar:
            assert GUVENLI_AD.fullmatch(ad), ad  # Windows'ta geçerli adlar


def test_reviewer_kota_devri_baska_saglayiciya(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("SAHTE_KOTA", "b-inceler")
    monkeypatch.setenv("SAHTE_IZ", str(tmp / "iz.txt"))
    z = taslak(alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar", govde={"metin": "farkı incele"})
    kod, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, z))
    assert kod == 0 and veri["profil"] == "b-inceler"
    kod, veri, _ = cli(capsys, "isle", "b-inceler", "--dizin", str(calisma))
    assert kod == 0, veri
    assert [d["saglayici"] for d in veri["devir"]] == ["sag-b", "sag-c"]
    assert (tmp / "iz.txt").read_text(encoding="utf-8").split("\n")[:2] == ["reviewer b-inceler",
                                                                            "reviewer c-inceler"]
    [(_, _, cevap, _)] = haber.Posta().liste("yonetici")
    assert cevap["gonderen"]["profil"] == "c-inceler" and cevap["govde"]["devir"][0]["profil"] == "b-inceler"


def test_kota_devir_kapaliysa_kota_cevabi_ve_cikis_1(ortam, capsys, monkeypatch):
    tmp, ayar_f, calisma = ortam
    ayar_f.write_text(ayar_f.read_text(encoding="utf-8") + "\n[haber]\ndevir = 0\n", encoding="utf-8")
    monkeypatch.setenv("SAHTE_KOTA", "a-yazar")
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak()))[0] == 0
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 1 and veri["sonuc"] == "kota" and veri["devir"] == []
    [(_, _, cevap, _)] = haber.Posta().liste("yonetici")
    assert cevap["tur"] == "kota" and "rate limit" in cevap["govde"]["metin"]


def test_basarili_cevapta_kota_kelimesi_kota_sayilmaz(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("SAHTE_MOD", "konu")
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak()))[0] == 0
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 0 and veri["sonuc"] == "sonuc" and veri["devir"] == []


def test_en_uzun_cevap_zarfa_sigar():
    """Kesilmiş en uzun cevap (4 baytlık karakterler) yine geçerli zarftır; işlenen zarf kuyrukta takılmaz."""
    metin = haber.temizle("\U0001F600" * (haber.METIN_SINIRI * 2))
    haber.olustur(is_id="is-1", tur="sonuc", gonderen={"profil": "a-yazar", "rol": "yazici"},
                  alici={"profil": "yonetici", "rol": "yonetici"}, metin=metin, govde={"cikis": 0})


def test_ajan_hatasi_hata_cevabi(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("SAHTE_MOD", "hata")
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak()))[0] == 0
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 1 and veri["sonuc"] == "hata" and veri["cikis"] == 5


def test_terminal_kacislari_cevaptan_atilir(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("SAHTE_MOD", "ansi")
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak()))[0] == 0
    assert cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))[0] == 0
    [(_, _, cevap, _)] = haber.Posta().liste("yonetici")
    assert "kirmizi" in cevap["govde"]["metin"] and "\x1b" not in cevap["govde"]["metin"]
    assert "\x07" not in cevap["govde"]["metin"]


def test_ek_calisma_dizini_disinda_ya_da_hash_tutmazsa_ajan_calismaz(ortam, capsys, monkeypatch):
    tmp, _, calisma = ortam
    monkeypatch.setenv("SAHTE_IZ", str(tmp / "iz.txt"))
    (calisma / "fark.txt").write_text("fark\n", encoding="utf-8")
    dogru = haber._sha256(calisma / "fark.txt")
    for ekler in ([{"yol": "fark.txt", "sha256": "0" * 64}], [{"yol": "yok.txt", "sha256": dogru}]):
        assert cli(capsys, "gonder", gonder_dosya(tmp, taslak(ekler=ekler)))[0] == 0
        kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
        assert kod == 1 and veri["sonuc"] == "hata"
    assert not (tmp / "iz.txt").exists()
    if sys.platform != "win32":
        os.symlink(tmp / "ayar.toml", calisma / "bag.txt")
        z = taslak(ekler=[{"yol": "bag.txt", "sha256": haber._sha256(tmp / "ayar.toml")}])
        assert cli(capsys, "gonder", gonder_dosya(tmp, z))[0] == 0
        kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
        assert kod == 1 and not (tmp / "iz.txt").exists()
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak(ekler=[{"yol": "fark.txt", "sha256": dogru}])))[0] == 0
    assert cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))[0] == 0
    assert (tmp / "iz.txt").read_text(encoding="utf-8").strip() == "yazici a-yazar"


def test_ajan_ciktisindaki_zarf_baska_profile_cevap_yollar(ortam, capsys, monkeypatch):
    """Reviewer'ın yazıcıya sorusu: gönderen ayar'da doğrulanır, cevap reviewer'a yazici alanıyla döner."""
    calisma = ortam[2]
    z = taslak(tur="soru", gonderen={"profil": "b-inceler", "rol": "reviewer"},
               alici={"profil": "a-yazar", "rol": "yazici"}, govde={"metin": "neden böyle?"})
    kod, veri, _ = cli(capsys, "gonder", "-", stdin=json.dumps(z).encode("utf-8"), monkeypatch=monkeypatch)
    assert kod == 0 and veri["profil"] == "a-yazar"
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 0 and veri["cevap_kutu"] == "b-inceler"
    [(_, _, cevap, _)] = haber.Posta().liste("b-inceler")
    assert cevap["yazici"] == "a-yazar" and cevap["alici"] == {"profil": "b-inceler", "rol": "reviewer"}


def test_isle_bos_kutu_ve_bilgi_zarfi_islenmez(ortam, capsys):
    tmp, _, calisma = ortam
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))
    assert kod == 0 and veri["sonuc"] == "bos"
    z = taslak(tur="sonuc", alici={"profil": "a-yazar", "rol": "yazici"})
    kod, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, z))
    assert kod == 0
    assert cli(capsys, "isle", "a-yazar", "--dizin", str(calisma))[1]["sonuc"] == "bos"
    kod, _, err = cli(capsys, "isle", "a-yazar", "--dizin", str(calisma), "--id", veri["id"])
    assert kod == 1 and "işlenmez" in err
    kod, son, _ = cli(capsys, "onayla", "a-yazar", veri["id"])
    assert kod == 0 and son["durum"] == "islenen"


def test_isle_yonlenmeyen_zarfi_reddeder(ortam, capsys):
    """Kutuya elle konmuş, artık o profile yönlenmeyen zarf ajan çalışmadan reddedilir."""
    calisma = ortam[2]
    posta = haber.Posta()
    z = haber.dogrula(tam(alici={"profil": "a-inceler", "rol": "reviewer"}, yazici="a-yazar"))
    posta.birak("a-inceler", z)
    kod, veri, _ = cli(capsys, "isle", "a-inceler", "--dizin", str(calisma))
    assert kod == 1 and veri["sonuc"] == "reddedildi"
    assert posta.bul("a-inceler", z["id"])[0] == "reddedilen"


# --- komut satırı ---------------------------------------------------------------------------

def test_cli_cikis_kodlari(ortam, capsys):
    tmp, ayar_f, _ = ortam
    kod, veri, err = cli(capsys, "dogrula", gonder_dosya(tmp, taslak(tur="komut")))
    assert kod == 1 and veri["sonuc"] == "ret" and "tur" in err
    kod, veri, _ = cli(capsys, "dogrula", gonder_dosya(tmp, taslak()))
    assert kod == 0 and veri["profil"] == "a-yazar" and "dosya" not in veri
    assert haber.Posta().kutular() == []  # dogrula yazmaz
    assert cli(capsys, "gonder", str(tmp / "yok.json"))[0] == 2
    assert cli(capsys, "liste", "a-yazar")[0:2] == (0, [])
    assert cli(capsys, "onayla", "a-yazar", "f" * 32)[0] == 1
    assert cli(capsys, "oku", "a-yazar", "../../ayar")[0] == 1
    assert cli(capsys, "isle", "yonetici", "--dizin", str(tmp))[0] == 1
    _, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, taslak()))
    assert cli(capsys, "isle", "a-yazar", "--dizin", str(tmp / "yok"))[0] == 2
    assert haber.Posta().bul("a-yazar", veri["id"])[0] == "gelen"  # denetlenemedi: kuyruğa geri
    with pytest.raises(SystemExit) as e:
        haber.main([])
    assert e.value.code == 2
    with pytest.raises(SystemExit) as e:
        haber.main(["isle", "a-yazar"])  # --dizin ya da --serit zorunlu
    assert e.value.code == 2
    ayar_f.write_text(ayar_f.read_text(encoding="utf-8") + "\n[haber]\nbilinmeyen = 1\n", encoding="utf-8")
    assert cli(capsys, "dogrula", gonder_dosya(tmp, taslak()))[0] == 2


def test_cli_oku_liste_kutular_sema(ortam, capsys):
    tmp, _, _ = ortam
    _, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, taslak()))
    kod, oku, _ = cli(capsys, "oku", "a-yazar", veri["id"])
    assert kod == 0 and oku["durum"] == "gelen" and oku["zarf"]["id"] == veri["id"]
    kod, liste, _ = cli(capsys, "liste", "a-yazar")
    assert kod == 0 and [x["id"] for x in liste] == [veri["id"]]
    kod, kutular, _ = cli(capsys, "kutular")
    assert kod == 0 and kutular[0]["profil"] == "a-yazar" and kutular[0]["gelen"] == 1
    assert haber.main(["sema"]) == 0
    assert json.loads(capsys.readouterr().out)["title"] == "nobet-haber zarfı"
    assert haber.main(["liste", "a-yazar"]) == 0
    assert veri["id"] in capsys.readouterr().out


def test_konsol_betigi_alt_surecte(ortam):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        filter(None, [str(Path(__file__).resolve().parents[1] / "src"), os.environ.get("PYTHONPATH")])))
    r = subprocess.run([sys.executable, "-m", "nobet.haber", "--json", "dogrula", "-"], input=json.dumps(taslak()),
                       capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["profil"] == "a-yazar"


# --- nobet-akis şeridiyle (isteğe bağlı) ----------------------------------------------------

def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def serit(ortam, monkeypatch):
    tmp = ortam[0]
    for ad, deger in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                      ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.com"),
                      ("GIT_CONFIG_GLOBAL", os.devnull), ("GIT_CONFIG_NOSYSTEM", "1")):
        monkeypatch.setenv(ad, deger)
    monkeypatch.setenv("NOBET_AKIS_DIZIN", str(tmp / "akis"))
    repo = tmp / "proje"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "core.autocrlf", "false")
    (repo / "src" / "a.py").write_text("eski\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ilk")
    assert akis.main(["ac", str(repo), "s1", "--sahiplik", "src/**", "--bitti", "true"]) == 0
    d = tmp / "akis" / "isler" / "s1"
    return d, Path((d / "worktree").read_text(encoding="utf-8").strip())


def test_serit_reviewer_agaci_degistirirse_cevap_sayilmaz(ortam, serit, capsys, monkeypatch):
    tmp = ortam[0]
    wt = serit[1]
    capsys.readouterr()
    monkeypatch.setenv("SAHTE_MOD", "agac")
    z = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    assert cli(capsys, "gonder", gonder_dosya(tmp, z))[0] == 0
    kod, veri, _ = cli(capsys, "isle", "b-inceler", "--serit", "s1")
    assert kod == 1 and veri["sonuc"] == "hata" and any("worktree" in i for i in veri["ihlal"])
    assert (wt / "src" / "a.py").read_text() == "reviewer yazdi\n"  # geri alınmaz, bildirilir


def test_serit_reviewer_onceki_ozet_hatasinda_baslamaz(ortam, serit, capsys, monkeypatch):
    sahte_sir = "yalniz-test-degeri"
    monkeypatch.setenv("NOBET_TEST_SECRET", sahte_sir)

    def ozet_hatasi(_):
        raise akis.AkisHatasi(f"git status başarısız: {sahte_sir}")

    def ajan_kos(*args):
        pytest.fail("İlk ölçüm başarısızken reviewer çalıştırıldı")

    monkeypatch.setattr(akis, "_agac_ozeti", ozet_hatasi)
    monkeypatch.setattr(haber, "adaptor_kos", ajan_kos)
    capsys.readouterr()
    zarf = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    kod, giden, _ = cli(capsys, "gonder", gonder_dosya(ortam[0], zarf))
    assert kod == 0
    kod, veri, hata = cli(capsys, "isle", "b-inceler", "--serit", "s1")
    assert kod == 2 and veri is None
    assert "ajan çalıştırılmadı: git status başarısız: [gizli]" in hata and sahte_sir not in hata
    posta = haber.Posta()
    assert posta.bul("b-inceler", giden["id"])[0] == "gelen"


@pytest.mark.parametrize("ajan_kodu", [0, 7], ids=["basarili", "kota"])
@pytest.mark.parametrize("hata_turu", [akis.AkisHatasi, OSError], ids=["akis-hatasi", "oserror"])
def test_serit_reviewer_sonraki_ozet_hatasinda_gunluk_ve_cevap_yazilir(
    ortam, serit, capsys, monkeypatch, ajan_kodu, hata_turu,
):
    sahte_sir = "test-" + os.urandom(5).hex()
    bolunmus_sir = f"{sahte_sir[:7]}\x1b[31m{sahte_sir[7:]}"
    monkeypatch.setenv("NOBET_TEST_SECRET", sahte_sir)

    def git_hatasi(*args):
        assert args[1] == "status"
        raise hata_turu(f"git status başarısız: {bolunmus_sir}")

    def ajan_kos(*args):
        monkeypatch.setattr(akis, "_git", git_hatasi)
        return haber.Yanit(ajan_kodu, "reviewer cevabı", "reviewer günlüğü", ajan_kodu != 0)

    monkeypatch.setattr(haber, "adaptor_kos", ajan_kos)
    capsys.readouterr()
    zarf = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    assert cli(capsys, "gonder", gonder_dosya(ortam[0], zarf))[0] == 0
    kod, veri, hata = cli(capsys, "isle", "b-inceler", "--serit", "s1")
    on_ek = "ağaç özeti alınamadı: " if hata_turu is OSError else ""
    denetlenemedi = f"review denetlenemedi: {on_ek}git status başarısız: [gizli]"
    assert not hata
    assert kod == 2 and veri["sonuc"] == "hata" and veri["cikis"] == ajan_kodu
    assert veri["ihlal"] == [] and veri["devir"] == [] and veri["denetlenemedi"] == denetlenemedi
    assert sahte_sir not in json.dumps(veri, ensure_ascii=False)
    posta = haber.Posta()
    assert posta.bul("b-inceler", veri["id"])[0] == "islenen"
    _, yol = posta.bul("yonetici", veri["cevap_id"])
    cevap = posta.oku(yol)
    assert cevap["tur"] == "hata" and cevap["govde"]["cikis"] == ajan_kodu
    assert cevap["govde"]["metin"] == denetlenemedi
    gunluk = (posta.kutu("b-inceler") / "gunluk" / f"{veri['id']}-1.log").read_text(encoding="utf-8")
    assert f"cikis: {ajan_kodu}" in gunluk and "reviewer günlüğü" in gunluk
    assert denetlenemedi in gunluk and sahte_sir not in gunluk


def test_serit_reviewer_devir_on_olcum_hatasinda_ilk_ajan_tekrarlanmaz(ortam, serit, capsys, monkeypatch):
    sahte_sir = "test-" + os.urandom(5).hex()
    bolunmus_sir = f"{sahte_sir[:7]}\x1b[31m{sahte_sir[7:]}"
    monkeypatch.setenv("NOBET_TEST_SECRET", sahte_sir)
    capsys.readouterr()
    zarf = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    kod, giden, _ = cli(capsys, "gonder", gonder_dosya(ortam[0], zarf))
    assert kod == 0
    posta = haber.Posta()
    gunlukler = posta.kutu("b-inceler") / "gunluk"
    gunluk = gunlukler / f"{giden['id']}-1.log"
    ilk_kayit = None
    olcum_sayisi = 0
    agac_ozeti = akis._agac_ozeti
    cagrilar = []

    def olc(worktree):
        nonlocal olcum_sayisi, ilk_kayit
        olcum_sayisi += 1
        if olcum_sayisi == 3:
            ilk_kayit = gunluk.read_bytes()
            raise akis.AkisHatasi(f"git status başarısız: {bolunmus_sir}")
        return agac_ozeti(worktree)

    def ajan_kos(hedef, *args):
        cagrilar.append(hedef.profil)
        return haber.Yanit(7, "rate limit", "ilk reviewer günlüğü", True)

    monkeypatch.setattr(akis, "_agac_ozeti", olc)
    monkeypatch.setattr(haber, "adaptor_kos", ajan_kos)
    assert haber.main(["isle", "b-inceler", "--serit", "s1"]) == 2
    cikti = capsys.readouterr()
    denetlenemedi = "review denetlenemedi; ajan çalıştırılmadı: git status başarısız: [gizli] (devir hedefi: c-inceler)"
    assert not cikti.err and denetlenemedi in cikti.out and sahte_sir not in cikti.out
    assert posta.bul("b-inceler", giden["id"])[0] == "islenen"
    (_, _, cevap, _), = posta.liste("yonetici")
    assert cevap["tur"] == "hata" and cevap["ebeveyn"] == giden["id"]
    assert cevap["gonderen"]["profil"] == "b-inceler" and cevap["govde"]["cikis"] == 7
    assert cevap["govde"]["metin"] == denetlenemedi
    assert [hedef["profil"] for hedef in cevap["govde"]["devir"]] == ["b-inceler", "c-inceler"]
    assert cli(capsys, "isle", "b-inceler", "--serit", "s1")[1]["sonuc"] == "bos"
    assert cagrilar == ["b-inceler"] and olcum_sayisi == 3
    assert gunluk.read_bytes() == ilk_kayit
    assert "ilk reviewer günlüğü" in gunluk.read_text(encoding="utf-8")
    assert list(gunlukler.glob("*.log")) == [gunluk]


@pytest.mark.parametrize("devirde", [False, True], ids=["ilk", "devir"])
def test_serit_muhur_alinamazsa_tamamlanan_ajan_tekrarlanmaz(ortam, serit, capsys, monkeypatch, devirde):
    cagrilar = []
    muhur_al = akis.muhur_al

    def muhur(*args):
        if not devirde or cagrilar:
            raise PermissionError("mühür okunamadı")
        return muhur_al(*args)

    def ajan_kos(hedef, *args):
        cagrilar.append(hedef.profil)
        return haber.Yanit(7, "rate limit", "ilk reviewer günlüğü", True)

    monkeypatch.setattr(akis, "muhur_al", muhur)
    monkeypatch.setattr(haber, "adaptor_kos", ajan_kos)
    capsys.readouterr()
    zarf = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    kod, giden, _ = cli(capsys, "gonder", gonder_dosya(ortam[0], zarf))
    assert kod == 0
    kod, veri, hata = cli(capsys, "isle", "b-inceler", "--serit", "s1")
    assert kod == 2
    posta = haber.Posta()
    assert posta.bul("b-inceler", giden["id"])[0] == ("islenen" if devirde else "gelen")
    if devirde:
        assert cagrilar == ["b-inceler"] and not hata
        assert veri["cikis"] == 7 and veri["ihlal"] == []
        assert "mühür alınamadı" in veri["denetlenemedi"] and "c-inceler" in veri["denetlenemedi"]
        gunluk = posta.kutu("b-inceler") / "gunluk" / f"{giden['id']}-1.log"
        assert "ilk reviewer günlüğü" in gunluk.read_text(encoding="utf-8")
        assert cli(capsys, "isle", "b-inceler", "--serit", "s1")[1]["sonuc"] == "bos"
    else:
        assert cagrilar == [] and veri is None and "mühür alınamadı" in hata


@pytest.mark.parametrize("agac_degissin", [False, True], ids=["kapi", "agac-ihlali"])
def test_serit_muhur_dogrulanamazsa_ajan_gunlugu_korunur(ortam, serit, capsys, monkeypatch, agac_degissin):
    d, wt = serit
    kaynak = wt / "src" / "a.py"
    kaynak.write_text("aday değişikliği\n", encoding="utf-8", newline="\n")
    if not agac_degissin:
        rapor = ortam[0] / "rapor.md"
        rapor.write_text("bitti: KARŞILANDI | kanıt: `true` → çıkış 0\n", encoding="utf-8", newline="\n")
        monkeypatch.setattr(akis, "calistir", lambda *args: (0, b""))
        assert akis.denetle("s1", rapor, dongu_kapisi=False) == 0
        assert akis.bitti.bitti_gecerli(d, wt)

    def muhur_hatasi(_):
        raise PermissionError("mühür okunamadı")

    def ajan_kos(*args):
        if agac_degissin:
            kaynak.write_text("reviewer değişikliği\n", encoding="utf-8", newline="\n")
        return haber.Yanit(7, "cevap", "ajan günlüğü", True)

    monkeypatch.setattr(akis, "muhur_dogrula", muhur_hatasi)
    monkeypatch.setattr(haber, "adaptor_kos", ajan_kos)
    capsys.readouterr()
    zarf = taslak(is_id="s1", alici={"profil": None, "rol": "reviewer"}, yazici="a-yazar")
    assert cli(capsys, "gonder", gonder_dosya(ortam[0], zarf))[0] == 0
    kod, veri, hata = cli(capsys, "isle", "b-inceler", "--serit", "s1")
    assert kod == 2 and not hata and veri["sonuc"] == "hata" and veri["cikis"] == 7
    beklenen_ihlal = ["reviewer worktree'yi değiştirdi (geri alınmadı)"] if agac_degissin else []
    assert veri["ihlal"] == beklenen_ihlal
    assert veri["devir"] == [] and "mühür doğrulanamadı" in veri["denetlenemedi"]
    posta = haber.Posta()
    assert posta.bul("b-inceler", veri["id"])[0] == "islenen"
    _, yol = posta.bul("yonetici", veri["cevap_id"])
    govde = posta.oku(yol)["govde"]
    assert govde["cikis"] == 7 and veri["denetlenemedi"] in govde["metin"]
    assert all(ihlal in govde["metin"] for ihlal in beklenen_ihlal)
    gunluk = (posta.kutu("b-inceler") / "gunluk" / f"{veri['id']}-1.log").read_text(encoding="utf-8")
    assert "ajan günlüğü" in gunluk and veri["denetlenemedi"] in gunluk
    kayit = (d / akis.KORUMA).read_text(encoding="utf-8").splitlines()
    assert [satir.split("\t", 1)[1] for satir in kayit] == ["haber-reviewer\tmühür denetlenemedi"]
    if not agac_degissin:
        assert akis.bitti.bitti_gecerli(d, wt)
        assert akis.kaydet("s1", "aday") == 1
        assert "koruma ihlali kayıtlı" in capsys.readouterr().out
        assert akis.denetle("s1", rapor, dongu_kapisi=False) == 1
        assert "mühür denetlenemedi" in (d / "bitti.log").read_text(encoding="utf-8")


def test_serit_koruma_muhru_ve_is_kimligi(ortam, serit, capsys, monkeypatch):
    tmp = ortam[0]
    d = serit[0]
    capsys.readouterr()
    z = taslak(is_id="baska-is")
    _, veri, _ = cli(capsys, "gonder", gonder_dosya(tmp, z))
    kod, _, err = cli(capsys, "isle", "a-yazar", "--serit", "s1")
    assert kod == 1 and "şerit adıyla" in err
    assert haber.Posta().bul("a-yazar", veri["id"])[0] == "gelen"  # kuyruğa geri döndü
    assert cli(capsys, "onayla", "a-yazar", veri["id"])[0] == 0

    monkeypatch.setenv("SAHTE_MOD", "serit-boz")
    monkeypatch.setenv("SAHTE_SERIT", str(d))
    assert cli(capsys, "gonder", gonder_dosya(tmp, taslak(is_id="s1")))[0] == 0
    kod, veri, _ = cli(capsys, "isle", "a-yazar", "--serit", "s1")
    assert kod == 1 and veri["sonuc"] == "hata" and veri["ihlal"]
    assert (d / "sahiplik").read_text(encoding="utf-8") == "src/**\n"  # mühürlü içerik geri yazıldı
    assert "haber-yazici" in (d / akis.KORUMA).read_text(encoding="utf-8")
    assert akis.main(["kaydet", "s1", "-m", "x"]) == 1  # koruma ihlali şeridi kilitler
