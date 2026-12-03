from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.ingest import RawUpload  # noqa: E402


def csv_upload(name: str, text: str) -> RawUpload:
    return RawUpload(name, text.encode("utf-8"))


EVENTS_HEADER = "event_id,event_type,user_id,object_id,timestamp,value\n"
POSTBACKS_HEADER = "postback_id,click_id,status,timestamp,amount\n"
MAPPING_HEADER = "internal_id,external_id,object_name,project,status\n"


@pytest.fixture
def mapping_text() -> str:
    return (
        MAPPING_HEADER
        + "OBJ-001,EXT-1,Offer 01,Brand,active\nOBJ-002,EXT-2,Offer 02,Brand,paused\n"
    )


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app

    return TestClient(create_app(tmp_path / "test.sqlite3"))


@pytest.fixture(scope="session")
def demo_dir(tmp_path_factory):
    from scripts.generate_demo_data import generate

    out = tmp_path_factory.mktemp("demo")
    generate(out)
    return out
