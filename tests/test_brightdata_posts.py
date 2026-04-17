from datetime import datetime, timezone, timedelta
from brightdata_enricher import BrightDataEnrichmentRoute


def _make_post_id_for(days_ago: int) -> str:
    """LinkedIn snowflake: high 42 bits = ms since Unix epoch. Low 22 bits = 0."""
    t = datetime.now(tz=timezone.utc) - timedelta(days=days_ago)
    ms = int(t.timestamp() * 1000)
    return str(ms << 22)


def test_filter_posts_drops_old_and_reactions():
    recent_original_id = _make_post_id_for(5)
    old_id = _make_post_id_for(120)
    recent_reaction_id = _make_post_id_for(3)
    recent_reshare_id = _make_post_id_for(2)

    activity = [
        {"id": recent_original_id, "title": "Excited to announce…", "interaction": "Post", "link": "u1"},
        {"id": old_id, "title": "Old post", "interaction": "Post", "link": "u2"},
        {"id": recent_reaction_id, "title": "nice", "interaction": "likes this", "link": "u3"},
        {"id": recent_reshare_id, "title": "Proud of team", "interaction": "reshared this", "link": "u4"},
    ]
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(activity)
    titles = [item["title"] for item in result["post_items"]]
    assert "Excited to announce…" in titles
    assert "Proud of team" in titles
    assert "Old post" not in titles
    assert "nice" not in titles
    assert result["recent_activity"]


def test_filter_posts_caps_at_eight():
    posts = []
    for i in range(12):
        posts.append({
            "id": _make_post_id_for(1),
            "title": f"Post {i}",
            "interaction": "Post",
            "link": f"u{i}",
        })
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(posts)
    assert len(result["post_items"]) == 8


def test_filter_posts_truncates_long_text():
    long_text = "x" * 2000
    posts = [{"id": _make_post_id_for(1), "title": long_text, "interaction": "Post", "link": "u"}]
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts(posts)
    assert len(result["post_items"][0]["title"]) <= 500


def test_filter_posts_empty_input():
    route = BrightDataEnrichmentRoute()
    result = route._filter_posts([])
    assert result["post_items"] == []
    assert result["recent_activity"] == ""
