"""3GPP TS 38.101 (5G NR), TS 36.101 (LTE), TS 25.101 (WCDMA), and TS 45.005 (GSM) Band/ARFCN & Identity Resolvers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NrBandSpec:
    band: str
    duplex: str
    fr: str
    dl_low: float
    dl_high: float
    ul_low: float
    ul_high: float
    arfcn_dl_low: int
    arfcn_dl_high: int
    default_scs_khz: int


@dataclass(frozen=True)
class LteBandSpec:
    band: str
    duplex: str
    dl_low: float
    dl_high: float
    ul_low: float
    ul_high: float
    earfcn_dl_low: int
    earfcn_dl_high: int
    earfcn_ul_low: int


# 3GPP TS 38.101-1 & 38.101-2 major commercial 5G NR bands
NR_BANDS: list[NrBandSpec] = [
    NrBandSpec("n1", "FDD", "FR1", 2110.0, 2170.0, 1920.0, 1980.0, 422000, 434000, 15),
    NrBandSpec("n2", "FDD", "FR1", 1930.0, 1990.0, 1850.0, 1910.0, 386000, 398000, 15),
    NrBandSpec("n3", "FDD", "FR1", 1805.0, 1880.0, 1710.0, 1785.0, 361000, 376000, 15),
    NrBandSpec("n5", "FDD", "FR1", 869.0, 894.0, 824.0, 849.0, 173800, 178800, 15),
    NrBandSpec("n7", "FDD", "FR1", 2620.0, 2690.0, 2500.0, 2570.0, 524000, 538000, 15),
    NrBandSpec("n8", "FDD", "FR1", 925.0, 960.0, 880.0, 915.0, 185000, 192000, 15),
    NrBandSpec("n12", "FDD", "FR1", 729.0, 746.0, 699.0, 716.0, 145800, 149200, 15),
    NrBandSpec("n20", "FDD", "FR1", 791.0, 821.0, 832.0, 862.0, 158200, 164200, 15),
    NrBandSpec("n25", "FDD", "FR1", 1930.0, 1995.0, 1850.0, 1915.0, 386000, 399000, 15),
    NrBandSpec("n28", "FDD", "FR1", 758.0, 803.0, 703.0, 748.0, 151600, 160600, 15),
    NrBandSpec("n38", "TDD", "FR1", 2570.0, 2620.0, 2570.0, 2620.0, 514000, 524000, 30),
    NrBandSpec("n40", "TDD", "FR1", 2300.0, 2400.0, 2300.0, 2400.0, 460000, 480000, 30),
    NrBandSpec("n41", "TDD", "FR1", 2496.0, 2690.0, 2496.0, 2690.0, 499200, 537999, 30),
    NrBandSpec("n48", "TDD", "FR1", 3550.0, 3700.0, 3550.0, 3700.0, 636667, 646666, 30),
    NrBandSpec("n66", "FDD", "FR1", 2110.0, 2200.0, 1710.0, 1780.0, 422000, 440000, 15),
    NrBandSpec("n71", "FDD", "FR1", 617.0, 652.0, 663.0, 698.0, 123400, 130400, 15),
    NrBandSpec("n77", "TDD", "FR1", 3300.0, 4200.0, 3300.0, 4200.0, 620000, 680000, 30),
    NrBandSpec("n78", "TDD", "FR1", 3300.0, 3800.0, 3300.0, 3800.0, 620000, 653333, 30),
    NrBandSpec("n79", "TDD", "FR1", 4400.0, 5000.0, 4400.0, 5000.0, 693334, 733333, 30),
    NrBandSpec("n257", "TDD", "FR2", 26500.0, 29500.0, 26500.0, 29500.0, 2054166, 2104165, 120),
    NrBandSpec("n258", "TDD", "FR2", 24250.0, 27500.0, 24250.0, 27500.0, 2016667, 2070832, 120),
    NrBandSpec("n260", "TDD", "FR2", 37000.0, 40000.0, 37000.0, 40000.0, 2229166, 2279165, 120),
    NrBandSpec("n261", "TDD", "FR2", 27500.0, 28350.0, 27500.0, 28350.0, 2070833, 2084999, 120),
]

# 3GPP TS 36.101 Table 5.7.3-1 LTE E-UTRA bands
LTE_BANDS: list[LteBandSpec] = [
    LteBandSpec("B1", "FDD", 2110.0, 2170.0, 1920.0, 1980.0, 0, 599, 18000),
    LteBandSpec("B2", "FDD", 1930.0, 1990.0, 1850.0, 1910.0, 600, 1199, 18600),
    LteBandSpec("B3", "FDD", 1805.0, 1880.0, 1710.0, 1785.0, 1200, 1949, 19200),
    LteBandSpec("B4", "FDD", 2110.0, 2155.0, 1710.0, 1755.0, 1950, 2399, 19950),
    LteBandSpec("B5", "FDD", 869.0, 894.0, 824.0, 849.0, 2400, 2649, 20400),
    LteBandSpec("B7", "FDD", 2620.0, 2690.0, 2500.0, 2570.0, 2750, 3449, 20750),
    LteBandSpec("B8", "FDD", 925.0, 960.0, 880.0, 915.0, 3450, 3799, 21450),
    LteBandSpec("B12", "FDD", 729.0, 746.0, 699.0, 716.0, 5010, 5179, 23010),
    LteBandSpec("B13", "FDD", 746.0, 756.0, 777.0, 787.0, 5180, 5279, 23180),
    LteBandSpec("B17", "FDD", 734.0, 746.0, 704.0, 716.0, 5730, 5849, 23730),
    LteBandSpec("B20", "FDD", 791.0, 821.0, 832.0, 862.0, 6150, 6449, 24150),
    LteBandSpec("B25", "FDD", 1930.0, 1995.0, 1850.0, 1915.0, 8040, 8689, 26040),
    LteBandSpec("B26", "FDD", 859.0, 894.0, 814.0, 849.0, 8690, 9039, 26690),
    LteBandSpec("B28", "FDD", 758.0, 803.0, 703.0, 748.0, 9210, 9659, 27210),
    LteBandSpec("B38", "TDD", 2570.0, 2620.0, 2570.0, 2620.0, 37750, 38249, 37750),
    LteBandSpec("B39", "TDD", 1880.0, 1920.0, 1880.0, 1920.0, 38250, 38649, 38250),
    LteBandSpec("B40", "TDD", 2300.0, 2400.0, 2300.0, 2400.0, 38650, 39649, 38650),
    LteBandSpec("B41", "TDD", 2496.0, 2690.0, 2496.0, 2690.0, 39650, 41589, 39650),
    LteBandSpec("B42", "TDD", 3400.0, 3600.0, 3400.0, 3600.0, 41590, 43589, 41590),
    LteBandSpec("B43", "TDD", 3600.0, 3800.0, 3600.0, 3800.0, 43590, 45589, 43590),
    LteBandSpec("B48", "TDD", 3550.0, 3700.0, 3550.0, 3700.0, 55240, 56739, 55240),
    LteBandSpec("B66", "FDD", 2110.0, 2200.0, 1710.0, 1780.0, 66436, 67335, 131972),
    LteBandSpec("B71", "FDD", 617.0, 652.0, 663.0, 698.0, 68586, 68935, 133122),
]

PLMN_CARRIERS: dict[tuple[str, str], dict[str, str]] = {
    ("429", "01"): {"name": "Nepal Telecom (Namaste)", "country": "NP"},
    ("429", "1"): {"name": "Nepal Telecom (Namaste)", "country": "NP"},
    ("429", "02"): {"name": "Ncell Axiata", "country": "NP"},
    ("429", "2"): {"name": "Ncell Axiata", "country": "NP"},
    ("429", "04"): {"name": "Smart Telecom", "country": "NP"},
    ("310", "260"): {"name": "T-Mobile US", "country": "US"},
    ("310", "410"): {"name": "AT&T Mobility", "country": "US"},
    ("311", "480"): {"name": "Verizon Wireless", "country": "US"},
    ("404", "45"): {"name": "Airtel India", "country": "IN"},
    ("405", "854"): {"name": "Jio 5G", "country": "IN"},
    ("234", "15"): {"name": "Vodafone UK", "country": "GB"},
    ("262", "01"): {"name": "Telekom Deutschland", "country": "DE"},
}


def nrarfcn_to_freq_mhz(nrarfcn: int) -> float | None:
    """3GPP TS 38.101-1 Table 5.4.2.1-1 NR-ARFCN to MHz conversion."""
    if nrarfcn < 0 or nrarfcn > 3279165:
        return None
    if nrarfcn <= 599999:
        return round(nrarfcn * 0.005, 4)
    if nrarfcn <= 2016666:
        return round(3000.0 + (nrarfcn - 600000) * 0.015, 4)
    return round(24250.08 + (nrarfcn - 2016667) * 0.060, 4)


def freq_mhz_to_nrarfcn(freq_mhz: float) -> int | None:
    """Inverse 3GPP TS 38.101 NR frequency (MHz) -> NR-ARFCN."""
    if freq_mhz <= 0 or freq_mhz > 100000.0:
        return None
    if freq_mhz < 3000.0:
        return int(round(freq_mhz / 0.005))
    if freq_mhz < 24250.08:
        return int(round(600000 + (freq_mhz - 3000.0) / 0.015))
    return int(round(2016667 + (freq_mhz - 24250.08) / 0.060))


def resolve_nr_arfcn(nrarfcn: int | None) -> dict[str, object]:
    if nrarfcn is None or nrarfcn < 0:
        return {}
    freq = nrarfcn_to_freq_mhz(nrarfcn)
    if freq is None:
        return {}
    matches = [b for b in NR_BANDS if b.arfcn_dl_low <= nrarfcn <= b.arfcn_dl_high]
    # Prefer specific regional bands (e.g., n78 inside n77) as secondary info
    if not matches:
        matches = [b for b in NR_BANDS if b.dl_low <= freq <= b.dl_high]
    best = sorted(matches, key=lambda b: b.dl_high - b.dl_low)[0] if matches else None
    ul_freq = None
    if best:
        if best.duplex == "TDD":
            ul_freq = freq
        else:
            ul_freq = round(freq - (best.dl_low - best.ul_low), 4)
    return {
        "band": best.band if best else ("FR2" if freq >= 24250 else "FR1"),
        "all_bands": [b.band for b in matches],
        "duplex": best.duplex if best else "UNKNOWN",
        "fr": best.fr if best else ("FR2" if freq >= 24250 else "FR1"),
        "dl_freq_mhz": freq,
        "ul_freq_mhz": ul_freq,
        "default_scs_khz": best.default_scs_khz if best else (120 if freq >= 24250 else 30),
    }


def resolve_lte_earfcn(earfcn: int | None) -> dict[str, object]:
    if earfcn is None or earfcn < 0:
        return {}
    for b in LTE_BANDS:
        if b.earfcn_dl_low <= earfcn <= b.earfcn_dl_high:
            dl_freq = round(b.dl_low + 0.1 * (earfcn - b.earfcn_dl_low), 3)
            ul_freq = dl_freq if b.duplex == "TDD" else round(b.ul_low + 0.1 * (earfcn - b.earfcn_dl_low), 3)
            return {
                "band": b.band,
                "duplex": b.duplex,
                "dl_freq_mhz": dl_freq,
                "ul_freq_mhz": ul_freq,
            }
    return {}


def resolve_wcdma_uarfcn(uarfcn: int | None) -> dict[str, object]:
    if uarfcn is None or uarfcn < 0:
        return {}
    if 10562 <= uarfcn <= 10838:
        return {"band": "B1(UMTS2100)", "duplex": "FDD", "dl_freq_mhz": round(uarfcn * 0.2, 2)}
    if 2937 <= uarfcn <= 3088:
        return {"band": "B8(UMTS900)", "duplex": "FDD", "dl_freq_mhz": round(340.0 + uarfcn * 0.2, 2)}
    if 4357 <= uarfcn <= 4458:
        return {"band": "B5(UMTS850)", "duplex": "FDD", "dl_freq_mhz": round(uarfcn * 0.2, 2)}
    return {"band": "UMTS", "duplex": "FDD", "dl_freq_mhz": None}


def resolve_gsm_arfcn(arfcn: int | None) -> dict[str, object]:
    if arfcn is None or arfcn < 0:
        return {}
    if 0 <= arfcn <= 124:
        return {"band": "GSM900", "duplex": "FDD", "dl_freq_mhz": round(935.0 + 0.2 * arfcn, 2)}
    if 512 <= arfcn <= 885:
        return {"band": "DCS1800", "duplex": "FDD", "dl_freq_mhz": round(1805.2 + 0.2 * (arfcn - 512), 2)}
    if 975 <= arfcn <= 1023:
        return {"band": "E-GSM900", "duplex": "FDD", "dl_freq_mhz": round(935.0 + 0.2 * (arfcn - 1024), 2)}
    return {"band": "GSM", "duplex": "FDD", "dl_freq_mhz": None}


def unpack_cell_identity(rat: str, ci: int | None, gnb_bits: int = 24) -> tuple[int | None, int | None]:
    """Unpack 28-bit LTE eCI -> (eNodeB_ID, sector_id) or 36-bit NR NCI -> (gNodeB_ID, nr_sector_id)."""
    if ci is None or ci < 0:
        return None, None
    rat_u = rat.upper()
    if "LTE" in rat_u:
        return (ci >> 8), (ci & 0xFF)
    if "NR" in rat_u or "5G" in rat_u:
        sec_bits = max(4, min(14, 36 - gnb_bits))
        mask = (1 << sec_bits) - 1
        return (ci >> sec_bits), (ci & mask)
    return ci, None


def lookup_carrier(mcc: str | None, mnc: str | None) -> dict[str, str]:
    m1 = (mcc or "").strip()
    m2 = (mnc or "").strip()
    if (m1, m2) in PLMN_CARRIERS:
        return PLMN_CARRIERS[(m1, m2)]
    if (m1, m2.zfill(2)) in PLMN_CARRIERS:
        return PLMN_CARRIERS[(m1, m2.zfill(2))]
    if (m1, m2.lstrip("0")) in PLMN_CARRIERS:
        return PLMN_CARRIERS[(m1, m2.lstrip("0"))]
    return {"name": f"PLMN {m1}-{m2}" if m1 else "Unknown Carrier", "country": ""}
