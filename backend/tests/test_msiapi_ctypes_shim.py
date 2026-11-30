"""msiapi.py real ctypes marshaling (argtypes, byref, create_unicode_buffer, NULL persist, handle closing)
against a compiled C shim exporting msi.dll's signatures. SIMULATED on Linux - not real msi.dll."""
import ctypes
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, "/app/windows")
from upgrade import msiapi  # noqa: E402

SO = "/tmp/fakemsi_shim.so"
PC = "{1D047E28-EC86-432A-B03C-EC5BB86BA93C}"


@pytest.fixture(scope="module")
def msi(tmp_path_factory):
    subprocess.run(["gcc", "-shared", "-fPIC", "-o", SO, os.path.join(HERE, "msi_shim", "fakemsi.c")], check=True)
    lib = ctypes.CDLL(SO)
    orig = getattr(ctypes, "WinDLL", None)
    ctypes.WinDLL = lambda name: lib  # _load() does ctypes.WinDLL("msi") then sets argtypes/restype
    try:
        m = msiapi.Msi()  # real _load()
    finally:
        if orig is None:
            del ctypes.WinDLL
        else:
            ctypes.WinDLL = orig
    return m, lib


# Product discovery through real ctypes
def test_related_products(msi):
    m, _ = msi
    assert m.related_products("{2B4DB236-63E2-4924-BC45-26B2EDE6D96F}") == [PC]
    assert m.related_products("{00000000-0000-0000-0000-000000000000}") == []


def test_product_info_short_long_unknown(msi):
    m, _ = msi
    assert m.product_info(PC, "VersionString") == "0.4.8"
    v = m.product_info(PC, "InstallSource")  # 599 chars > 256 initial buffer -> ERROR_MORE_DATA two-pass
    assert len(v) == 599 and v.startswith("abc")
    assert m.product_info(PC, "NoSuchProp") is None
    with pytest.raises(msiapi.MsiError) as e:
        m.product_info("{BAD}", "VersionString")
    assert e.value.code == 1605 and e.value.function == "MsiGetProductInfoW"


# Read-only query: NULL persist and every handle closed
def test_query_readonly_and_handles_closed(msi):
    m, lib = msi
    assert m.query("good.msi", "SELECT `Cabinet` FROM `Media`") == ["#cab1.cab", "row-two"]
    assert lib.shim_open_handles() == 0
    assert lib.shim_ro_ok() == 1
    with pytest.raises(msiapi.MsiError) as e:
        m.query("bad.msi", "SELECT 1")
    assert e.value.code == 1620 and e.value.function == "MsiOpenDatabaseW"
    assert lib.shim_open_handles() == 0
