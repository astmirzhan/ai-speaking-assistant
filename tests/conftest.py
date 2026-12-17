import os
import tempfile
from pathlib import Path

# Tests use a throwaway SQLite file, never the real database from .env.
# load_dotenv() does not override variables that are already set.
_db_file = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
# Existing route tests use deterministic demo responses unless a test opts into the API path.
os.environ["AI_MOCK"] = "1"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
