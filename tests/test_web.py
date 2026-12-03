import unittest

from starlette.requests import Request

from app import main


class WebTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
            "scheme": "http",
            "client": ("test", 1),
            "root_path": "",
            "http_version": "1.1",
        }
        cls.request = Request(cls.scope)
        cls.dossier_id = main._dossiers()[0]["molecule_id"]

    def test_root_renders_server_side_radar(self):
        response = main.index(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Лента радара".encode(), response.body)
        self.assertIn(b"hx-get=", response.body)

    def test_filter_fragment_filters_candidates(self):
        response = main.radar_fragment(self.request, q="not-a-real-candidate")
        self.assertEqual(response.status_code, 200)
        self.assertIn("не найдены".encode(), response.body)

    def test_dossier_tabs_render(self):
        for tab, text in (
            ("clinical", "Клинический отчёт"),
            ("statistics", "Общая статистика"),
            ("quality", "Проверка качества"),
        ):
            with self.subTest(tab=tab):
                response = main.dossier_tab_fragment(self.request, self.dossier_id, tab)
                self.assertEqual(response.status_code, 200)
                self.assertIn(text.encode(), response.body)

    def test_economy_fragment_recalculates_on_server(self):
        response = main.economy_fragment(
            self.request, self.dossier_id, price=50000, share=0.25, launch_year=2029
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Низкий".encode(), response.body)
        self.assertIn("Высокий".encode(), response.body)


if __name__ == "__main__":
    unittest.main()
