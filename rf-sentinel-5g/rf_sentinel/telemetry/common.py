"""Helper to enrich raw cell records with 3GPP band, frequency, eNB/gNB IDs, TA distance & RF score."""

from __future__ import annotations

from ..bands_3gpp import (
    lookup_carrier,
    resolve_gsm_arfcn,
    resolve_lte_earfcn,
    resolve_nr_arfcn,
    resolve_wcdma_uarfcn,
    unpack_cell_identity,
)
from ..dsp import is_tower_active, rf_quality_score
from ..models import CellMeasurement, clean_int, clean_num
from ..rf_engineering import timing_advance_distance_m


def enrich_cell(raw: dict, active_threshold_dbm: float = -105.0) -> CellMeasurement:
    rat = str(raw.get("rat") or "UNKNOWN").upper()
    mcc = str(raw.get("mcc") or "").strip()
    mnc = str(raw.get("mnc") or "").strip()
    ci = clean_int(raw.get("ci"), min_val=0, max_val=(1 << 40))
    pci = clean_int(raw.get("pci"), min_val=0, max_val=2000)
    tac = clean_int(raw.get("tac"), min_val=0, max_val=20_000_000)
    arfcn = clean_int(raw.get("arfcn"), min_val=0, max_val=3_500_000)

    rsrp = clean_num(raw.get("rsrp"), -160.0, -20.0)
    if rsrp is None:
        rsrp = clean_num(raw.get("dbm"), -160.0, -20.0)
    rsrq = clean_num(raw.get("rsrq"), -40.0, 5.0)
    sinr = clean_num(raw.get("sinr"), -30.0, 60.0)
    rssi = clean_num(raw.get("rssi"), -140.0, -10.0)
    csi_rsrp = clean_num(raw.get("csi_rsrp"), -160.0, -20.0)
    csi_sinr = clean_num(raw.get("csi_sinr"), -30.0, 60.0)
    cqi = clean_int(raw.get("cqi"), min_val=0, max_val=15)
    ta = clean_int(raw.get("timing_advance"), min_val=0, max_val=2048)
    ta_us = clean_num(raw.get("timing_advance_us"), 0.0, 2000.0)
    asu = clean_int(raw.get("asu"), min_val=0, max_val=120)
    level = clean_int(raw.get("level"), min_val=0, max_val=5)
    bw_khz = clean_num(raw.get("bandwidth_khz"), 100.0, 1_000_000.0)
    bw_mhz = round(bw_khz / 1000.0, 2) if bw_khz else clean_num(raw.get("bandwidth_mhz"), 0.1, 1000.0)

    band_info: dict = {}
    if "NR" in rat or "5G" in rat:
        band_info = resolve_nr_arfcn(arfcn)
    elif "LTE" in rat:
        band_info = resolve_lte_earfcn(arfcn)
    elif "WCDMA" in rat or "UMTS" in rat:
        band_info = resolve_wcdma_uarfcn(arfcn)
    elif "GSM" in rat:
        band_info = resolve_gsm_arfcn(arfcn)

    bands_list = raw.get("bands") or []
    band_str = str(band_info.get("band") or (f"B{bands_list[0]}" if bands_list else ""))
    if ("NR" in rat or "5G" in rat) and bands_list and not str(bands_list[0]).startswith("n"):
        if not band_str:
            band_str = f"n{bands_list[0]}"

    node_id, sec_id = unpack_cell_identity(rat, ci)
    enb_id = clean_int(raw.get("enb_id"), min_val=0, max_val=2_000_000) or (node_id if "LTE" in rat else None)
    gnb_id = node_id if ("NR" in rat or "5G" in rat) else None
    sector_id = clean_int(raw.get("sector_id"), min_val=0, max_val=1024) or sec_id

    scs = int(band_info.get("default_scs_khz", 30)) if band_info else 30
    ta_dist = timing_advance_distance_m(rat, ta=ta, ta_micros=ta_us, scs_khz=scs)
    q_score = rf_quality_score(rsrp, rsrq, sinr)
    active = is_tower_active(rsrp, threshold_dbm=active_threshold_dbm)

    return CellMeasurement(
        rat=rat,
        mcc=mcc,
        mnc=mnc,
        ci=ci,
        enb_id=enb_id,
        gnb_id=gnb_id,
        sector_id=sector_id,
        pci=pci,
        tac=tac,
        arfcn=arfcn,
        band=band_str,
        dl_freq_mhz=band_info.get("dl_freq_mhz") if isinstance(band_info.get("dl_freq_mhz"), (int, float)) else None,
        ul_freq_mhz=band_info.get("ul_freq_mhz") if isinstance(band_info.get("ul_freq_mhz"), (int, float)) else None,
        duplex=str(band_info.get("duplex") or ""),
        bandwidth_mhz=bw_mhz,
        rsrp_dbm=rsrp,
        rsrq_db=rsrq,
        sinr_db=sinr,
        rssi_dbm=rssi,
        csi_rsrp_dbm=csi_rsrp,
        csi_sinr_db=csi_sinr,
        cqi=cqi,
        timing_advance=ta,
        timing_advance_us=ta_us,
        ta_distance_m=ta_dist,
        asu=asu,
        level=level,
        registered=bool(raw.get("registered", False)),
        connection_status=str(raw.get("connection_status") or ("PRIMARY_SERVING" if raw.get("registered") else "NEIGHBOR")),
        timestamp_ms=int(raw.get("timestamp_ms") or 0),
        active=active,
        quality_score=q_score,
    )


def carrier_display(mcc: str, mnc: str, fallback: str = "") -> str:
    info = lookup_carrier(mcc, mnc)
    if fallback and info["name"].startswith("PLMN"):
        return fallback
    return info["name"] if not fallback else f"{fallback} ({info['name']})" if fallback not in info["name"] else info["name"]
