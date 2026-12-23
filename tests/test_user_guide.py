import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_user_guide as g  # noqa: E402

from app.constants import NAV  # noqa: E402
from app.help_content import HELP  # noqa: E402


def test_user_guide_is_up_to_date():
    assert g.TARGET.exists()
    assert g.main(["--check"]) == 0, "run python tools/build_user_guide.py"


def test_user_guide_covers_every_screen_and_topic():
    text = g.TARGET.read_text(encoding="utf-8")
    for cat in NAV:
        for item in cat.items:
            assert item.label in text, item.label
    for topic in HELP.values():
        assert f"### {topic.title}" in text
    assert "Ctrl+K" in text and "Quick start" in text


def test_readme_mentions_current_workflow():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in ("requirements-dev.txt", "python main.py", "pytest", "make_samples", "USER_GUIDE", "build.ps1", "RELEASE_CHECKLIST"):
        assert needle in readme, needle
