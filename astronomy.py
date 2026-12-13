from datetime import datetime, timedelta, UTC
from skyfield.api import load, Topos
from skyfield import almanac, eclipselib
import numpy as np
from functools import lru_cache

# --- Global Skyfield setup with error handling ---
try:
    ts = load.timescale()
    eph = load("de421.bsp")
    earth, sun, moon = eph["earth"], eph["sun"], eph["moon"]
except Exception as e:
    print(f"[ERROR] Failed to load ephemeris data: {e}")
    ts = eph = earth = sun = moon = None

AU_KM = 149597870
SUN_RADIUS_KM = 696340
MOON_RADIUS_KM = 1737

METEOR_SHOWERS = [
    {
        "name": "Quadrantids",
        "peak": (1, 3),
        "start": (12, 28),
        "end": (1, 12),
        "hemisphere": "Northern",
        "best_time": "After midnight",
        "zhr": 120
    },
    {
        "name": "Lyrids",
        "peak": (4, 22),
        "start": (4, 16),
        "end": (4, 25),
        "hemisphere": "Both",
        "best_time": "Late night to dawn",
        "zhr": 18
    },
    {
        "name": "Perseids",
        "peak": (8, 12),
        "start": (7, 17),
        "end": (8, 24),
        "hemisphere": "Northern",
        "best_time": "After midnight",
        "zhr": 100
    },
    {
        "name": "Geminids",
        "peak": (12, 14),
        "start": (12, 4),
        "end": (12, 17),
        "hemisphere": "Both",
        "best_time": "All night",
        "zhr": 120
    }
]


def calculate_meteor_visibility(shower, hemisphere, moon_illum):
    visibility = 100
    if shower["hemisphere"] != "Both" and shower["hemisphere"] != hemisphere:
        visibility -= 60
    if moon_illum > 75:
        visibility -= 50
    elif moon_illum > 50:
        visibility -= 30
    elif moon_illum > 25:
        visibility -= 15
    return max(0, min(visibility, 100))


def _utc_window_30_days(today_date):
    start_dt = datetime(today_date.year, today_date.month, today_date.day, 0, 0, 0, tzinfo=UTC)
    end_dt = start_dt + timedelta(days=30)
    t0 = ts.utc(start_dt.year, start_dt.month, start_dt.day, 0, 0, 0)
    t1 = ts.utc(end_dt.year, end_dt.month, end_dt.day, 0, 0, 0)
    return t0, t1


@lru_cache(maxsize=64)
def _cached_moon_phases_30d(today_date):
    phase_function = almanac.moon_phases(eph)
    t0, t1 = _utc_window_30_days(today_date)
    times, phases = almanac.find_discrete(t0, t1, phase_function)
    phase_names = {0: "New Moon", 1: "First Quarter", 2: "Full Moon", 3: "Last Quarter"}
    return tuple((phase_names[int(p)], t.utc_datetime()) for t, p in zip(times, phases))


def get_next_moon_phase():
    today = datetime.now(UTC).date()
    phases = _cached_moon_phases_30d(today)
    if not phases:
        return None, None
    return phases[0]


def get_next_full_moon():
    today = datetime.now(UTC).date()
    phases = _cached_moon_phases_30d(today)
    for phase_name, when in phases:
        if phase_name == "Full Moon":
            return when
    return None


def get_upcoming_moon_phases():
    today = datetime.now(UTC).date()
    return list(_cached_moon_phases_30d(today))


