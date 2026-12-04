"""C05 / GP-4: aday parmak izi, sentetik calisma agacinda."""

import os
import stat
from pathlib import Path

import pytest

from nobet import bitti


@pytest.fixture
def aday(tmp_path, monkeypatch):
    kok = tmp_path / "aday"
    kok.mkdir()
    adlar = (b"program", b"bag", b"hedef-a", b"hedef-b")
    for ad in adlar:
        (kok / os.fsdecode(ad)).write_bytes(b"ayni icerik\n")

    program = kok / "program"
    bag = kok / "bag"
    metadata = {"mod": 0o644, "hedef": "hedef-a"}
    gercek_stat, gercek_readlink = os.stat, os.readlink

    def git(worktree, *args):
        assert worktree == kok
        if args == ("rev-parse", "HEAD"):
            return b"1" * 40 + b"\n"
        if "ls-files" in args and "-z" in args and not {"-s", "--stage"}.intersection(args):
            return b"\0".join(adlar) + b"\0"
        pytest.fail(f"Beklenmeyen sentetik Git sorgusu: {args!r}")

    def yol_olarak(yol):
        return None if isinstance(yol, int) else Path(os.fsdecode(yol))

    def sentetik_stat(yol, *, dir_fd=None, follow_symlinks=True):
        bilgi = gercek_stat(yol, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        aday_yolu = yol_olarak(yol)
        if aday_yolu == program:
            mod = stat.S_IFREG | metadata["mod"]
        elif aday_yolu == bag and not follow_symlinks:
            mod = stat.S_IFLNK | 0o777
        else:
            return bilgi
        return os.stat_result((mod, *bilgi[1:]))

    def sentetik_lstat(yol, *, dir_fd=None):
        return sentetik_stat(yol, dir_fd=dir_fd, follow_symlinks=False)

    def sentetik_readlink(yol, *, dir_fd=None):
        if yol_olarak(yol) == bag:
            hedef = metadata["hedef"]
            return os.fsencode(hedef) if isinstance(os.fspath(yol), bytes) else hedef
        return gercek_readlink(yol, dir_fd=dir_fd)

    def parmak_izi():
        with monkeypatch.context() as yama:
            yama.setattr(bitti, "_git", git)
            yama.setattr(os, "stat", sentetik_stat)
            yama.setattr(os, "lstat", sentetik_lstat)
            yama.setattr(os, "readlink", sentetik_readlink)
            return bitti.durum_hash(kok)

    return parmak_izi, metadata, program


def test_c05_gp4_sabit_girdi_kararli(aday):
    parmak_izi, _, _ = aday
    assert parmak_izi() == parmak_izi()


@pytest.mark.parametrize(
    ("alan", "deger"),
    [("mod", 0o755), ("hedef", "hedef-b")],
    ids=["dosya-modu", "goreli-bag-hedefi"],
)
def test_c05_gp4_metadata_farki(aday, alan, deger):
    parmak_izi, metadata, _ = aday
    once = parmak_izi()
    metadata[alan] = deger
    assert parmak_izi() != once, f"Aday parmak izi {alan} degisikligini ayirt etmiyor"


def test_c05_gp4_dosya_kaldirilinca(aday):
    parmak_izi, _, program = aday
    once = parmak_izi()
    program.unlink()
    assert parmak_izi() != once
