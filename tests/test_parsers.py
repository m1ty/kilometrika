"""Регрессионные тесты парсеров — самое хрупкое место проекта.

Фикстуры имитируют вендорские особенности:
- garmin_run.tcx — полные данные (HR, DistanceMeters, TPX Speed)
- huawei_run.tcx — «голый» экспорт Health: только GPS и высота
- strava_ride.gpx — GPX с пульсом/каденсом в gpxtpx-расширениях
- broken.tcx — мусор
"""
import codecs
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from parser import parse_activity, sport_category  # noqa: E402

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("sport,expected", [
    ("Бег на улице", "run"), ("Running", "run"), ("jogging", "run"),
    ("Езда на велосипеде", "bike"), ("Biking", "bike"), ("Cycling", "bike"), ("Ride", "bike"),
    ("Ходьба", "other"), ("Плавание", "other"), (None, "other"), ("", "other"),
    # ключ — только в начале слова: название трека не должно давать ложных срабатываний
    ("Walk in Brunswick", "other"), ("Великий Новгород", "other"), ("Stride", "other"),
    ("VirtualRide", "bike"), ("TrailRun", "run"), ("EBikeRide", "bike"),
    ("trail_running", "run"), ("Вечерняя пробежка", "run"), ("На велике", "bike"),
    ("Велопрогулка", "bike"), ("Morning Run", "run"),
])
def test_sport_category(sport, expected):
    assert sport_category(sport) == expected


def test_garmin_full_tcx():
    a = parse_activity(str(FIX / "garmin_run.tcx"))
    assert a.sport == "Running"
    assert a.category == "run"
    assert a.calories == 88
    # tcxreader считает hr_avg/max по трекпоинтам, а не по сводке Lap
    assert a.hr_avg == pytest.approx(145.6, abs=1)
    assert a.hr_max == 149
    assert len(a.trackpoints) == 60
    # родные значения не перетираются fallback'ом
    assert a.trackpoints[10].distance is not None
    assert a.trackpoints[10].speed == pytest.approx(2.8, abs=0.5)
    assert a.trackpoints[10].hr is not None
    assert a.duration_s == pytest.approx(295, abs=1)
    assert a.start_time.tzinfo is not None, "start_time обязан быть aware-UTC"


def test_huawei_degraded_tcx_haversine_fallback():
    a = parse_activity(str(FIX / "huawei_run.tcx"))
    assert a.category == "run"                     # русское название распознано
    assert a.hr_avg is None and a.hr_max is None   # пульса нет — не выдумываем
    tp = a.trackpoints[30]
    assert tp.distance is not None and tp.distance > 0
    assert tp.speed is not None and 0.5 < tp.speed < 10
    dists = [t.distance for t in a.trackpoints]
    assert dists == sorted(dists), "накопленная дистанция монотонна"
    assert a.trackpoints[-1].distance == pytest.approx(a.distance_m, rel=0.05)
    assert a.start_time.tzinfo is not None


def test_strava_gpx_extensions():
    a = parse_activity(str(FIX / "strava_ride.gpx"))
    assert a.category == "bike"                    # <type>cycling</type>
    assert a.hr_avg is not None and 120 < a.hr_avg < 140
    tp = a.trackpoints[20]
    assert tp.hr is not None
    assert tp.cadence == 88
    assert tp.distance is not None                 # GPX без дистанции -> хаверсин
    assert a.distance_m > 0 and a.duration_s == pytest.approx(295, abs=1)
    assert a.start_time.tzinfo is not None


def test_broken_file_raises():
    with pytest.raises(Exception):
        parse_activity(str(FIX / "broken.tcx"))


def test_unsupported_extension_rejected():
    with pytest.raises(ValueError, match="unsupported format"):
        parse_activity("/tmp/whatever.fit")


def test_gpx_route_without_timestamps(tmp_path):
    """AllTrails и подобные экспортируют маршруты без <time>: дистанция
    считается по координатам, дата и длительность отсутствуют."""
    gpx = tmp_path / "route.gpx"
    gpx.write_text(
        '<?xml version="1.0"?><gpx version="1.1" creator="AllTrails.com" '
        'xmlns="http://www.topografix.com/GPX/1/1"><trk>'
        '<name><![CDATA[Бег по Битце]]></name><trkseg>'
        '<trkpt lat="55.6088" lon="37.5741"><ele>200</ele></trkpt>'
        '<trkpt lat="55.6098" lon="37.5741"><ele>210</ele></trkpt>'
        '<trkpt lat="55.6108" lon="37.5741"><ele>205</ele></trkpt>'
        '</trkseg></trk></gpx>', encoding="utf-8")
    act = parse_activity(str(gpx))
    assert act.start_time is None and act.duration_s == 0.0
    assert 200 < act.distance_m < 250          # 2 шага по ~111 м
    assert act.category == "run"               # по названию трека
    assert len(act.trackpoints) == 3
    assert act.trackpoints[-1].distance == act.distance_m


