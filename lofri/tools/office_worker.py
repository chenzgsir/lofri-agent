"""Standalone Office artifact worker, executed with the project environment Python."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from office import OfficeError, create_document, create_slides, create_workbook  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", required=True, choices=("slides", "doc", "sheet"))
    parser.add_argument("--payload", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    payload = json.loads(Path(args.payload).read_text(encoding="utf-8"))
    try:
        if args.kind == "slides":
            data, meta = create_slides(
                title=str(payload.get("title") or ""),
                slides=list(payload.get("slides") or []),
            )
        elif args.kind == "doc":
            data, meta = create_document(
                title=str(payload.get("title") or ""),
                sections=list(payload.get("sections") or []),
            )
        else:
            data, meta = create_workbook(sheets=list(payload.get("sheets") or []))
    except OfficeError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    print(json.dumps({"ok": True, "bytes": len(data), **meta}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
