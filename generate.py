"""Generate the synthetic road and traffic tables of the benchmark into data/.

  python generate.py

Everything here is made up: the roads, the names, the speeds and the volumes. Only the column layout follows the public
documentation of the TomTom Traffic Stats and Traffic Volumes samples. The fixed seed gives the same tables each time.
"""
import math
import pathlib
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import h3
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

OUT = pathlib.Path(__file__).parent / 'data'
FIRST, LAST = date(2025, 9, 1), date(2025, 9, 21)  # UTC dates. September 1 is Labor Day
MAP_VERSION = 'synthetic-1'
REGIONS = {'synthetic_west': ('America/Los_Angeles', -116.50, 35.20), 'synthetic_central': ('America/Chicago', -99.50, 31.50)}
# name, road class, limit in mph, vehicles per day and direction, segments per direction, compass bearing of the first direction
ROADS = [
  ('Alder Freeway', 0, 65, 96000, 8, 0), ('Birch Freeway', 0, 70, 61000, 7, 90), ('Cedar Parkway', 1, 55, 34000, 6, 0),
  ('Dogwood Avenue', 2, 45, 21000, 6, 90), ('Elm Avenue', 3, 40, 14500, 6, 0), ('Fir Street', 3, 35, 9800, 5, 90),
  ('Ginkgo Street', 4, 30, 4200, 5, 0), ('Hazel Road', 6, 30, 1300, 4, 90), (None, 7, 25, 420, 4, 0), (None, 7, 25, 260, 4, 90)]
FRC_LABEL = {0: 'Motorway', 1: 'Major road', 2: 'Other major road', 3: 'Secondary road', 4: 'Local connecting', 5: 'Local high importance', 6: 'Local road', 7: 'Minor local', 8: 'Other'}
WEEKDAY = np.array([.9, .6, .5, .6, 1.2, 2.8, 5.0, 6.6, 6.8, 5.6, 5.0, 5.1, 5.3, 5.5, 6.0, 6.7, 7.2, 7.3, 6.0, 4.6, 3.7, 3.1, 2.4, 1.5])
WEEKEND = np.array([1.9, 1.3, .9, .7, .7, 1.1, 1.9, 2.8, 4.0, 5.2, 6.3, 7.0, 7.3, 7.2, 7.0, 6.8, 6.5, 6.2, 5.5, 4.7, 4.1, 3.6, 3.0, 2.3])
DAY_FACTOR = np.array([1.00, 1.03, 1.05, 1.06, 1.10, .93, .83])


def build_segments(rng: np.random.Generator) -> list[dict]:
  rows = []
  for r, (region, (tz, lon0, lat0)) in enumerate(REGIONS.items()):
    for k, (name, frc, limit, aadt, count, bearing) in enumerate(ROADS):
      base = aadt * (1.0 if r == 0 else .72)
      for direction in (0, 1):
        for i in range(count):
          length = float(round(rng.uniform(.25, .9) * (1.6 if frc <= 1 else 1.0) * 1609.344, 1))
          dlat, dlon = length / 111320, length / (111320 * math.cos(math.radians(lat0)))
          along = i if direction == 0 else count - 1 - i
          if bearing == 0:
            a = (lon0 + .02 * k, lat0 + along * .013)
            b = (a[0], a[1] + dlat)
          else:
            a = (lon0 + along * .015, lat0 + .012 * k)
            b = (a[0] + dlon, a[1])
          if direction:
            a, b = b, a
          rows.append({
            'dseg_id': 9_000_000_000_000_000_000 + len(rows) * 1_000_003 + 17, 'frc': frc, 'speed_limit_kph': float(round(limit * 1.609344)),
            'has_verified_speed': bool(rng.random() < (.95 if frc <= 2 else .7)), 'street_name': name, 'length_m': length, 'form_of_way': 'MULTI_CARRIAGEWAY' if frc <= 1 else 'SINGLE_CARRIAGEWAY',
            'has_hov_lane': frc == 0 and k == 0, 'bearing_deg': (bearing + 180 * direction) % 360, 'is_navigable': True, 'is_under_construction': False, 'has_restricted_access': False,
            'geometry_wkt': f'LINESTRING ({a[0]:.6f} {a[1]:.6f}, {b[0]:.6f} {b[1]:.6f})', 'min_lon': round(min(a[0], b[0]), 6), 'min_lat': round(min(a[1], b[1]), 6), 'max_lon': round(max(a[0], b[0]), 6), 'max_lat': round(max(a[1], b[1]), 6),
            'h3_r9': h3.latlng_to_cell((a[1] + b[1]) / 2, (a[0] + b[0]) / 2, 9), 'time_zone': tz, 'country_iso3': 'USA', 'osm_way_ids': [], 'osm_offsets': [],
            'region': region, 'tile_id': f'synthetic_tile_{r}', 'map_version': MAP_VERSION,
            '_aadt': base * float(rng.uniform(.9, 1.1)), '_direction': direction, '_limit': limit})
  # The older id of each segment is the current id of another one. A join on the wrong column finds rows, and they are wrong.
  ids = [s['dseg_id'] for s in rows]
  for i, s in enumerate(rows):
    s['segment_id'] = ids[(i + 41) % len(ids)]
    s['new_segment_id'] = f'synthetic-{i:04d}'
  return rows


