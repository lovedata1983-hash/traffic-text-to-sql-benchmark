import json
import re

import duckdb
import pytest

import verify
from make_prompts import prompt
from score import ROOT, TABLES, clean, connect, equal, load_questions, run, score

QUESTIONS = load_questions()


@pytest.fixture(scope='module')
def con():
  return connect()


def test_questions_are_complete():
  assert len({q['id'] for q in QUESTIONS}) == len(QUESTIONS)
  for q in QUESTIONS:
    assert q['question'] and q['skills'] and q['level'] in ('easy', 'medium', 'hard', 'no answer')
    assert ('gold' in q) == ('wrong' in q) == ('why_wrong' in q) == ('why_no_answer' not in q) == (q['level'] != 'no answer')


def test_pandas_agrees_and_wrong_queries_fail():
  before = (ROOT / 'expected' / 'answers.json').read_text(encoding='utf-8')
  assert verify.main() == 0
  old, new = json.loads(before), json.loads((ROOT / 'expected' / 'answers.json').read_text(encoding='utf-8'))
  for a, b in zip(old, new, strict=True):
    assert a['id'] == b['id'] and equal([tuple(r) for r in a.get('rows', [])], [tuple(r) for r in b.get('rows', [])])


def test_schema_file_matches_the_data(con):
  ddl = duckdb.connect()
  ddl.execute((ROOT / 'schema.sql').read_text(encoding='utf-8'))
  for t in TABLES:
    columns = [[r[:2] for r in c.execute(f'DESCRIBE {t}').fetchall()] for c in (ddl, con)]
    assert columns[0] == columns[1], t


def test_comparison_rules():
  gold = [('a', 10.0), ('b', 20.0)]
  assert equal(gold, [(20.001, 'b'), (10.0, 'a')])                  # order of rows and columns, small difference
  assert equal(gold, [('x', 'a', 10.0), ('y', 'b', 20.0)])          # an extra column
  assert equal(gold, [(*range(40), 'a', 10.0), (*range(40), 'b', 20.0)])  # many extra columns
  assert not equal(gold, [('a', 20.0), ('b', 10.0)])                # right values in the wrong rows
  assert not equal(gold, gold + [('b', 20.0)])                      # a duplicate row
  assert not equal(gold, gold[::-1], ordered=True)
  assert not equal([(9000000000000000017,)], [(9000000000001000020,)])  # ids have no tolerance
  assert not equal([(1.0,)], [(None,)])


def test_unsafe_or_broken_sql_is_an_error(con):
  for sql in ['DROP TABLE segments', 'SELECT 1; SELECT 2', "SELECT * FROM read_csv('requirements.txt')", 'SELECT nope FROM segments', 'not sql']:
    with pytest.raises((ValueError, duckdb.Error)):
      run(con, sql)


def test_slow_sql_is_stopped(con):
  with pytest.raises(duckdb.Error):
    run(con, 'SELECT count(*) FROM hourly_stats a, hourly_stats b, hourly_stats c WHERE a.avg_speed_kph + b.avg_speed_kph > c.avg_speed_kph', timeout=.5)


def test_clean():
  assert clean('```sql\nSELECT 1\n```') == 'SELECT 1'
  assert clean(' null; ') is None and clean(None) is None


def test_example_predictions(con):
  lines = [json.loads(x) for x in (ROOT / 'examples' / 'predictions.jsonl').read_text(encoding='utf-8').splitlines()]
  r = score(con, QUESTIONS, {x['id']: x['sql'] for x in lines})
  outcome = {d['id']: d['outcome'] for d in r['details'] if d['outcome'] != 'missing'}
  assert outcome == {'Q01': 'correct', 'Q05': 'wrong', 'Q08': 'correct', 'Q20': 'error', 'Q29': 'wrong', 'Q30': 'correct'}


def test_prompt_never_shows_the_answer():
  for q in QUESTIONS:
    text = prompt(q['question'])
    assert q['question'] in text and q.get('gold', 'no gold') not in text
  assert '--' not in re.sub(r'\n', ' ', prompt('x', comments=False))