@lru_cache(maxsize=64)
def _cached_next_eclipses(lat, lon, today_date):
    observer = earth + Topos(latitude_degrees=lat, longitude_degrees=lon)

    et0 = ts.utc(today_date.year, today_date.month, today_date.day)
    et1 = ts.utc(today_date.year + 5, 12, 31)

    t_lunar, y_lunar, _ = eclipselib.lunar_eclipses(et0, et1, eph)
    next_lunar_time, lunar_type = None, None
    for t_ecl, idx in zip(t_lunar, y_lunar):
        alt, _, _ = observer.at(t_ecl).observe(moon).apparent().altaz()
        if alt.degrees <= 0:
            continue
        next_lunar_time = t_ecl.utc_datetime()
        lunar_type = eclipselib.LUNAR_ECLIPSES[idx]
        break

    total_minutes = int((et1.utc_datetime() - et0.utc_datetime()).total_seconds() / 60)
    times_sun = ts.utc(today_date.year, today_date.month, today_date.day, 0, np.arange(0, total_minutes, 10))
    sun_app = observer.at(times_sun).observe(sun).apparent()
    moon_app = observer.at(times_sun).observe(moon).apparent()

    separation = sun_app.separation_from(moon_app).degrees
    sun_radius = np.degrees(np.arcsin(SUN_RADIUS_KM / (sun_app.distance().au * AU_KM)))
    moon_radius = np.degrees(np.arcsin(MOON_RADIUS_KM / (moon_app.distance().au * AU_KM)))

    indices = np.where(separation < (sun_radius + moon_radius))[0]
    solar_type, next_solar_time = None, None

    if indices.size:
        i = indices[0]
        if moon_radius[i] >= sun_radius[i]:
            solar_type = "Total"
        else:
            solar_type = "Annular"
        next_solar_time = times_sun[i].utc_datetime()

    return (solar_type, next_solar_time), (lunar_type, next_lunar_time)


def get_next_eclipses(lat=0, lon=0):
    today = datetime.now(UTC).date()
    return _cached_next_eclipses(lat, lon, today)


def _shower_cycle_around(shower, ref_dt):
    """Devolve (start, peak, end) em UTC para o ciclo mais próximo de ref_dt."""
    year = ref_dt.year
    start = datetime(year, *shower["start"], 0, 0, 0, tzinfo=UTC)
    peak = datetime(year, *shower["peak"], 0, 0, 0, tzinfo=UTC)
    end = datetime(year, *shower["end"], 23, 59, 59, tzinfo=UTC)

    # Chuva que atravessa o fim do ano (ex.: start em dez e end/peak em jan)
    if end < start:
        if ref_dt.month <= end.month:
            start = datetime(year - 1, *shower["start"], 0, 0, 0, tzinfo=UTC)
            if shower["peak"][0] > end.month:
                peak = datetime(year - 1, *shower["peak"], 0, 0, 0, tzinfo=UTC)
        else:
            end = datetime(year + 1, *shower["end"], 23, 59, 59, tzinfo=UTC)
            if shower["peak"][0] <= end.month:
                peak = datetime(year + 1, *shower["peak"], 0, 0, 0, tzinfo=UTC)

    # Se o ciclo já terminou há algum tempo, avança para o ano seguinte
    if end < ref_dt:
        next_year = year + 1
        start = datetime(next_year, *shower["start"], 0, 0, 0, tzinfo=UTC)
        peak = datetime(next_year, *shower["peak"], 0, 0, 0, tzinfo=UTC)
        end = datetime(next_year, *shower["end"], 23, 59, 59, tzinfo=UTC)
        if end < start:
            end = datetime(next_year + 1, *shower["end"], 23, 59, 59, tzinfo=UTC)
            if shower["peak"][0] <= shower["end"][0]:
                peak = datetime(next_year + 1, *shower["peak"], 0, 0, 0, tzinfo=UTC)

    return start, peak, end


def get_next_meteor_shower():
    now = datetime.now(UTC)
    candidates = []

    for shower in METEOR_SHOWERS:
        start, peak, end = _shower_cycle_around(shower, now)
        # Prioriza chuvas ativas; caso contrário, ordena pelo próximo pico futuro
        sort_key = peak if peak >= now else end
        candidates.append((sort_key, peak, start, end, shower))

    candidates.sort(key=lambda x: x[0])
    _, peak, start, end, shower = candidates[0]
    return shower, start, end, peak