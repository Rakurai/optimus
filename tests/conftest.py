from pathlib import Path

import pytest

from tests.git_helpers import add_and_commit, init_repo

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    init_repo(tmp_path)
    (tmp_path / "README.md").write_text("# Test\n")
    add_and_commit("initial commit", cwd=tmp_path)
    return tmp_path


