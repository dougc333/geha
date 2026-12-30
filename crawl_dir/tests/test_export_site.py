"""The read-only website must hold public documents only, and no account names."""

import json
from pathlib import Path

import pytest

from crawl_dir.src.export_site import SITE_DATA, only_public, without_people


def test_account_names_and_local_paths_are_removed():
    value = {"started_by": "ann", "approved_by": None, "pages": [{"reviewer": "bo", "source": "/home/me/geha/raw/a.pdf"}]}
    assert without_people(value, "/home/me/geha/") == {
        "started_by": "reviewer", "approved_by": None, "pages": [{"reviewer": "reviewer", "source": "raw/a.pdf"}],
    }


@pytest.mark.parametrize("label", ["internal", "contains_pii", None])
def test_a_document_that_is_not_public_stops_the_export(label):
    with pytest.raises(SystemExit):
        only_public({"id": "x", "label": label})


def test_saved_documents_are_public():
    for folder in ("run", "chunks", "approved"):
        for path in (Path(SITE_DATA) / folder).glob("*.json"):
            saved = json.loads(path.read_text(encoding="utf-8"))
            assert saved.get("run", saved)["label"] == "public", path.name
