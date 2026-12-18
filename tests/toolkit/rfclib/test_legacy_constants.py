"""NEW: the two legacy identifiers that existing databases depend on. If one of these fails, an existing library is
about to go stale or split; do not "fix" the test, restore the constant."""

from __future__ import annotations

import uuid

from toolkit.rfclib.rfc_import import LEGACY_SOURCE_NAMESPACE, SOURCE_KEY, import_rfc_mirror
from toolkit.rfclib.tokenizer import LEGACY_TOKENIZER_ID, TOKENIZER_VERSION

# The id found in the real data/patroll.db (sources.source_id of "IETF RFC Editor").
REAL_SOURCE_ID = "a3cd8ff9-7fd2-52d8-a75f-fbb96a3ed2fb"


def test_the_tokenizer_id_is_the_one_stored_in_existing_indexes():
    assert LEGACY_TOKENIZER_ID == "patroll-tokenize-v1" and TOKENIZER_VERSION == LEGACY_TOKENIZER_ID


def test_the_source_namespace_derives_the_id_stored_in_existing_databases():
    assert LEGACY_SOURCE_NAMESPACE == "patroll:source:" and SOURCE_KEY == "ietf_rfc"
    assert str(uuid.uuid5(uuid.NAMESPACE_URL, f"{LEGACY_SOURCE_NAMESPACE}{SOURCE_KEY}")) == REAL_SOURCE_ID


def test_a_new_import_creates_the_same_source_id(db, tmp_path):
    from pathlib import Path
    mirror = Path(__file__).resolve().parent.parent / "fixtures" / "rfc_mirror"
    import_rfc_mirror(db, mirror, report_dir=tmp_path / "r")
    assert [r["source_id"] for r in db.query("SELECT source_id FROM sources")] == [REAL_SOURCE_ID]
