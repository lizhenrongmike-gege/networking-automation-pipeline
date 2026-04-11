import unittest
from unittest import mock

from discovery_api import ContactDiscoverer


class RecordingDiscoverer(ContactDiscoverer):
    def __init__(self):
        super().__init__()
        self.calls = []

    def _search_tavily(self, *args, **kwargs):
        self.calls.append("tavily")
        return []

    def _search_vertex_ai(self, *args, **kwargs):
        self.calls.append("vertex_ai")
        return [{"name": "Vertex Result"}]

    def _search_google_cse(self, *args, **kwargs):
        self.calls.append("google_cse")
        return [{"name": "Google Result"}]


class DiscoveryRouteConfigTests(unittest.TestCase):
    def test_discovery_uses_only_enabled_routes(self):
        discoverer = RecordingDiscoverer()
        enabled = {
            "tavily": True,
            "vertex_ai": True,
            "google_cse": False,
            "linkedin_mcp_discovery": False,
        }

        with mock.patch(
            "discovery_api.is_route_enabled",
            side_effect=lambda name: enabled.get(name, False),
            create=True,
        ):
            results = discoverer._discover_employees("Acme", "Engineer")

        self.assertEqual(results, [{"name": "Vertex Result"}])
        self.assertEqual(discoverer.calls, ["tavily", "vertex_ai"])

    def test_discovery_skips_disabled_routes(self):
        discoverer = RecordingDiscoverer()
        enabled = {
            "tavily": False,
            "vertex_ai": False,
            "google_cse": True,
            "linkedin_mcp_discovery": False,
        }

        with mock.patch(
            "discovery_api.is_route_enabled",
            side_effect=lambda name: enabled.get(name, False),
            create=True,
        ):
            with mock.patch("discovery_api.GOOGLE_SEARCH_ENGINE_ID", "engine-id"):
                results = discoverer._discover_employees("Acme", "Engineer")

        self.assertEqual(results, [{"name": "Google Result"}])
        self.assertEqual(discoverer.calls, ["google_cse"])


if __name__ == "__main__":
    unittest.main()
