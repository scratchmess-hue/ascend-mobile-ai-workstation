import pytest

from rf_sentinel.bands_3gpp import (
    freq_mhz_to_nrarfcn,
    lookup_carrier,
    nrarfcn_to_freq_mhz,
    resolve_gsm_arfcn,
    resolve_lte_earfcn,
    resolve_nr_arfcn,
    resolve_wcdma_uarfcn,
    unpack_cell_identity,
)


def test_nrarfcn_piecewise_conversions():
    # FR1 < 3 GHz: n3 1842.5 MHz -> 368500
    assert nrarfcn_to_freq_mhz(368500) == pytest.approx(1842.5, abs=1e-3)
    assert freq_mhz_to_nrarfcn(1842.5) == 368500

    # FR1 >= 3 GHz: n78 3500.01 MHz -> 633334
    assert nrarfcn_to_freq_mhz(633334) == pytest.approx(3500.01, abs=1e-2)
    res = resolve_nr_arfcn(633334)
    assert res["band"] == "n78"
    assert res["duplex"] == "TDD"
    assert res["fr"] == "FR1"
    assert res["default_scs_khz"] == 30

    # FR2 mmWave n257/n261
    f_mm = nrarfcn_to_freq_mhz(2075000)
    assert f_mm is not None and 27500.0 <= f_mm <= 28350.0
    res_mm = resolve_nr_arfcn(2075000)
    assert res_mm["fr"] == "FR2"
    assert res_mm["default_scs_khz"] == 120


def test_lte_wcdma_gsm_resolution():
    lte = resolve_lte_earfcn(1300)
    assert lte["band"] == "B3"
    assert lte["dl_freq_mhz"] == pytest.approx(1815.0, abs=0.1)
    assert lte["ul_freq_mhz"] == pytest.approx(1720.0, abs=0.1)

    w = resolve_wcdma_uarfcn(10700)
    assert w["band"] == "B1(UMTS2100)"

    g = resolve_gsm_arfcn(50)
    assert g["band"] == "GSM900"
    assert g["dl_freq_mhz"] == pytest.approx(945.0, abs=0.1)


def test_cell_identity_unpacking_and_carrier():
    enb, sec = unpack_cell_identity("LTE", (123456 << 8) | 3)
    assert enb == 123456
    assert sec == 3

    gnb, nsec = unpack_cell_identity("NR", (41001 << 12) | 7, gnb_bits=24)
    assert gnb == 41001
    assert nsec == 7

    c = lookup_carrier("429", "01")
    assert "Nepal Telecom" in c["name"]