def test_gpx_non_utf8_encoding_and_bom(tmp_path):
    """Кодировку берём из XML-пролога, а не считаем файл заведомо UTF-8."""
    body = ('<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
            '<trk><name>Пробежка</name><trkseg>'
            '<trkpt lat="55.60" lon="37.57"><time>2026-07-10T06:00:00Z</time></trkpt>'
            '<trkpt lat="55.61" lon="37.57"><time>2026-07-10T06:05:00Z</time></trkpt>'
            '</trkseg></trk></gpx>')
    cp = tmp_path / "cp1251.gpx"
    cp.write_bytes(('<?xml version="1.0" encoding="windows-1251"?>' + body).encode("cp1251"))
    assert parse_activity(str(cp)).category == "run"
    bom = tmp_path / "bom.gpx"
    bom.write_bytes(codecs.BOM_UTF8 + ('<?xml version="1.0" encoding="UTF-8"?>' + body).encode())
    assert parse_activity(str(bom)).category == "run"


def _gpx(tmp_path, name, body):
    p = tmp_path / name
    p.write_text('<?xml version="1.0"?><gpx version="1.1" creator="t" '
                 'xmlns="http://www.topografix.com/GPX/1/1">' + body + '</gpx>',
                 encoding="utf-8")
    return str(p)


def test_gpx_segments_not_joined(tmp_path):
    """Два сегмента по ~111 м, между ними ~11 км и час паузы: скорость на
    стыке (~3 м/с) ниже порога скачков, поэтому разрыв обязан давать сегмент."""
    def seg(lat, hh):
        return ('<trkseg>'
                f'<trkpt lat="{lat}" lon="37.57"><time>2026-07-10T{hh}:00:00Z</time></trkpt>'
                f'<trkpt lat="{lat + 0.001}" lon="37.57"><time>2026-07-10T{hh}:00:40Z</time></trkpt>'
                '</trkseg>')
    a = parse_activity(_gpx(tmp_path, "segs.gpx",
                            f'<trk><name>Run</name>{seg(55.60, "06")}{seg(55.70, "07")}</trk>'))
    assert 200 < a.distance_m < 250, a.distance_m
    assert [t.seg for t in a.trackpoints] == [0, 0, 1, 1]
    assert a.trackpoints[2].speed is None          # на стыке скорости нет


def test_gpx_partial_timestamps_keep_points(tmp_path):
    """<time> у отдельных trkpt необязателен: точка без него остаётся в
    маршруте (старт -> удалённая точка -> старт = ~222 м)."""
    a = parse_activity(_gpx(tmp_path, "mixed.gpx", '<trk><name>Run</name><trkseg>'
        '<trkpt lat="55.600" lon="37.57"><time>2026-07-10T06:00:00Z</time></trkpt>'
        '<trkpt lat="55.601" lon="37.57"></trkpt>'
        '<trkpt lat="55.600" lon="37.57"><time>2026-07-10T06:01:00Z</time></trkpt>'
        '</trkseg></trk>'))
    assert len(a.trackpoints) == 3
    assert 200 < a.distance_m < 250, a.distance_m
    assert a.duration_s == 60


def test_gpx_offset_times_normalized_to_utc(tmp_path):
    a = parse_activity(_gpx(tmp_path, "tz.gpx", '<trk><name>Run</name><trkseg>'
        '<trkpt lat="55.600" lon="37.57"><time>2026-01-01T00:30:00+02:00</time></trkpt>'
        '<trkpt lat="55.601" lon="37.57"><time>2026-01-01T00:31:00+02:00</time></trkpt>'
        '</trkseg></trk>'))
    assert a.start_time.isoformat() == "2025-12-31T22:30:00+00:00"
    assert all(t.time.utcoffset().total_seconds() == 0 for t in a.trackpoints)


def test_activity_size_limit(tmp_path, monkeypatch):
    import parser
    monkeypatch.setattr(parser, "ACTIVITY_MAX_BYTES", 100)
    with pytest.raises(ValueError, match="too large"):
        parse_activity(str(FIX / "strava_ride.gpx"))
