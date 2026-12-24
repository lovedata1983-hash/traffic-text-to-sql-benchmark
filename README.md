# Text-to-SQL benchmark for traffic data: 32 questions on road segments, hourly speeds and volumes

This text-to-SQL benchmark tests whether a language model can write correct SQL on road and traffic data. It has 32 questions, checked gold SQL for DuckDB, the expected answers and a scoring script. The tables are small and **synthetic**. They have the column layout of a real traffic data product, with the same traps: UTC hours, two years in one table, missing hours and an id column that looks like the key but is not.

| Table | Rows | One row per |
|:--|--:|:--|
| `segments` | 220 | Directional road segment |
| `hourly_stats` | 86,374 | Segment, UTC date and UTC hour, with mean, harmonic mean, median and 19 percentiles |
| `aadt_segments` | 391 | Segment and year, with AADT (annual average daily traffic), 7 daily and 168 hourly volumes |
| `coverage` | 28 | Region, year and road class |

The layout follows the public documentation of TomTom's free [Traffic Stats](https://marketplace.databricks.com/details/2fef5730-7ec7-498f-bd46-e53d5eb61e53/TomTom_Traffic-Stats) and [Traffic Volumes](https://marketplace.databricks.com/details/402bfd69-8015-4d8b-8420-a1856792f9a1/TomTom_Traffic-Volumes) samples on Databricks Marketplace. The roads, speeds and volumes are invented by `generate.py`. Don't use them to learn anything about traffic.

## Who is this for?

AI engineers and data teams who let a language model write SQL on traffic data. Use it to:

- Score a model on 32 questions with checked answers
- Find the traps a model falls into, such as UTC hours and wrong keys
- Use the scoring script on your own tables

## How do I test a model?

```bash
git clone https://github.com/lovedata1983-hash/traffic-text-to-sql-benchmark.git && cd traffic-text-to-sql-benchmark
pip install -r requirements.txt
python make_prompts.py prompts.jsonl     # one prompt per question, with the schema
python score.py predictions.jsonl        # what your model wrote
```

Send each prompt to your model and save its SQL as one line per question:

```json
{"id": "Q01", "sql": "SELECT region, count(*) AS n FROM segments GROUP BY region"}
{"id": "Q30", "sql": null}
```

`null` (or the word NULL) means that the tables cannot answer the question. `examples/predictions.jsonl` is a file written by hand that shows each outcome: correct, wrong answer, SQL error and missing.

Run the prompts a second time with `--no-comments`. The difference between the two scores shows how much your model depends on column descriptions.

## What do the questions test?

| Level | Questions | Example |
|:--|--:|:--|
| Easy | 8 | How many vehicle-miles were driven on an average day in 2025, per region? |
| Medium | 13 | How fast did traffic move on Alder Freeway between 8 and 9 am, per direction? |
| Hard | 7 | How many vehicle-hours of delay did the freeway have per day? |
| No answer | 4 | How many vehicles were counted on September 10? (The volumes are estimates for a typical week) |

Each question with an answer also has a **wrong query**: one that runs without an error and returns a believable wrong number. A few of them:

| Question | Right | Wrong query | Mistake |
|:--|--:|--:|:--|
| Q09: speed at 8 am, northbound | 23.4 mph | 66.9 mph | Reads `hour_utc` as local time |
| Q06: vehicle-miles a day in `synthetic_west` | 2.97 million | 5.84 million | Adds up two years |
| Q24: vehicle-miles in the busiest H3 cell | 204,136 | 408,271 | Joins before totaling per cell |
| Q19: freeway speed at 5 pm, weighted by volume | 37.6 mph | 39.4 mph | Joins on `segment_id` where `dseg_id` is the key |
| Q14: vehicles on Friday, 5 to 6 pm | 8,372 | 6,134 | Counts the days from Sunday |

None of these mistakes gives an SQL error. That is why the scorer compares answers and not only whether a query runs.

## How is an answer scored?

- The scorer runs the gold query and the model's query and compares the rows.
- Numbers may differ by 0.1%. Ids and text must be equal.
- Column names, column order and extra columns do not matter. Row order counts only when the question asks for a ranking.
- A question without an answer is correct only when the model says so.
- Model SQL runs in memory, one SELECT at a time, with a limit of 30 seconds and without access to files or the network.

With 32 questions, one question moves the score by 3 points. Compare models on the list of wrong answers. Run each model more than once before you trust a small difference.

## How do I know that the gold answers are right?

`python verify.py` runs three checks. The GitHub workflow repeats them:

1. Each of the 28 answers is calculated a second time in pandas, without SQL. Both must agree.
2. Each wrong query must get a different answer from the gold query.
3. The gold queries must score 32 of 32 and the wrong queries 0 of 32.

The last run passed all three. The answers are in `expected/answers.json`.

## Use it on your own tables

Questions are in `questions.yaml`. Add an entry with a `gold` query, a `wrong` query and the reason, then add a method with the same id to the `Reference` class in `verify.py`. To change the data, edit `generate.py` and run it again. The seed is fixed, so the same code gives the same tables.

To run the queries on the real samples, install both listings in Databricks and translate the dialect. Spark counts array positions from 0 with `[ ]` and from 1 with `element_at`. It converts time with `from_utc_timestamp`. TomTom's own notebooks are in [tomtom-data-examples](https://github.com/tomtom-international/tomtom-data-examples).

## Limits

- The data is small, so a slow query still passes.
- The question texts define each measure, such as jammed or delay. Real users rarely do that.
- The questions are in English and the gold SQL is in DuckDB's dialect.
- Four tables is less than most warehouses have. Finding the right table is not tested.

## Run the tests

```bash
pip install -r requirements-dev.txt
python verify.py
pytest
```

The code, questions and synthetic tables are under the Apache License 2.0 (see [DATA_LICENSE.md](DATA_LICENSE.md)).

## Documentation and related resources

- [DuckDB documentation](https://duckdb.org/docs/stable/)
- [TomTom Traffic Stats data schema](https://docs.tomtom.com/traffic-stats/documentation/batch/data-schema?utm_source=github&utm_medium=referral&utm_content=traffic-text-to-sql-benchmark)
- [TomTom example notebooks for traffic and map data](https://github.com/tomtom-international/tomtom-data-examples)
- [maps-mcp-agent-eval: how well agents use location tools](https://github.com/lovedata1983-hash/maps-mcp-agent-eval)
- [traffic-data-schemas: keys, joins and known traps of 13 road and traffic tables](https://github.com/lovedata1983-hash/traffic-data-schemas)
- [road-data-mcp-server: US traffic counts, fatal crashes and commuting flows as tools for an agent](https://github.com/lovedata1983-hash/road-data-mcp-server)