def hour_share(day: int) -> np.ndarray:
  p = WEEKDAY if day < 5 else WEEKEND
  return p / p.sum()


def build_hourly(segments: list[dict], rng: np.random.Generator) -> dict[str, list]:
  keys = ['dseg_id', 'observation_date', 'hour_utc', 'avg_speed_kph', 'harmonic_speed_kph', 'median_speed_kph', 'stddev_speed_kph', 'speed_percentiles_kph', 'tile_id', 'map_version']
  out: dict[str, list] = {k: [] for k in keys}
  quantiles = np.arange(.05, .951, .05)
  day_effect = {(region, d): float(rng.uniform(.93, 1.03)) for region in REGIONS for d in range(-1, 22)}
  for s in segments:
    zone, free = ZoneInfo(s['time_zone']), s['_limit'] * (1.02 if s['frc'] <= 1 else .93)
    for d in range((LAST - FIRST).days + 1):
      for hour in range(24):
        local = datetime(FIRST.year, FIRST.month, FIRST.day, hour, tzinfo=timezone.utc).astimezone(zone) + timedelta(days=d)
        dow = local.weekday()
        holiday = local.date() == date(2025, 9, 1)
        share = hour_share(6 if holiday else dow)[local.hour]
        seen = rng.poisson(min(s['_aadt'] * share * .012, 60))
        if seen == 0:
          continue
        slow = 0.0
        if dow < 5 and not holiday:
          # the first direction is slow in the morning, the other one in the afternoon
          morning = math.exp(-((local.hour - 8) ** 2) / 2.2)
          evening = math.exp(-((local.hour - 17) ** 2) / 3.5)
          slow = (.62 * morning + .22 * evening) if s['_direction'] == 0 else (.18 * morning + .66 * evening)
          slow *= {0: 1.0, 1: .8, 2: .6, 3: .45}.get(s['frc'], .15)
        mph = free * (1 - slow) * day_effect[(s['region'], (local.date() - FIRST).days)]
        v = np.clip(rng.normal(mph, mph * (.10 + .25 * slow), seen), 4, None) * 1.609344
        if seen == 1:
          mean = harmonic = median = float(round(v[0], 1))
          spread, pct = 0.0, None
        else:
          mean, harmonic, median = (float(round(x, 1)) for x in (v.mean(), seen / (1 / v).sum(), np.median(v)))
          spread, pct = float(round(v.std(), 1)), [float(round(x, 1)) for x in np.quantile(v, quantiles)]
        for k, value in zip(keys, [s['dseg_id'], FIRST + timedelta(days=d), hour, mean, harmonic, median, spread, pct, s['tile_id'], MAP_VERSION], strict=True):
          out[k].append(value)
  return out


def build_volumes(segments: list[dict], rng: np.random.Generator) -> list[dict]:
  rows = []
  for s in segments:
    for year in (2024, 2025):
      # busy roads always have an estimate, small ones often do not, and the second year covers more of them
      if rng.random() > {0: 1, 1: 1, 2: 1, 3: .95, 4: .9}.get(s['frc'], .5 if year == 2024 else .7):
        continue
      week = s['_aadt'] * (1.0 if year == 2025 else float(rng.uniform(.95, .99)))
      days = week * DAY_FACTOR / DAY_FACTOR.mean()
      hours = [int(round(days[d] * x)) for d in range(7) for x in hour_share(d)]
      by_day = [sum(hours[d * 24:d * 24 + 24]) for d in range(7)]
      rows.append({
        'region': s['region'], 'vintage_year': year, 'segment_id': s['dseg_id'], 'frc': s['frc'], 'frc_delivered': s['frc'], 'openlr': None, 'osm_id': None, 'gers_id': None,
        'aadt': int(round(sum(by_day) / 7)), 'aadt_by_day': by_day, 'aadt_by_day_hour': hours,
        **{k: s[k] for k in ['geometry_wkt', 'min_lon', 'min_lat', 'max_lon', 'max_lat', 'h3_r9', 'length_m']}, 'source_file': f'synthetic_{year}'})
  return rows


