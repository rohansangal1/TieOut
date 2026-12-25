from tieout.config import dotenv_value, load_ai, load_qa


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


def test_qa_settings_and_the_free_model_block(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "configs").mkdir()
    text = "model: paid/reviewer\nmax_tokens: 100\nqa:\n  model: some/model:free\n  free:\n    max_tokens: 900\n"
    (tmp_path / "configs" / "ai.yaml").write_text(text)
    cfg = load_qa(tmp_path)
    assert (cfg["model"], cfg["max_tokens"]) == ("some/model:free", 900) and "free" not in cfg
    cfg = load_qa(tmp_path, model="paid/other")
    assert (cfg["model"], cfg["max_tokens"]) == ("paid/other", 100)
    assert load_ai(tmp_path)["model"] == "paid/reviewer"
