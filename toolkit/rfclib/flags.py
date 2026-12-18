"""Facts about a library document's text that the import recorded and a human must check."""

from __future__ import annotations

import json
from typing import Any

from toolkit.rfclib.db import Database


def import_flags(db: Database, document_id: Any) -> list[str]:
    """metadata["import_flags"] of the document (empty for documents that are not library imports)."""
    row = db.query_one("SELECT metadata_json FROM documents WHERE document_id = ?", (str(document_id),))
    try:
        meta = json.loads((row or {}).get("metadata_json") or "{}")
    except ValueError:
        return []
    flags = meta.get("import_flags") if isinstance(meta, dict) else None
    return [f for f in flags if isinstance(f, str) and f] if isinstance(flags, list) else []
