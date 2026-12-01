"""Measure the real plate reader on your own photos.

    python plate_benchmark.py --images plate_samples
    python plate_benchmark.py --images plate_samples --truth plate_samples/truth.csv

Every image in the folder is read with the same code the pipeline uses. With a
truth file (two columns: file name, plate) it also reports exact matches, so you
can see how the camera and the plate size affect the result before trusting it.

The plate column accepts any form: "2594 SG", the Arabic spelling, or the
normalized key. Lines starting with # are ignored.
"""
import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import plate  # noqa: E402
import db  # noqa: E402


def read_truth(path):
    truth = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.reader(handle):
            if not row or row[0].startswith("#") or len(row) < 2:
                continue
            truth[row[0].strip()] = db.normalize_plate(row[1])
    return truth


def main():
    parser = argparse.ArgumentParser(description="Plate reader benchmark")
    parser.add_argument("--images", required=True, help="folder with plate photos")
    parser.add_argument("--truth", default=None, help="csv with file name, plate")
    parser.add_argument("--limit", type=int, default=0, help="only the first N images")
    args = parser.parse_args()

    names = sorted(
        name for name in os.listdir(args.images)
        if name.lower().endswith((".jpg", ".jpeg", ".png", ".bmp"))
    )
    if args.limit:
        names = names[: args.limit]
    if not names:
        print("no images in %s" % args.images)
        return 1

    truth = read_truth(args.truth) if args.truth else {}
    print("backend available:", plate.available())
    print("images: %s   truth file: %s" % (len(names), args.truth or "-"))
    print("")

    matched = 0
    compared = 0
    total_seconds = 0.0
    for name in names:
        path = os.path.join(args.images, name)
        started = time.time()
        result = plate.read_plate(path)
        elapsed = time.time() - started
        total_seconds += elapsed
        expected = truth.get(name)
        line = "%-28s %-9s conf=%-5s %.2fs" % (
            name,
            result.plate if result else "-",
            "%.2f" % result.confidence if result else "-",
            elapsed,
        )
        if expected:
            compared += 1
            ok = result is not None and result.plate == expected
            matched += 1 if ok else 0
            line += "   expected %-9s %s" % (expected, "OK" if ok else "MISS")
        print(line)

    print("")
    if compared:
        print("exact matches: %s/%s (%.0f%%)" % (matched, compared, 100.0 * matched / compared))
    print("average time per image: %.2fs" % (total_seconds / len(names)))
    print("note: a plate that is small in the photo (under about 90 px wide) cannot be read")
    return 0


if __name__ == "__main__":
    sys.exit(main())
