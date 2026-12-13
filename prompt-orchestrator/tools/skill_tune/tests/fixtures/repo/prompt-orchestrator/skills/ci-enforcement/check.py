"""Fixture prose gate: `check.py prose PATH...` reports em dashes."""
import sys

assert sys.argv[1] == "prose"
found = 0
for path in sys.argv[2:]:
    for number, line in enumerate(open(path, encoding="utf-8"), start=1):
        if "\u2014" in line:
            print(f"GATE prose.em-dash {path}:{number} em dash")
            found += 1
print(f"summary: {found} gate finding(s), 0 advisory finding(s)")
sys.exit(1 if found else 0)
