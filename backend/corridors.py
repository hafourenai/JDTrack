"""Jabodetabek arterial road corridors with 24-hour typical speed profiles."""
from __future__ import annotations

from typing import Any

from backend.geometry import Coord


def _corridor_profile(peak_mps: float, mid_mps: float, night_mps: float) -> list[float]:
    return [
        peak_mps if (6 <= h < 10 or 16 <= h < 20) else (mid_mps if 10 <= h < 16 else night_mps)
        for h in range(24)
    ]


def build_jabodetabek_30_corridors() -> list[dict[str, Any]]:
    """30 arterial Jabodetabek road corridors with 24-hour typical_speed_mps profiles."""
    specs: list[tuple[str, str, str, list[Coord], float, float, float, float]] = [
        ("C01", "Sudirman – Thamrin", "Jakarta Pusat", [(106.8015, -6.2280), (106.8230, -6.1930), (106.8232, -6.1753)], 14.0, 6.2, 8.5, 12.5),
        ("C02", "Gatot Subroto", "Jakarta Selatan", [(106.7980, -6.2080), (106.8141, -6.2202), (106.8425, -6.2420)], 15.0, 5.8, 8.2, 13.0),
        ("C03", "HR Rasuna Said", "Jakarta Selatan", [(106.8295, -6.2090), (106.8325, -6.2265), (106.8290, -6.2410)], 14.0, 6.0, 8.4, 12.0),
        ("C04", "MT Haryono – Cawang", "Jakarta Timur", [(106.8425, -6.2420), (106.8712, -6.2489)], 15.0, 5.5, 8.0, 12.5),
        ("C05", "Daan Mogot", "Jakarta Barat", [(106.7200, -6.1530), (106.7905, -6.1670)], 15.0, 6.4, 8.8, 13.0),
        ("C06", "S. Parman – Grogol – Slipi", "Jakarta Barat", [(106.7905, -6.1670), (106.7980, -6.2015)], 14.5, 5.9, 8.2, 12.5),
        ("C07", "Tomang – Harmoni", "Jakarta Pusat", [(106.7940, -6.1780), (106.8195, -6.1636)], 13.5, 5.8, 8.0, 11.5),
        ("C08", "Gajah Mada – Hayam Wuruk", "Jakarta Barat", [(106.8195, -6.1636), (106.8142, -6.1372)], 13.0, 5.5, 7.6, 11.5),
        ("C09", "Medan Merdeka – Senen", "Jakarta Pusat", [(106.8232, -6.1753), (106.8425, -6.1774)], 13.5, 6.0, 8.2, 11.5),
        ("C10", "Salemba – Matraman", "Jakarta Timur", [(106.8485, -6.1920), (106.8580, -6.2110)], 13.5, 5.7, 7.9, 11.5),
        ("C11", "Jatinegara – Kampung Melayu", "Jakarta Timur", [(106.8610, -6.2150), (106.8647, -6.2252)], 13.0, 5.4, 7.5, 11.0),
        ("C12", "DI Panjaitan – Bypass", "Jakarta Timur", [(106.8712, -6.2489), (106.8760, -6.2040)], 15.0, 6.6, 9.2, 13.0),
        ("C13", "Pramuka – Pemuda", "Jakarta Timur", [(106.8580, -6.1945), (106.8980, -6.1932)], 14.0, 6.1, 8.6, 12.0),
        ("C14", "Gunung Sahari", "Jakarta Pusat", [(106.8350, -6.1380), (106.8425, -6.1774)], 13.5, 6.0, 8.3, 11.5),
        ("C15", "Pluit – Kota", "Jakarta Utara", [(106.7910, -6.1220), (106.8142, -6.1372)], 14.0, 6.5, 8.9, 12.0),
        ("C16", "Yos Sudarso – Sunter", "Jakarta Utara", [(106.8760, -6.1780), (106.8895, -6.1270)], 15.0, 6.7, 9.2, 13.0),
        ("C17", "TB Simatupang Barat", "Jakarta Selatan", [(106.7745, -6.2894), (106.8150, -6.2980)], 15.5, 6.4, 9.0, 13.5),
        ("C18", "TB Simatupang Timur", "Jakarta Selatan", [(106.8150, -6.2980), (106.8650, -6.3060)], 15.5, 6.6, 9.2, 13.5),
        ("C19", "Pangeran Antasari", "Jakarta Selatan", [(106.8075, -6.2560), (106.8095, -6.2940)], 14.0, 5.9, 8.4, 12.0),
        ("C20", "RS Fatmawati", "Jakarta Selatan", [(106.7929, -6.2925), (106.7975, -6.2557)], 13.5, 5.6, 7.8, 11.5),
        ("C21", "Metro Pondok Indah", "Jakarta Selatan", [(106.7830, -6.2650), (106.7745, -6.2894)], 14.5, 6.5, 9.0, 12.5),
        ("C22", "Sisingamangaraja – Blok M", "Jakarta Selatan", [(106.7981, -6.2444), (106.8022, -6.2275)], 13.5, 6.2, 8.4, 11.5),
        ("C23", "Kemang Raya", "Jakarta Selatan", [(106.8130, -6.2560), (106.8140, -6.2780)], 12.0, 4.9, 6.8, 10.0),
        ("C24", "Palmerah – Asia Afrika", "Jakarta Pusat", [(106.7970, -6.2085), (106.8005, -6.2270)], 13.5, 5.8, 8.0, 11.5),
        ("C25", "Kebon Sirih – Cikini", "Jakarta Pusat", [(106.8235, -6.1835), (106.8413, -6.1984)], 12.5, 5.3, 7.5, 10.5),
        ("C26", "Kalimalang – Pondok Bambu", "Jakarta Timur", [(106.8712, -6.2489), (106.9550, -6.2490)], 14.5, 5.7, 8.2, 12.5),
        ("C27", "Margonda Raya", "Depok", [(106.8180, -6.4020), (106.8322, -6.3690)], 14.0, 5.5, 7.8, 12.0),
        ("C28", "Ir. H. Juanda Depok", "Depok", [(106.8322, -6.3738), (106.8650, -6.3770)], 14.5, 6.1, 8.6, 12.5),
        ("C29", "Ciputat Raya – Serpong BSD", "Tangerang Selatan", [(106.7470, -6.3120), (106.6634, -6.3016)], 15.0, 6.3, 8.9, 13.0),
        ("C30", "Ahmad Yani Bekasi – Raya Bogor", "Bekasi / Bogor", [(106.9923, -6.2478), (106.9950, -6.2310)], 14.5, 5.8, 8.2, 12.5),
    ]
    return [
        dict(
            corridor_id=cid,
            name=name,
            zone=zone,
            coords=coords,
            freeflow_speed_mps=ff,
            typical_speed_mps=_corridor_profile(peak, mid, night),
        )
        for cid, name, zone, coords, ff, peak, mid, night in specs
    ]
