"""Audit CSV files without changing values or loading the entire file."""
import argparse
import csv
import json
import sys
from html import escape
from collections import Counter
from pathlib import Path


def audit(path, delimiter=",", missing=("",), sample_limit=5):
    """Return aggregate counts and malformed record positions, never cell values."""
    if sample_limit < 0:
        raise ValueError("sample_limit must be nonnegative")
    markers = {v.strip().casefold() for v in missing}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        header = [h.strip() for h in next(reader, [])]
        if not header:
            raise ValueError("Expected a CSV header")
        counts = Counter(h.casefold() for h in header)
        columns = [dict(position=i, name=h, duplicate=counts[h.casefold()] > 1,
                        missing=0, padded=0) for i, h in enumerate(header, 1)]
        valid = invalid = 0
        examples = []
        for index, row in enumerate(reader, 1):
            if len(row) != len(columns):
                invalid += 1
                if len(examples) < sample_limit:
                    examples.append(dict(record=index, fields=len(row)))
                continue
            valid += 1
            for col, value in zip(columns, row):
                clean = value.strip()
                col["missing"] += clean.casefold() in markers
                col["padded"] += clean != value
    return dict(valid_records=valid, malformed_records=invalid,
                malformed_examples=examples, columns=columns)


def has_issues(report):
    """Treat structural defects, missing cells and padding as quality issues."""
    return bool(report["malformed_records"] or any(
        c["duplicate"] or not c["name"] or c["missing"] or c["padded"]
        for c in report["columns"]
    ))


def render_html(report, *, failures=(), redact_headers=False):
    """Render a self-contained report with escaped headers and no row values.

    When ``redact_headers`` is true, replace source column names and required-
    column failure details in the HTML output only.
    """
    valid = report["valid_records"]
    invalid = report["malformed_records"]
    rows = []
    for c in report["columns"]:
        name = (f"Column {c['position']}" if redact_headers
                else escape(c["name"]) or "<i>Unnamed</i>")
        if c["duplicate"]:
            name += " <small>Duplicate</small>"
        pct = f'{100 * c["missing"] / valid:.1f}%' if valid else "—"
        rows.append(f'<tr><td>{c["position"]}</td><th scope="row">{name}</th>'
                    f'<td>{c["missing"]:,} ({pct})</td><td>{c["padded"]:,}</td></tr>')
    examples = "".join(f'<li>Record {r["record"]:,} has {r["fields"]} fields. '
                       f'Expected {len(rows)}.</li>' for r in report["malformed_examples"])
    detail = f"<h2>First malformed records</h2><ul>{examples}</ul>" if examples else ""
    status = "Review needed" if failures or has_issues(report) else "Checks passed"
    warnings = ""
    if failures:
        display_failures = list(failures)
        if redact_headers:
            display_failures = [
                "One or more required columns are missing"
                if message.startswith("Missing required column:") else message
                for message in display_failures
            ]
            display_failures = list(dict.fromkeys(display_failures))
        items = "".join(f"<li>{escape(message)}</li>" for message in display_failures)
        warnings = f"<h2>Unmet requirements</h2><ul>{items}</ul>"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DataSarthi · CSV audit</title>
<style>
body{{background:#f6f6f0;color:#183630;font:16px/1.6 system-ui;margin:6vh auto;padding:0 5%;max-width:860px}}
header{{border-bottom:2px solid;display:flex;justify-content:space-between;padding-bottom:12px}}
h1{{font-size:clamp(28px,5vw,46px);letter-spacing:-.04em;margin-bottom:0}}
section{{overflow:auto}}table{{background:white;width:100%;border-collapse:collapse}}
td,th{{text-align:left;padding:12px;border-bottom:1px solid #d2ded8;overflow-wrap:anywhere}}
thead{{background:#155949;color:white}}small{{color:#953e00}}p{{color:#445d56}}
</style><header><b>DataSarthi</b><span>{status}</span></header>
<h1>{valid:,} valid records · {invalid:,} malformed</h1>
{warnings}<p>{len(rows)} columns. Counts below exclude malformed records.</p>
<section><table><thead><tr><th>#</th><th>Column</th><th>Missing</th><th>Padded</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></section>{detail}
<p>Record numbers start after the header. A quoted multiline field stays in one record.</p></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--delimiter", default=",")
    parser.add_argument("--missing", action="append", default=[""])
    parser.add_argument("--html", metavar="PATH", help="Create a new offline HTML report")
    parser.add_argument("--redact-headers", action="store_true",
                        help="Hide source column names in HTML output (requires --html)")
    parser.add_argument("--fail-on-issues", action="store_true", help="Exit 1 on quality issues")
    parser.add_argument("--min-rows", type=int, default=0, metavar="N",
                        help="Require at least N valid records")
    parser.add_argument("--require-column", action="append", default=[], metavar="NAME",
                        help="Require a header name (case-insensitive, repeatable)")
    args = parser.parse_args()
    if args.redact_headers and not args.html:
        parser.error("--redact-headers requires --html")
    if args.min_rows < 0:
        parser.error("--min-rows must be nonnegative")
    required = [name.strip() for name in args.require_column]
    if "" in required:
        parser.error("--require-column cannot be blank")
    try:
        report = audit(args.file, args.delimiter, args.missing)
        failures = []
        valid = report["valid_records"]
        if valid < args.min_rows:
            failures.append(f"Expected at least {args.min_rows} valid records, found {valid}")
        if required:
            headers = {col["name"].casefold() for col in report["columns"]}
            for name in required:
                if name.casefold() not in headers:
                    failures.append(f"Missing required column: {name}")
        if args.html:
            with open(args.html, "x", encoding="utf-8") as output:
                output.write(render_html(report, failures=failures,
                                         redact_headers=args.redact_headers))
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    for message in failures:
        print(message, file=sys.stderr)
    if failures or (args.fail_on_issues and has_issues(report)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
