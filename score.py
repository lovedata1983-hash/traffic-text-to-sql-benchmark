"""Score SQL written by a model against the gold answers.

  python score.py predictions.jsonl [--out report.json]

Each line of predictions.jsonl is {"id": "Q01", "sql": "SELECT ..."}. Use null or the word NULL for sql when the question
cannot be answered from the tables. A code fence around the SQL is removed. Two answers are equal when they have the same rows: numbers may differ by 0.1%, column names and
column order do not matter, extra columns are allowed and row order counts only for questions marked ordered.
"""
import argparse
import datetime
import decimal
import itertools
import json
import pathlib
import re
import sys
import threading

import duckdb
import yaml

ROOT = pathlib.Path(__file__).parent
TABLES = ['segments', 'hourly_stats', 'aadt_segments', 'coverage']
REL_TOL, ABS_TOL = 1e-3, 1e-6
MAX_ROWS = 10_000


def load_questions(path: pathlib.Path = ROOT / 'questions.yaml') -> list[dict]:
  return yaml.safe_load(path.read_text(encoding='utf-8'))


def connect(data: pathlib.Path = ROOT / 'data') -> duckdb.DuckDBPyConnection:
  """Tables in memory. After this the connection can't reach files, the network or other settings."""
  con = duckdb.connect()
  for t in TABLES:
    con.execute(f"CREATE TABLE {t} AS SELECT * FROM read_parquet('{(data / f'{t}.parquet').as_posix()}')")
  con.execute("LOAD icu; SET TimeZone = 'UTC'; SET enable_external_access = false; SET lock_configuration = true")
  return con


def clean(sql: str | None) -> str | None:
  if sql is None:
    return None
  fenced = re.search(r'```(?:sql)?\s*(.*?)```', sql, re.S | re.I)
  sql = (fenced[1] if fenced else sql).strip()
  return None if sql.rstrip(';').strip().upper() in ('', 'NULL') else sql


def run(con: duckdb.DuckDBPyConnection, sql: str, timeout: float = 30) -> list[tuple]:
  statements = duckdb.extract_statements(sql)
  if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
    raise ValueError('only one SELECT statement is allowed')
  cur = con.cursor()
  timer = threading.Timer(timeout, cur.interrupt)
  timer.start()
  try:
    rows = cur.execute(sql).fetchmany(MAX_ROWS + 1)
  finally:
    timer.cancel()
  if len(rows) > MAX_ROWS:
    raise ValueError(f'more than {MAX_ROWS:,} rows')
  return rows


def plain(v):
  if isinstance(v, decimal.Decimal):
    return float(v)
  if isinstance(v, datetime.datetime) and v.time() == datetime.time(0):
    return v.date().isoformat()
  if isinstance(v, (datetime.date, datetime.datetime)):
    return v.isoformat()
  return v


def same(a, b) -> bool:
  if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None or isinstance(a, str) or isinstance(b, str):
    return a == b
  if isinstance(a, (int, float)) and isinstance(b, (int, float)):
    # ids are too large for a relative tolerance: any two of them would be equal
    if isinstance(a, int) and isinstance(b, int) and abs(a) > 1e12:
      return a == b
    return abs(a - b) <= max(REL_TOL * abs(a), ABS_TOL)
  return a == b


def rows_match(gold: list[tuple], pred: list[tuple], ordered: bool) -> bool:
  if ordered:
    return all(all(same(g, p) for g, p in zip(x, y, strict=True)) for x, y in zip(gold, pred, strict=True))
  left = list(pred)
  for g in gold:
    i = next((i for i, p in enumerate(left) if all(same(a, b) for a, b in zip(g, p, strict=True))), None)
    if i is None:
      return False
    left.pop(i)
  return True


def equal(gold: list[tuple], pred: list[tuple], ordered: bool = False) -> bool:
  gold, pred = [[tuple(plain(v) for v in r) for r in rows] for rows in (gold, pred)]
  if len(gold) != len(pred):
    return False
  if not gold:
    return True
  n, m = len(gold[0]), len(pred[0])
  if m < n:
    return False
  # only try columns that hold the values of the gold column, so wide answers stay fast
  options = [[j for j in range(m) if rows_match([(g[i],) for g in gold], [(p[j],) for p in pred], ordered)] for i in range(n)]
  return any(len(set(c)) == n and rows_match(gold, [tuple(p[j] for j in c) for p in pred], ordered) for c in itertools.product(*options))


def score(con: duckdb.DuckDBPyConnection, questions: list[dict], predictions: dict[str, str | None]) -> dict:
  details = []
  for q in questions:
    sql, note = clean(predictions.get(q['id'])), ''
    if q['id'] not in predictions:
      outcome = 'missing'
    elif 'gold' not in q:
      outcome = 'correct' if sql is None else 'wrong'
      note = '' if sql is None else 'answered a question the tables cannot answer'
    elif sql is None:
      outcome, note = 'wrong', 'said there is no answer'
    else:
      try:
        outcome = 'correct' if equal(run(con, q['gold']), run(con, sql), q.get('ordered', False)) else 'wrong'
      except (duckdb.Error, ValueError) as e:
        outcome, note = 'error', str(e).split('\n')[0]
    details.append({'id': q['id'], 'level': q['level'], 'skills': q['skills'], 'outcome': outcome, 'note': note})
  count = lambda rows: {'correct': sum(d['outcome'] == 'correct' for d in rows), 'questions': len(rows)}  # noqa: E731
  levels = list(dict.fromkeys(d['level'] for d in details))
  skills = sorted({s for d in details for s in d['skills']})
  return {**count(details), 'errors': sum(d['outcome'] == 'error' for d in details), 'missing': sum(d['outcome'] == 'missing' for d in details),
          'by_level': {x: count([d for d in details if d['level'] == x]) for x in levels}, 'by_skill': {x: count([d for d in details if x in d['skills']]) for x in skills}, 'details': details}


def main() -> None:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('predictions', type=pathlib.Path)
  p.add_argument('--out', type=pathlib.Path)
  a = p.parse_args()
  lines = [json.loads(x) for x in a.predictions.read_text(encoding='utf-8').splitlines() if x.strip()]
  unknown = {x['id'] for x in lines} - {q['id'] for q in load_questions()}
  if unknown:
    sys.exit(f'unknown question ids: {sorted(unknown)}')
  report = score(connect(), load_questions(), {x['id']: x['sql'] for x in lines})
  print(f"{report['correct']} of {report['questions']} correct, {report['errors']} with an SQL error, {report['missing']} missing")
  for level, c in report['by_level'].items():
    print(f"  {level}: {c['correct']} of {c['questions']}")
  for d in report['details']:
    if d['outcome'] != 'correct':
      print(f"  {d['id']} {d['outcome']} {d['note']}".rstrip())
  if a.out:
    a.out.write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
  main()
