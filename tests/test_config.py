from tieout.config import dotenv_value


def test_dotenv_value_reads_quoted_values(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "configs").mkdir()
    (tmp_path / ".env").write_text('# comment\nSEC_USER_AGENT="Tieout research a@b.com"\nEMPTY=\n')
    assert dotenv_value("SEC_USER_AGENT", tmp_path) == "Tieout research a@b.com"
    assert dotenv_value("EMPTY", tmp_path) is None
    assert dotenv_value("MISSING", tmp_path) is None


def test_dotenv_value_allows_spaces_around_equals(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "configs").mkdir()
    (tmp_path / ".env").write_text("OPENROUTER_KEY =sk-or-abc\nOTHER = two words \n")
    assert dotenv_value("OPENROUTER_KEY", tmp_path) == "sk-or-abc"
    assert dotenv_value("OTHER", tmp_path) == "two words"
