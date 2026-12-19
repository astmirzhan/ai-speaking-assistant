import os
import tempfile
from pathlib import Path

# Tests use a throwaway SQLite file, never the real database from .env.
# load_dotenv() does not override variables that are already set.
_db_file = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
# Existing route tests use deterministic demo responses unless a test opts into the API path.
os.environ["AI_MOCK"] = "1"
# The delayed-grading loop is started by hand in tests; kept recordings go to a temp folder.
os.environ["QUEUE_INTERVAL_MIN"] = "0"
# Tests run in demo mode but still check the AI limits, so demo calls are counted here.
os.environ["AI_COUNT_MOCK_USAGE"] = "1"
os.environ["PENDING_AUDIO_DIR"] = str(_db_file.parent / "pending")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def user_client():
    """A logged-in student who has agreed to voice recording."""
    from uuid import uuid4

    with TestClient(app) as test_client:
        email = f"student-{uuid4().hex[:8]}@example.com"
        response = test_client.post(
            "/register",
            data={"email": email, "password": "secret123", "password2": "secret123", "consent": "true"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        test_client.email = email
        yield test_client
