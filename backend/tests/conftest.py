"""Point every test at a throw-away SQLite database.

`backend.app.main` builds a module-level `AutonomyService` that persists each
mutation. Without this patch the integration tests wrote through that shared
singleton into `backend/app/database/missions.db`, leaving phantom `running`
rows behind after the process exited. Those rows had no executor, so on the
next boot they rehydrated as permanently "executing" runs and locked the
Autonomy Runs page forever.

Patching `mission_store.DB_PATH` here (before any test module imports
`backend.app.main`) keeps mission history in production untouched while the
suite still exercises the real persistence code.
"""

from pathlib import Path
import tempfile

from backend.app.database import mission_store

_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="memory-relay-tests-"))
mission_store.DB_PATH = _TEST_DB_DIR / "missions.db"
