from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock
from brightdata_enricher import BrightDataEnrichmentRoute


def _pid(days_ago):
    t = datetime.now(tz=timezone.utc) - timedelta(days=days_ago)
    return str(int(t.timestamp() * 1000) << 22)


@patch("brightdata_enricher.requests.get")
@patch("brightdata_enricher.requests.post")
def test_fetch_posts_returns_filtered(mock_post, mock_get):
    mock_post.return_value = MagicMock(status_code=200, json=lambda: {"snapshot_id": "snap_abc"})
    mock_post.return_value.raise_for_status = lambda: None

    snapshot_payload = [{
        "url": "https://www.linkedin.com/in/x",
        "activity": [
            {"id": _pid(2), "title": "Launching v2!", "interaction": "Post", "link": "u1"},
            {"id": _pid(1), "title": "nice", "interaction": "likes this", "link": "u2"},
        ],
    }]
    mock_get.return_value = MagicMock(status_code=200, json=lambda: snapshot_payload)
    mock_get.return_value.raise_for_status = lambda: None

    with patch.dict("os.environ", {"BRIGHTDATA_API_TOKEN": "fake"}):
        route = BrightDataEnrichmentRoute()
        result = route.fetch_posts({"linkedin_url": "https://www.linkedin.com/in/x/"})

    assert result is not None
    assert len(result["post_items"]) == 1
    assert result["post_items"][0]["title"] == "Launching v2!"
    assert result["recent_activity"] == "Launching v2!"
