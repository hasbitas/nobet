"""Bitti kanıtını çözümle ve doğrula; komutu çalıştırma, dosya yazma."""

import hashlib
import os
import re
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path


class BittiYok(Exception):
    """Bitti komutu tanımlanmamış."""


class BozukBitti(Exception):
    """Bitti komutu boş veya sözleşmedeki blok kapanmamış."""


class DurumHashHatasi(Exception):
    """Worktree içeriğinin özeti güvenilir biçimde hesaplanamadı."""


_HARIC = (
    ":(exclude,glob)**/__pycache__/**",
    ":(exclude,glob)**/.pytest_cache/**",
    ":(exclude,glob)**/*.pyc",
    ":(exclude,glob)**/node_modules/**",
)


# Yazıcının .git/config'i güvenilmez: fsmonitor/hook komut çalıştırır, fsmonitor değişikliği gizler.
_GIT_GUVENLI = ("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "core.hooksPath=" + os.devnull)
_KOD_CITI = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")


def _metin(yol: Path) -> str:
    # Text mode'un Windows CRLF dönüşümünü özellikle kullanma.
    return yol.read_bytes().decode("utf-8")


def sozlesme_kod_araliklari(satirlar):
    """Kod aralıklarını (ilk satır, son satır, etiket) olarak, sıfır tabanlı döndür."""
    acilis = None
    for sira, satir in enumerate(satirlar):
        cit = _KOD_CITI.match(satir)
        if not cit:
            continue
        girinti, isaret, etiket = cit.groups()
        if len(girinti.expandtabs(4)) >= 4:
            if acilis is None:
                yield sira, sira, None
        elif acilis is None:
            if isaret[0] == "`" and "`" in etiket:
                raise BozukBitti(f"sözleşme satır {sira + 1}: geçersiz kod çiti etiketi")
            acilis = (sira, isaret, etiket.rstrip())
        elif isaret[0] == acilis[1][0] and len(isaret) >= len(acilis[1]) and not etiket.strip():
            yield acilis[0], sira, acilis[2]
            acilis = None
    if acilis is not None:
        raise BozukBitti(f"sözleşme satır {acilis[0] + 1}: kapanmamış kod çiti")


def bitti_komutu(is_dizini: Path) -> str:
    """Önce bitti.cmd'yi, yoksa sözleşmedeki ilk bitti bloğunu oku."""
    kaynak = is_dizini / "bitti.cmd"
    if kaynak.is_file():
        komut = _metin(kaynak)
    else:
        kaynak = is_dizini / "sozlesme.md"
        if not kaynak.is_file():
            raise BittiYok("Bitti komutu yok")
        satirlar = _metin(kaynak).removeprefix("\ufeff").split("\n")
        komut = None
        for bas, son, etiket in sozlesme_kod_araliklari(satirlar):
            if komut is None and etiket == "bitti" and satirlar[bas].startswith(("`", "~")):
                komut = "\n".join(satirlar[bas + 1 : son])
        if komut is None:
            raise BittiYok("Sözleşmede bitti bloğu yok")
    komut = komut.rstrip("\n")
    if not komut.strip():
        raise BozukBitti("Bitti komutu boş")
    return komut


def _blob_hash(icerik: bytes) -> bytes:
    return hashlib.sha1(b"blob %d\0" % len(icerik) + icerik).hexdigest().encode("ascii")


def komut_hash(komut: str) -> str:
    """UTF-8 komutun git hash-object --stdin ile aynı blob özetini ver."""
    return _blob_hash(komut.encode("utf-8")).decode("ascii")


def durum_hash_hesapla(head: bytes, dosyalar: Mapping[bytes, bytes]) -> str:
    """HEAD ve ham bayt ad/içerik çiftlerini sıralayarak saf özet hesapla."""
    return _durum_hash_hesapla(head, dosyalar, b"")


def _durum_hash_hesapla(head: bytes, dosyalar: Mapping[bytes, bytes], alan: bytes) -> str:
    ozet = hashlib.sha1(alan + b"HEAD " + head + b"\n")
    for ad in sorted(set(dosyalar)):
        ozet.update(b"%d:" % len(ad) + ad + b" " + _blob_hash(dosyalar[ad]) + b"\n")
    return ozet.hexdigest()


def _git(worktree: Path, *args: str) -> bytes:
    sonuc = subprocess.run(
        ["git", *_GIT_GUVENLI, *args], cwd=worktree, check=False, capture_output=True,
        shell=False, timeout=30,
    )
    if sonuc.returncode != 0:
        raise DurumHashHatasi("Git komutu başarısız: " + args[0])
    return sonuc.stdout


def _kimlik(bilgi: os.stat_result) -> tuple[int, int]:
    if not bilgi.st_ino:
        raise DurumHashHatasi("Dosya kimliği doğrulanamadı")
    return bilgi.st_dev, bilgi.st_ino


def _yeniden_cozumleme(bilgi: os.stat_result) -> bool:
    nitelikler = getattr(bilgi, "st_file_attributes", None) or 0
    return bool(nitelikler & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _dosya_durumu(bilgi: os.stat_result | None) -> tuple | None:
    if bilgi is None:
        return None
    return (
        _kimlik(bilgi), bilgi.st_mode, bilgi.st_size, bilgi.st_mtime_ns, bilgi.st_ctime_ns,
        bilgi.st_mtime, bilgi.st_ctime, getattr(bilgi, "st_reparse_tag", None),
        _yeniden_cozumleme(bilgi),
    )


def _aday_durumu(kok: bytes, parcalar: list[bytes]) -> tuple[list[tuple[int, int]], os.stat_result | None]:
    yol = kok
    bilgi = os.lstat(kok)
    ustler = []
    for parca in parcalar:
        if _yeniden_cozumleme(bilgi) or stat.S_ISLNK(bilgi.st_mode):
            raise DurumHashHatasi("Adayın üst yolu bağ")
        ustler.append(_kimlik(bilgi))
        if stat.S_ISREG(bilgi.st_mode) and yol != kok:
            return ustler, None
        if not stat.S_ISDIR(bilgi.st_mode):
            raise DurumHashHatasi("Adayın üst yolu dizin değil")
        yol = os.path.join(yol, parca)
        try:
            bilgi = os.lstat(yol)
        except FileNotFoundError:
            return ustler, None
    return ustler, bilgi


def _salt_okunur_ac(yol: bytes, bayraklar: int) -> int:
    return os.open(yol, bayraklar | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _aday_kaydi(kok: bytes, ad: bytes) -> bytes:
    parcalar = ad.split(b"/")
    if any(
        parca in (b"", b".", b"..") or (os.name == "nt" and (b"\\" in parca or b":" in parca))
        for parca in parcalar
    ):
        raise DurumHashHatasi("Geçersiz aday yolu")
    yol = os.path.join(kok, *parcalar)
    ustler, bilgi = _aday_durumu(kok, parcalar)
    once = _dosya_durumu(bilgi)

    def dogrula() -> None:
        yeni_ustler, yeni_bilgi = _aday_durumu(kok, parcalar)
        if yeni_ustler != ustler or _dosya_durumu(yeni_bilgi) != once:
            raise DurumHashHatasi("Aday okunurken değişti")

    if bilgi is None:
        kayit = b"yok\0"
    else:
        izin = b"%04o\0" % stat.S_IMODE(bilgi.st_mode)
        if stat.S_ISLNK(bilgi.st_mode):
            hedef = os.fsencode(os.readlink(yol))
            if not hedef:
                raise DurumHashHatasi("Bağ hedefi okunamadı")
            kayit = b"bag\0" + izin + hedef
        elif stat.S_ISREG(bilgi.st_mode) and not _yeniden_cozumleme(bilgi):
            with open(yol, "rb", opener=_salt_okunur_ac) as dosya:
                acilan = os.fstat(dosya.fileno())
                if not stat.S_ISREG(acilan.st_mode) or _kimlik(acilan) != _kimlik(bilgi):
                    raise DurumHashHatasi("Açılan dosya aday ile eşleşmiyor")
                dogrula()
                icerik = dosya.read()
                if len(icerik) != acilan.st_size or _dosya_durumu(os.fstat(dosya.fileno())) != _dosya_durumu(acilan):
                    raise DurumHashHatasi("Dosya okunurken değişti")
            kayit = b"dosya\0" + izin + icerik
        else:
            raise DurumHashHatasi("Desteklenmeyen aday türü")
    dogrula()
    return kayit


def durum_hash(worktree: Path) -> str:
    """İzlenen ve ignore edilmemiş dosyaların ham çalışma kopyasını özetle.

    Yalnız .gitignore kuralları geçerli: .git/info/exclude ve core.excludesFile yazıcı denetimindedir."""
    try:
        liste = _git(
            worktree, "-c", "core.excludesFile=", "ls-files", "-z", "--cached", "--others",
            "--exclude-per-directory=.gitignore", "--", ".", *_HARIC,
        )
        head = _git(worktree, "rev-parse", "HEAD").rstrip(b"\n")
        kok = os.fsencode(os.path.abspath(worktree))
        dosyalar = {ad: _aday_kaydi(kok, ad) for ad in sorted(set(liste.split(b"\0")) - {b""})}
        return _durum_hash_hesapla(head, dosyalar, b"ADAY 2\n")
    except Exception as hata:
        raise DurumHashHatasi("Durum hash'i hesaplanamadı") from hata


def _baslik_satirlari(log_metni: str):
    for satir in log_metni.split("\n"):
        if satir == "" or satir.startswith("komut|"):
            break
        yield satir


def bitti_alan(log_metni: str, alan: str) -> str | None:
    """Yalnız log başlığındaki ilk tam alan eşleşmesini döndür."""
    onek = alan + ": "
    for satir in _baslik_satirlari(log_metni):
        if satir.startswith(onek):
            return satir[len(onek) :]
    return None


def sozlesme_hash(is_dizini: Path) -> str:
    """Bitti komutundan bağımsız olarak sözleşmenin tamamını bağla."""
    try:
        return hashlib.sha256((is_dizini / "sozlesme.md").read_bytes()).hexdigest()
    except FileNotFoundError:
        return "-"


def olumlu_log(is_dizini: Path, log: str) -> bool:
    """Komut ve varsa zorunlu maddelerin güncel, olumlu sonucu."""
    zorunlu = {"sonuc", "cikis", "komut_hash", "sozlesme_hash", "durum_hash"}
    alanlar = {}
    for satir in _baslik_satirlari(log):
        alan, _, deger = satir.partition(":")
        alan = alan.strip()
        if alan in zorunlu:
            if alan in alanlar or not satir.startswith(alan + ": "):
                return False
            alanlar[alan] = deger[1:]
    return (alanlar.keys() == zorunlu and alanlar["sonuc"] == "GEÇTİ" and alanlar["cikis"] == "0"
            and re.fullmatch(r"[0-9a-f]{40}", alanlar["durum_hash"]) is not None
            and alanlar["komut_hash"] == komut_hash(bitti_komutu(is_dizini))
            and alanlar["sozlesme_hash"] == sozlesme_hash(is_dizini))


def bitti_guncel(is_dizini: Path, worktree: Path) -> bool:
    """İçerik özeti veya son commit bağı güncelse True; hatada False."""
    try:
        kh = komut_hash(bitti_komutu(is_dizini))
        log = _metin(is_dizini / "bitti.log")
        if bitti_alan(log, "komut_hash") != kh:
            return False
        dh = bitti_alan(log, "durum_hash")
        if not dh:
            return False
        guncel_dh = durum_hash(worktree)
        if guncel_dh == dh:
            return True
        bag = _metin(is_dizini / "bitti-bag")
        # tail -n 1: yalnız tek sonlandırıcı LF atılır; boş son satır korunur.
        son = bag.removesuffix("\n").rsplit("\n", 1)[-1].split("\t")
        if len(son) != 4 or son[:2] != [kh, dh] or son[3] != guncel_dh:
            return False
        head = _git(worktree, "rev-parse", "HEAD").rstrip(b"\n").decode("ascii")
        if son[2] != head:
            return False
        return not _git(worktree, "status", "--porcelain", "--", ".", *_HARIC)
    except Exception:  # noqa: BLE001  # tek hatalı girdi koşuyu durdurmamalı
        return False


def bitti_gecerli(is_dizini: Path, worktree: Path) -> bool:
    """Güncel aday ve olumlu denetim kanıtı varsa True; hatada False."""
    try:
        return olumlu_log(is_dizini, _metin(is_dizini / "bitti.log")) and bitti_guncel(is_dizini, worktree)
    except Exception:  # noqa: BLE001  # tek hatalı girdi koşuyu durdurmamalı
        return False
