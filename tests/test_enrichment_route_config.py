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
    def test_auto_configure_routes_respects_explicit_toggles(self):
        fake_brightdata = types.ModuleType("brightdata_enricher")
        fake_brightdata.BrightDataEnrichmentRoute = FakeBrightDataRoute
        fake_voyager = types.ModuleType("voyager_enricher")
        fake_voyager.VoyagerEnrichmentRoute = FakeVoyagerRoute

        with mock.patch.dict(
            sys.modules,
            {
                "brightdata_enricher": fake_brightdata,
                "voyager_enricher": fake_voyager,
            },
        ):
            with mock.patch(
                "enrichment_router.is_route_enabled",
                side_effect=lambda name: {
                    "brightdata_rest": True,
                    "linkedin_mcp": False,
                    "voyager": True,
                    "paid_api": False,
                }.get(name, False),
                create=True,
            ):
                router = EnrichmentRouter()

        self.assertEqual([route.name for route in router._routes], ["brightdata_rest", "voyager"])


if __name__ == "__main__":
    unittest.main()
