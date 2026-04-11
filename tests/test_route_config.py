import importlib
import os
import unittest


def _reload_route_config(env):
    for key, value in env.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    import route_config
    return importlib.reload(route_config)


class RouteConfigTests(unittest.TestCase):
    def setUp(self):
        self.original = os.environ.copy()
        for key in [
            "ENABLE_TAVILY",
            "ENABLE_VERTEX_AI",
            "ENABLE_GOOGLE_CSE",
            "ENABLE_LINKEDIN_MCP_DISCOVERY",
            "ENABLE_BRIGHTDATA_REST",
            "ENABLE_LINKEDIN_MCP",
            "ENABLE_VOYAGER",
            "ENABLE_PAID_API",
            "ENABLE_PRE_EMAIL_RESEARCH",
            "TAVILY_API_KEY",
            "VERTEX_API_KEY",
            "GOOGLE_SEARCH_API_KEY",
            "BRIGHTDATA_API_TOKEN",
            "LINKEDIN_EMAIL",
            "PAID_ENRICHMENT_API_KEY",
        ]:
            os.environ.pop(key, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.original)

    def test_explicit_true_requires_credentials(self):
        route_config = _reload_route_config(
            {"ENABLE_TAVILY": "true", "TAVILY_API_KEY": "secret"}
        )
        self.assertTrue(route_config.is_route_enabled("tavily"))

    def test_explicit_false_disables_even_with_credentials(self):
        route_config = _reload_route_config(
            {"ENABLE_TAVILY": "false", "TAVILY_API_KEY": "secret"}
        )
        self.assertFalse(route_config.is_route_enabled("tavily"))

    def test_unset_toggle_uses_credential_auto_detection(self):
        route_config = _reload_route_config({"TAVILY_API_KEY": "secret"})
        self.assertTrue(route_config.is_route_enabled("tavily"))

    def test_credential_less_routes_are_opt_in_only(self):
        route_config = _reload_route_config({})
        self.assertFalse(route_config.is_route_enabled("linkedin_mcp_discovery"))

        route_config = _reload_route_config({"ENABLE_LINKEDIN_MCP_DISCOVERY": "true"})
        self.assertTrue(route_config.is_route_enabled("linkedin_mcp_discovery"))

    def test_get_enabled_routes_filters_by_stage(self):
        route_config = _reload_route_config(
            {
                "ENABLE_TAVILY": "true",
                "TAVILY_API_KEY": "secret",
                "ENABLE_VERTEX_AI": "false",
                "ENABLE_GOOGLE_CSE": "false",
                "GOOGLE_SEARCH_API_KEY": "secret",
                "ENABLE_BRIGHTDATA_REST": "true",
                "BRIGHTDATA_API_TOKEN": "token",
                "ENABLE_LINKEDIN_MCP": "false",
            }
        )
        self.assertEqual(route_config.get_enabled_routes("discovery"), ["tavily"])
        self.assertEqual(route_config.get_enabled_routes("enrichment"), ["brightdata_rest"])


if __name__ == "__main__":
    unittest.main()
