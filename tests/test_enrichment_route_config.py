import os
import sys
import types
import unittest
from unittest import mock

from enrichment_router import EnrichmentRouter


class FakeBrightDataRoute:
    name = "brightdata_rest"

    def is_available(self):
        return True


class FakeVoyagerRoute:
    name = "voyager"

    def is_available(self):
        return True


class EnrichmentRouteConfigTests(unittest.TestCase):
    def test_auto_configure_routes_returns_empty_by_default(self):
        """_auto_configure_routes now returns an empty legacy-route list.

        The split pipeline (apify profile + brightdata posts) is wired directly
        in _enrich_split, not via the _routes list.  Legacy routes are only
        populated when ENABLE_LEGACY_ROUTES=true.
        """
        fake_apify = types.ModuleType("apify_enricher")

        class FakeApifyRoute:
            name = "apify_profile"

            def enrich_one(self, contact):
                return None

        fake_brightdata = types.ModuleType("brightdata_enricher")

        class FakeBrightDataEnrichmentRoute:
            name = "brightdata_rest"

            def fetch_posts(self, contact):
                return None

        fake_apify.ApifyProfileRoute = FakeApifyRoute
        fake_brightdata.BrightDataEnrichmentRoute = FakeBrightDataEnrichmentRoute

        with mock.patch.dict(
            sys.modules,
            {
                "apify_enricher": fake_apify,
                "brightdata_enricher": fake_brightdata,
            },
        ):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ENABLE_LEGACY_ROUTES", None)
                router = EnrichmentRouter()

        # The legacy _routes list is empty; split routing is handled by _enrich_split
        self.assertEqual(router._routes, [])

    def test_legacy_routes_populated_when_env_enabled(self):
        """When ENABLE_LEGACY_ROUTES=true the voyager route is added if LINKEDIN_EMAIL set."""
        fake_apify = types.ModuleType("apify_enricher")

        class FakeApifyRoute:
            name = "apify_profile"

            def enrich_one(self, contact):
                return None

        fake_brightdata = types.ModuleType("brightdata_enricher")

        class FakeBrightDataEnrichmentRoute:
            name = "brightdata_rest"

            def fetch_posts(self, contact):
                return None

        fake_voyager = types.ModuleType("voyager_enricher")
        fake_voyager.VoyagerEnrichmentRoute = FakeVoyagerRoute

        fake_apify.ApifyProfileRoute = FakeApifyRoute
        fake_brightdata.BrightDataEnrichmentRoute = FakeBrightDataEnrichmentRoute

        env_patch = {
            "ENABLE_LEGACY_ROUTES": "true",
            "LINKEDIN_EMAIL": "test@example.com",
        }
        with mock.patch.dict(
            sys.modules,
            {
                "apify_enricher": fake_apify,
                "brightdata_enricher": fake_brightdata,
                "voyager_enricher": fake_voyager,
            },
        ):
            with mock.patch.dict(os.environ, env_patch):
                router = EnrichmentRouter()

        # Voyager route should be included via legacy path
        self.assertIn("voyager", [r.name for r in router._routes])


if __name__ == "__main__":
    unittest.main()
