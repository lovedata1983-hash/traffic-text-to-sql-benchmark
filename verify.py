"""Run the gold queries, check each answer against a second calculation in pandas and write expected/answers.json.

  python verify.py

It also runs the wrong query of each question and checks that the scorer rejects it.
"""
import datetime as dt
import json
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from score import ROOT, connect, equal, load_questions, plain, run, score

MILE = 1609.344
DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


class Reference:
  """The same questions in pandas and numpy, written without looking at SQL results. Each method returns rows."""

  def __init__(self):
    s, h, v, c = (pd.read_parquet(ROOT / 'data' / f'{t}.parquet') for t in ['segments', 'hourly_stats', 'aadt_segments', 'coverage'])
    parts = []
    for zone, g in h.merge(s.drop(columns=['tile_id', 'map_version']), on='dseg_id', validate='many_to_one').groupby('time_zone'):
      utc = pd.to_datetime(g['observation_date']) + pd.to_timedelta(g['hour_utc'], unit='h')
      local = utc.dt.tz_localize('UTC').dt.tz_convert(ZoneInfo(zone))
      parts.append(g.assign(day=local.dt.date, hour=local.dt.hour, dow=local.dt.day_of_week))
    self.h = pd.concat(parts)
    self.s, self.v, self.c = s, v, c
    self.v25 = v[v['vintage_year'] == 2025].copy()
    self.hours = np.array(self.v25['aadt_by_day_hour'].tolist())  # one row per segment, 168 columns
    self.h['verified'] = self.h['has_verified_speed'].astype(bool)

  def hv(self):
    """Hourly rows with the 2025 volume of that hour of the week."""
    week = self.v25[['segment_id', 'aadt_by_day_hour']].rename(columns={'segment_id': 'dseg_id'})
    x = self.h.merge(week, on='dseg_id', validate='many_to_one')
    return x.assign(vehicles=[a[d * 24 + h] for a, d, h in zip(x['aadt_by_day_hour'], x['dow'], x['hour'], strict=True)])

  def road(self, region, name, **where):
    x = self.h[(self.h['region'] == region) & (self.h['street_name'] == name)]
    for k, value in where.items():
      x = x[x[k] == value]
    return x

  @staticmethod
  def space_mean_mph(x):
    return x['length_m'].sum() / (x['length_m'] / x['harmonic_speed_kph']).sum() / 1.609344

  @staticmethod
  def rows(series):
    return [(k, v) for k, v in series.items()]

  def q01(self):
    return self.rows(self.s['region'].value_counts())

  def q02(self):
    return self.rows(self.s.groupby('region')['length_m'].sum() / MILE)

  def q03(self):
    return [(self.s.loc[self.s['region'] == 'synthetic_west', 'has_verified_speed'].mean(),)]

  def q04(self):
    return [(int((self.s['has_verified_speed'] & (self.s['speed_limit_kph'] / 1.609344 >= 60)).sum()),)]

  def q05(self):
    x = self.v25[self.v25['region'] == 'synthetic_west'].nlargest(5, 'aadt')
    return list(zip(x['segment_id'].tolist(), x['aadt'].tolist(), strict=True))

  def q06(self):
    return self.rows((self.v25['aadt'] * self.v25['length_m'] / MILE).groupby(self.v25['region']).sum())

  def q07(self):
    """From the two base tables, not from the coverage table."""
    return self.rows(100 * self.v25.groupby('region')['length_m'].sum() / self.s.groupby('region')['length_m'].sum())

  def q08(self):
    return [(100 * self.h['speed_percentiles_kph'].isna().mean(),)]

  def q09(self):
    x = self.road('synthetic_west', 'Alder Freeway', day=dt.date(2025, 9, 9), hour=8)
    return [(b, self.space_mean_mph(g)) for b, g in x.groupby('bearing_deg')]

  def q10(self):
    x = self.road('synthetic_west', 'Alder Freeway')
    x = x[(x['day'] >= dt.date(2025, 9, 8)) & (x['day'] <= dt.date(2025, 9, 12))]
    return [min(((h, self.space_mean_mph(g)) for h, g in x.groupby('hour')), key=lambda r: r[1])]

  def in_week(self, x):
    return x[(x['day'] >= dt.date(2025, 9, 8)) & (x['day'] <= dt.date(2025, 9, 14))]

  def q11(self):
    x = self.in_week(self.h[(self.h['region'] == 'synthetic_central') & self.h['verified']])
    return [(int((x['harmonic_speed_kph'] / x['speed_limit_kph'] < .6).sum()),)]

  def q12(self):
    x = self.h[self.h['verified'] & self.h['speed_percentiles_kph'].notna()]
    over = (x['speed_percentiles_kph'].str[16] - x['speed_limit_kph']) / 1.609344 >= 5
    return self.rows(100 * over.groupby(x['region']).mean())

  def q13(self):
    x = self.h[(self.h['region'] == 'synthetic_west') & (self.h['day'] == dt.date(2025, 9, 10))]
    s = self.s[self.s['region'] == 'synthetic_west']
    return [(frc, 100 * len(x[x['frc'] == frc]) / (24 * n)) for frc, n in s['frc'].value_counts().items()]

  def q14(self):
    west = (self.v25['region'] == 'synthetic_west').to_numpy()
    top = np.argmax(np.where(west, self.v25['aadt'], 0))
    return [(int(self.hours[top].reshape(7, 24)[4, 17]),)]

  def q15(self):
    miles = self.hours * self.v25['length_m'].to_numpy()[:, None]
    night = np.isin(np.arange(168) % 24, [22, 23, 0, 1, 2, 3, 4])
    frc = self.v25['frc'].to_numpy()
    return [(int(f), 100 * miles[frc == f][:, night].sum() / miles[frc == f].sum()) for f in np.unique(frc)]

  def q16(self):
    x = self.v25[self.v25['region'] == 'synthetic_central']
    per_day = np.array(x['aadt_by_day'].tolist()).T @ x['length_m'].to_numpy() / MILE
    return [(DAYS[per_day.argmax()], per_day.max())]

  def q17(self):
    w = self.v.assign(vm=self.v['aadt'] * self.v['length_m']).pivot(index=['region', 'segment_id'], columns='vintage_year', values='vm').dropna()
    t = w.groupby('region').sum()
    return self.rows(100 * (t[2025] / t[2024] - 1))

  def q18(self):
    x = self.s[~self.s['dseg_id'].isin(self.v25['segment_id'])]
    return self.rows(x['frc'].value_counts())

  def q19(self):
    x = self.hv()
    x = x[(x['region'] == 'synthetic_west') & (x['day'] == dt.date(2025, 9, 10)) & (x['hour'] == 17)]
    return [(f, np.average(g['median_speed_kph'], weights=g['vehicles']) / 1.609344) for f, g in x.groupby('frc')]

  def q20(self):
    x = self.s[self.s['street_name'].isna()]
    return [(len(x), x['length_m'].sum() / MILE)]

  def q21(self):
    x = self.road('synthetic_central', 'Birch Freeway', day=dt.date(2025, 9, 11), bearing_deg=90)
    return [(h, (g['length_m'] * 60 / (1000 * g['harmonic_speed_kph'])).sum()) for h, g in x.groupby('hour') if h in (3, 8)]

  def q22(self):
    x = self.hv()
    x = self.in_week(x[(x['region'] == 'synthetic_west') & (x['street_name'] == 'Alder Freeway') & x['verified']])
    x = x[(x['dow'] < 5) & (x['harmonic_speed_kph'] < x['speed_limit_kph'])]
    return [(((1 / x['harmonic_speed_kph'] - 1 / x['speed_limit_kph']) * x['length_m'] / 1000 * x['vehicles']).sum() / 5,)]

  def q23(self):
    x = self.hv()
    x = self.in_week(x[x['verified'] & x['speed_percentiles_kph'].notna()])
    share = (np.array(x['speed_percentiles_kph'].tolist()) > x['speed_limit_kph'].to_numpy()[:, None]).sum(axis=1) / 20
    x = x.assign(all=x['vehicles'] * x['length_m'], over=share * x['vehicles'] * x['length_m'])
    t = x.groupby('region')[['all', 'over']].sum()
    return self.rows(100 * t['over'] / t['all'])

  def q24(self):
    v = self.v25[self.v25['region'] == 'synthetic_west']
    top = (v['aadt'] * v['length_m'] / MILE).groupby(v['h3_r9']).sum().nlargest(3)
    x = self.h[(self.h['day'] == dt.date(2025, 9, 10)) & (self.h['hour'] == 8)]
    return [(cell, vm, np.average(g['median_speed_kph'], weights=g['length_m']) / 1.609344) for cell, vm in top.items() for g in [x[x['h3_r9'] == cell]]]

  def q25(self):
    x = self.road('synthetic_west', 'Alder Freeway', hour=17)
    x = x[(x['dow'] < 5) & (x['day'] != dt.date(2025, 9, 1)) & (x['day'] <= dt.date(2025, 9, 19)) & (x['day'] >= dt.date(2025, 9, 1))]
    return [max(((d, self.space_mean_mph(g)) for d, g in x.groupby('day')), key=lambda r: r[1])]

  def q26(self):
    x = self.in_week(self.h)
    seen = set(zip(x['dseg_id'], x['dow'] * 24 + x['hour'], strict=True))
    miles = self.hours * self.v25['length_m'].to_numpy()[:, None]
    gap = np.array([[(i, k) not in seen for k in range(168)] for i in self.v25['segment_id']])
    frc = self.v25['frc'].to_numpy()
    return [(int(f), 100 * (miles * gap)[frc == f].sum() / miles[frc == f].sum()) for f in np.unique(frc)]

  def q27(self):
    x = self.road('synthetic_central', 'Cedar Parkway', day=dt.date(2025, 9, 16))
    t = (x['length_m'] / x['harmonic_speed_kph']).groupby([x['bearing_deg'], x['hour']]).sum().unstack()
    return self.rows(t[17] / t[12])

  def q28(self):
    west = (self.v25['region'] == 'synthetic_west').to_numpy()
    total = self.hours[west].T @ self.v25.loc[west, 'length_m'].to_numpy() / MILE
    return [(DAYS[i // 24], int(i % 24), total[i]) for i in np.argsort(-total)[:3]]


def native(v):
  return v.item() if isinstance(v, np.generic) else v


def complete(ref: Reference) -> list[str]:
  """Whole-road questions only make sense when every segment of the road has a row in that hour."""
  out = []
  for region, name, day, hours in [('synthetic_west', 'Alder Freeway', dt.date(2025, 9, 9), [8]), ('synthetic_central', 'Birch Freeway', dt.date(2025, 9, 11), [3, 8]), ('synthetic_central', 'Cedar Parkway', dt.date(2025, 9, 16), [12, 17])]:
    n = len(ref.s[(ref.s['region'] == region) & (ref.s['street_name'] == name)])
    for hour in hours:
      x = ref.road(region, name, day=day, hour=hour)
      if name == 'Birch Freeway':
        x, n = x[x['bearing_deg'] == 90], len(ref.s[(ref.s['region'] == region) & (ref.s['street_name'] == name) & (ref.s['bearing_deg'] == 90)])
      if len(x) != n:
        out.append(f'{name} {day} {hour}h: {len(x)} of {n} segments')
  return out


def main() -> int:
  con, ref, questions = connect(), Reference(), load_questions()
  failed = complete(ref)
  answers = []
  for q in questions:
    if 'gold' not in q:
      answers.append({'id': q['id'], 'answer': None})
      continue
    cur = con.execute(q['gold'])
    names, rows = [d[0] for d in cur.description], cur.fetchall()
    ordered = q.get('ordered', False)
    second = [tuple(native(v) for v in r) for r in getattr(ref, q['id'].lower())()]
    if not rows or not equal(rows, second, ordered):
      failed.append(f"{q['id']}: SQL gives {rows[:3]} and pandas gives {second[:3]}")
    if equal(rows, run(con, q['wrong']), ordered):
      failed.append(f"{q['id']}: the wrong query gives the right answer")
    answers.append({'id': q['id'], 'columns': names, 'rows': sorted(([plain(v) for v in r] for r in rows), key=str) if not ordered else [[plain(v) for v in r] for r in rows]})
  (ROOT / 'expected').mkdir(exist_ok=True)
  (ROOT / 'expected' / 'answers.json').write_text('[\n' + ',\n'.join(json.dumps(a) for a in answers) + '\n]\n', encoding='utf-8', newline='\n')
  gold = score(con, questions, {q['id']: q.get('gold') for q in questions})
  wrong = score(con, questions, {q['id']: q.get('wrong', 'SELECT 1') for q in questions})
  print(f"{len(questions)} questions, gold scores {gold['correct']}, wrong queries score {wrong['correct']}, {len(failed)} problem(s)")
  for f in failed:
    print('  ', f)
  return int(bool(failed) or gold['correct'] != len(questions) or wrong['correct'] != 0)


if __name__ == '__main__':
  sys.exit(main())