def build_coverage(segments: list[dict], volumes: list[dict]) -> list[dict]:
  rows = []
  for region in REGIONS:
    for year in (2024, 2025):
      for frc in sorted({s['frc'] for s in segments}):
        total = sum(s['length_m'] for s in segments if s['region'] == region and s['frc'] == frc)
        covered = sum(v['length_m'] for v in volumes if v['region'] == region and v['frc'] == frc and v['vintage_year'] == year)
        rows.append({'region': region, 'vintage_year': year, 'frc_key': f'FRC{frc}', 'frc': frc, 'frc_label': FRC_LABEL[frc], 'total_length_m': round(total, 1), 'covered_length_m': round(covered, 1),
                     'coverage_pct': round(100 * covered / total, 2), 'source_file': f'synthetic_{year}'})
  return rows


SEGMENT_SCHEMA = pa.schema([
  ('dseg_id', pa.int64()), ('segment_id', pa.int64()), ('new_segment_id', pa.string()), ('frc', pa.int32()), ('speed_limit_kph', pa.float64()), ('has_verified_speed', pa.bool_()), ('street_name', pa.string()),
  ('length_m', pa.float64()), ('form_of_way', pa.string()), ('has_hov_lane', pa.bool_()), ('bearing_deg', pa.int32()), ('is_navigable', pa.bool_()), ('is_under_construction', pa.bool_()), ('has_restricted_access', pa.bool_()),
  ('geometry_wkt', pa.string()), ('min_lon', pa.float64()), ('min_lat', pa.float64()), ('max_lon', pa.float64()), ('max_lat', pa.float64()), ('h3_r9', pa.string()), ('time_zone', pa.string()), ('country_iso3', pa.string()),
  ('osm_way_ids', pa.list_(pa.int64())), ('osm_offsets', pa.list_(pa.float64())), ('region', pa.string()), ('tile_id', pa.string()), ('map_version', pa.string())])
HOURLY_SCHEMA = pa.schema([
  ('dseg_id', pa.int64()), ('observation_date', pa.date32()), ('hour_utc', pa.int32()), ('avg_speed_kph', pa.float64()), ('harmonic_speed_kph', pa.float64()), ('median_speed_kph', pa.float64()), ('stddev_speed_kph', pa.float64()),
  ('speed_percentiles_kph', pa.list_(pa.float64())), ('tile_id', pa.string()), ('map_version', pa.string())])
VOLUME_SCHEMA = pa.schema([
  ('region', pa.string()), ('vintage_year', pa.int32()), ('segment_id', pa.int64()), ('frc', pa.int32()), ('frc_delivered', pa.int32()), ('openlr', pa.string()), ('osm_id', pa.string()), ('gers_id', pa.string()), ('aadt', pa.int64()),
  ('aadt_by_day', pa.list_(pa.int64())), ('aadt_by_day_hour', pa.list_(pa.int64())), ('geometry_wkt', pa.string()), ('min_lon', pa.float64()), ('min_lat', pa.float64()), ('max_lon', pa.float64()), ('max_lat', pa.float64()), ('h3_r9', pa.string()),
  ('length_m', pa.float64()), ('source_file', pa.string())])

COVERAGE_SCHEMA = pa.schema([
  ('region', pa.string()), ('vintage_year', pa.int32()), ('frc_key', pa.string()), ('frc', pa.int32()), ('frc_label', pa.string()), ('total_length_m', pa.float64()), ('covered_length_m', pa.float64()), ('coverage_pct', pa.float64()),
  ('source_file', pa.string())])


def main() -> None:
  rng = np.random.default_rng(20250908)
  segments = build_segments(rng)
  hourly = build_hourly(segments, rng)
  volumes = build_volumes(segments, rng)
  coverage = build_coverage(segments, volumes)
  OUT.mkdir(exist_ok=True)
  tables = {
    'segments': pa.Table.from_pylist([{f.name: s[f.name] for f in SEGMENT_SCHEMA} for s in segments], schema=SEGMENT_SCHEMA),
    'hourly_stats': pa.table(hourly, schema=HOURLY_SCHEMA),
    'aadt_segments': pa.Table.from_pylist(volumes, schema=VOLUME_SCHEMA),
    'coverage': pa.Table.from_pylist(coverage, schema=COVERAGE_SCHEMA)}
  for name, t in tables.items():
    pq.write_table(t.replace_schema_metadata({'description': 'Synthetic data. Not measured on any road.'}), OUT / f'{name}.parquet', compression='zstd', compression_level=9)
    print(f'{name}: {t.num_rows:,} rows, {(OUT / f"{name}.parquet").stat().st_size / 1e6:.2f} MB')


if __name__ == '__main__':
  main()
