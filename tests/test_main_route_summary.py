import io
import unittest
from contextlib import redirect_stdout
from unittest import mock

from openpyxl import Workbook

import main


class DummyDiscoverer:
    def find_hiring_manager(self, *args, **kwargs):
        return []

    def find_recruiter(self, *args, **kwargs):
        return []

    def find_bridge_contact(self, *args, **kwargs):
        return []

    def find_bc_alumni(self, *args, **kwargs):
        return []

    def find_senior_ic(self, *args, **kwargs):
        return []

    def find_all_employees_broad(self, *args, **kwargs):
        return []


class DummyEnricher:
    def __init__(self, *args, **kwargs):
        pass

    def enrich_contacts(self, contacts):
        return contacts


class DummyEmailGenerator:
    def generate_email(self, *args, **kwargs):
        return {"subject": "test", "body": "body"}


class DummyDraftScheduler:
    def create_draft(self, *args, **kwargs):
        return None


class DummyResearcher:
    def research_recipient(self, *args, **kwargs):
        return {}


class DummyJDData:
    def __init__(self):
        self.role_title = "Engineer"
        self.company_name = "Acme"
        self.approximate_team_name = "Platform"
        self.domain_keywords = []
        self.location = ""
        self.is_remote = True

    def model_dump(self):
        return {}


class MainRouteSummaryTests(unittest.TestCase):
    def test_process_batch_prints_route_summary(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmpdir:
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Company Name", "Job Description Text", "Company URL"])
            sheet.append(["Acme", "Sample JD", "https://www.linkedin.com/company/acme"])
            xlsx_path = f"{tmpdir}/jobs.xlsx"
            workbook.save(xlsx_path)

            marker = {"printed": False}

            def fake_print_startup_summary():
                marker["printed"] = True
                print("[Route Config] Summary")

            output = io.StringIO()
            with redirect_stdout(output):
                with mock.patch.object(main, "print_startup_summary", fake_print_startup_summary, create=True):
                    with mock.patch.object(main, "ContactDiscoverer", DummyDiscoverer):
                        with mock.patch.object(main, "EnrichmentRouter", DummyEnricher):
                            with mock.patch.object(main, "EmailGenerator", DummyEmailGenerator):
                                with mock.patch.object(main, "DraftScheduler", DummyDraftScheduler):
                                    with mock.patch.object(main, "PreEmailResearcher", DummyResearcher):
                                        with mock.patch.object(main, "parse_job_description", lambda _: DummyJDData()):
                                            with mock.patch.object(main, "_detect_small_company", lambda *_: False):
                                                main.process_batch(xlsx_path)

        self.assertTrue(marker["printed"])
        self.assertIn("[Route Config] Summary", output.getvalue())


if __name__ == "__main__":
    unittest.main()
