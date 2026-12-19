"""Turn a `unittest -v` log into GitHub error annotations, so failures are visible without opening the raw log.

Usage: python scripts/ci_summarize.py unittest.log
Prints ::error lines (max 10) plus the final 'Ran N tests' / FAILED line. Always exits 0: it only reports.
"""
from __future__ import annotations

import re
import sys

BLOCK_RE = re.compile(r"^(?:FAIL|ERROR): .+$", re.MULTILINE)
MAX_ANNOTATIONS = 10
MAX_CHARS = 1500


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")


def summarize(log: str) -> list[str]:
    out: list[str] = []
    starts = [m.start() for m in BLOCK_RE.finditer(log)]
    for index, start in enumerate(starts[:MAX_ANNOTATIONS]):
        end = starts[index + 1] if index + 1 < len(starts) else len(log)
        block = log[start:end]
        cut = block.find("\n======")  # next separator, or the closing "Ran N tests" footer
        footer = block.find("\n----------------------------------------------------------------------\nRan ")
        stops = [c for c in (cut, footer) if c > 0]
        block = block[: min(stops)] if stops else block
        title = block.splitlines()[0][:120]
        body = block.strip()
        if len(body) > MAX_CHARS:  # keep the head (test name) and the tail (the assertion), which is what matters
            body = body[: MAX_CHARS // 3] + "\n...\n" + body[-(2 * MAX_CHARS // 3):]
        out.append(f"::error title={escape(title).replace(':', ' -')}::{escape(body)}")
    ran = re.search(r"^Ran \d+ tests? in .+$", log, re.MULTILINE)
    verdict = re.search(r"^(?:OK|FAILED)\b.*$", log, re.MULTILINE)
    if len(starts) > MAX_ANNOTATIONS:
        out.append(f"::warning::{len(starts) - MAX_ANNOTATIONS} more failures not shown")
    if ran or verdict:
        out.append(f"::notice title=unittest summary::{escape(' | '.join(m.group(0) for m in (ran, verdict) if m))}")
    return out


def main(argv: list[str]) -> int:
    try:
        with open(argv[1], encoding="utf-8", errors="replace") as handle:
            log = handle.read()
    except (IndexError, OSError):
        print("::warning::ci_summarize: no log to read")
        return 0
    lines = summarize(log)
    print("\n".join(lines) if lines else "::warning::ci_summarize: no unittest failures found in the log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
