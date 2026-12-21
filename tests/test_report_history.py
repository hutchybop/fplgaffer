import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from flask.testing import FlaskClient

import web
from utils import report_store


@pytest.fixture
def history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(web.app.config, "TESTING", True)
    monkeypatch.delitem(web.app.extensions, "fpl_account", raising=False)
    monkeypatch.setattr(requests, "get", Mock(side_effect=requests.Timeout))
    folder = tmp_path / "reports"
    folder.mkdir()
    return web.app.test_client(), folder


def test_report_deletion_requires_post_and_session_token(history: tuple) -> None:
    client, folder = history
    report = folder / "GW_1_report.txt"
    report.write_text("Archived report", encoding="utf-8")
    url = f"/delete/{report.name}"

    assert client.get(url).status_code == 405
    assert client.head(url).status_code == 405
    assert client.post(url).status_code == 400
    assert report.is_file()

    home = client.get("/").text
    token = re.search(r'name="csrf" value="([^"]+)"', home)[1]
    other: FlaskClient = web.app.test_client()
    assert other.post(url, data={"csrf": token}).status_code == 400
    assert report.is_file()

    result = client.post(url, data={"csrf": token}, follow_redirects=True)
    assert result.history[0].status_code == 303
    assert "deleted successfully" in result.text
    assert report.name not in client.get("/").text


def test_cold_history_does_not_fetch_fpl_deadline(
    history: tuple, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, folder = history
    (folder / "GW_1_report.txt").write_text("Archived report", encoding="utf-8")
    upstream = Mock(side_effect=requests.Timeout)
    monkeypatch.setattr(requests, "get", upstream)
    monkeypatch.setattr(web, "_nav_deadline_cache", {"timestamp": 0, "data": {}})

    assert "Archived report" in client.get("/report/GW_1_report.txt").text
    assert "Transfer Report - GW 1" in client.get("/").text
    upstream.assert_not_called()

    deadline = client.get("/deadline")
    assert deadline.status_code == 200 and deadline.json["nav_deadline"] is None
    assert upstream.call_args.kwargs["timeout"] > 0


@pytest.mark.parametrize("heading", ["FPL TEAM ASSESSMENT", "TOP DEFENDERS"])
def test_archived_player_tables_preserve_empty_cells_and_news(
    history: tuple, heading: str
) -> None:
    client, folder = history
    (folder / "Archived.txt").write_text(
        f"{heading}\n"
        "| Name | Team | Rating | News |\n"
        "| First player | | 57 | 50% + check |\n",
        encoding="utf-8",
    )
    html = client.get("/report/Archived.txt").text
    assert re.search(
        r"<td>First player</td>\s*<td></td>\s*<td>57</td>\s*<td>50% \+ check</td>", html
    )


def test_concurrent_reports_keep_archives_and_publish_complete_runs(
    history: tuple,
) -> None:
    client, folder = history
    (folder / "GW_1_report.txt").write_text("First run", encoding="utf-8")

    def save_and_reopen(content: str) -> tuple[str, str]:
        filename = report_store.save_report("GW_1_report", content)
        return filename, report_store.read_report(filename)

    contents = ["A" * 100_000, "B" * 100_000]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save_and_reopen, contents))

    assert {name for name, _ in results} == {"GW_1_report_2.txt", "GW_1_report_3.txt"}
    assert [content for _, content in results] == contents
    assert "First run" in client.get("/report/GW_1_report.txt").text
    assert {path.name for path in folder.iterdir()} == {
        "GW_1_report.txt",
        "GW_1_report_2.txt",
        "GW_1_report_3.txt",
    }
