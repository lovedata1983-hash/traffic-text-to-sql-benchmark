"""Write one prompt per question to a JSONL file: {"id": ..., "prompt": ...}.

  python make_prompts.py prompts.jsonl                # column names, types and comments
  python make_prompts.py prompts.jsonl --no-comments  # column names and types only
"""
import argparse
import json
import pathlib
import re

from score import ROOT, load_questions

TEMPLATE = """You write SQL for DuckDB. These are the tables:

{schema}
Question: {question}

Return one SELECT statement and nothing else. Do not round. Give only the columns the question asks for.
Speeds in the answer are in mph and distances in miles (1 mile is 1.609344 km). Times in the question are local time.
If the tables cannot answer the question, return the single word NULL."""


def prompt(question: str, comments: bool = True) -> str:
  schema = (ROOT / 'schema.sql').read_text(encoding='utf-8')
  if not comments:
    schema = re.sub(r'\n{2,}', '\n\n', re.sub(r' *--.*', '', schema)).strip() + '\n'
  return TEMPLATE.format(schema=schema, question=question)


if __name__ == '__main__':
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument('out', type=pathlib.Path)
  p.add_argument('--no-comments', action='store_true')
  a = p.parse_args()
  lines = [json.dumps({'id': q['id'], 'prompt': prompt(q['question'], not a.no_comments)}) for q in load_questions()]
  a.out.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
  print(f'{len(lines)} prompts in {a.out}')
