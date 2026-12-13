"""Fixture validator: each named file needs front matter with name and description."""
import re
import sys

failed = 0
for path in sys.argv[1:]:
    text = open(path, encoding="utf-8").read()
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match or not re.search(r"^name:", match.group(1), re.M) or not re.search(r"^description:[ \t]*\S", match.group(1), re.M):
        print(f"FAIL {path}")
        failed = 1
sys.exit(failed)
