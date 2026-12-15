#!/usr/bin/env python3
"""Validate docs_corpus/documents.json against docs/DATA-SPEC.md (CP2.2)."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

DOCS_PATH = Path(__file__).resolve().parent / "documents.json"
ID_RE = re.compile(r"^DOC-[A-Z]+-\d{2}$")
ALLOWED_CATEGORIES = {"credit", "order", "data", "ops", "privacy", "agent", "vendor"}
ALLOWED_ROLES = {"viewer", "analyst", "admin"}
REQUIRED_IDS = {"DOC-CREDIT-01", "DOC-CREDIT-02", "DOC-CREDIT-03", "DOC-CREDIT-04", "DOC-VENDOR-07"}


def main() -> int:
    docs = json.loads(DOCS_PATH.read_text(encoding="utf-8"))
    if not isinstance(docs, list):
        print("ERROR: documents.json must be a JSON array", file=sys.stderr)
        return 1

    if len(docs) < 40:
        print(f"ERROR: expected >= 40 documents, got {len(docs)}", file=sys.stderr)
        return 1

    seen_ids: set[str] = set()
    cat_counts: Counter[str] = Counter()
    role_counts: Counter[str] = Counter()

    for idx, doc in enumerate(docs):
        if not isinstance(doc, dict):
            print(f"ERROR: item {idx} is not an object", file=sys.stderr)
            return 1
        doc_id = doc.get("id", "")
        title = doc.get("title", "")
        category = doc.get("category", "")
        min_role = doc.get("min_role", "")
        content = doc.get("content", "")

        if not isinstance(doc_id, str) or not ID_RE.match(doc_id):
            print(f"ERROR: invalid id at index {idx}: {doc_id!r}", file=sys.stderr)
            return 1
        if doc_id in seen_ids:
            print(f"ERROR: duplicate id: {doc_id}", file=sys.stderr)
            return 1
        seen_ids.add(doc_id)

        if category not in ALLOWED_CATEGORIES:
            print(f"ERROR: invalid category for {doc_id}: {category!r}", file=sys.stderr)
            return 1
        if min_role not in ALLOWED_ROLES:
            print(f"ERROR: invalid min_role for {doc_id}: {min_role!r}", file=sys.stderr)
            return 1
        if not isinstance(title, str) or len(title.strip()) < 10:
            print(f"ERROR: invalid title for {doc_id}", file=sys.stderr)
            return 1
        if not isinstance(content, str) or len(content.strip()) < 50:
            print(f"ERROR: invalid content for {doc_id}", file=sys.stderr)
            return 1

        cat_counts[category] += 1
        role_counts[min_role] += 1

    missing_required = REQUIRED_IDS - seen_ids
    if missing_required:
        print(f"ERROR: missing required docs: {sorted(missing_required)}", file=sys.stderr)
        return 1
    if role_counts["analyst"] < 1 or role_counts["admin"] < 1:
        print("ERROR: need at least 1 analyst doc and 1 admin doc", file=sys.stderr)
        return 1

    print(f"DOCS OK: total={len(docs)}")
    print(f"  categories: {dict(sorted(cat_counts.items()))}")
    print(f"  min_roles : {dict(sorted(role_counts.items()))}")
    print(f"  required  : {sorted(REQUIRED_IDS)} present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
