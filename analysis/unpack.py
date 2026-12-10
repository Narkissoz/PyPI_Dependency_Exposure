"""Expand the archived BigQuery result into one CSV per result table.

sql/full_study.sql returns one row per result table: its name and its records serialized as a
JSON array. The downloaded response is results/bigquery_export.csv; this script writes each table
to results/<name>.csv. Tables without records are skipped.
"""
import csv
import json
import re
from pathlib import Path

RESULTS = Path(__file__).resolve().parents[1]/'results'


def unpack(results=RESULTS):
    csv.field_size_limit(10_000_000)  # a single row holds a whole table
    with (results/'bigquery_export.csv').open(encoding='utf-8-sig', newline='') as source:
        for row in csv.DictReader(source):
            name = row['result_table']
            if not re.fullmatch('[a-z0-9_]+', name):  # the name becomes a file name
                raise ValueError(name)
            records = json.loads(row['records'])
            if not records:
                continue
            with (results/f'{name}.csv').open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=list(records[0]))
                writer.writeheader()
                writer.writerows(records)


if __name__ == '__main__':
    unpack()
