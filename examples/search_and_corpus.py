"""Search Gallica, then download metadata, text, ALTO and an image of one view.

Usage: python examples/search_and_corpus.py [output-directory]
"""

import sys
from pathlib import Path

from gallica import Gallica

output = Path(sys.argv[1] if len(sys.argv) > 1 else "corpus-etretat")

with Gallica() as gallica:
    results = gallica.search('dc.title all "Etretat"', maximum_records=3)
    print(f"{results.total} documents")
    for record in results:
        print(record.ark, record.title)

    report = gallica.corpus(["bpt6k5738219s"]).fetch(
        output,
        text=True,
        alto=True,
        images=True,
        views=[10],
        image_width=200,
    )

for item in report.items:
    print(item.ark, item.status, len(item.artifacts), "files")
for item in report.failures:
    for failure in item.failure_details:
        print("failed:", failure.kind, failure.parameters, failure.error_type, failure.message)
if report.failures:
    sys.exit(1)
