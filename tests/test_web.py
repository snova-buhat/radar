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
        self.assertIn("Каталог молекул".encode(), response.body)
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

    def test_prostate_page(self):
        response = main.prostate_page(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Рак предстательной железы".encode(), response.body)
        self.assertIn("Монотерапия".encode(), response.body)

    def test_two_axes_page(self):
        response = main.economics_page(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Две независимые оценки".encode(), response.body)
        self.assertIn("Olaparib".encode(), response.body)
        self.assertIn("скрининг".encode(), response.body)

    def test_economics_quadrant_filter(self):
        response = main.economics_fragment(self.request, quadrant="low_both")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Olaparib".encode(), response.body)
        empty = main.economics_fragment(self.request, quadrant="economics_only")
        self.assertIn("кандидатов нет".encode(), empty.body)

    def test_quality_page(self):
        response = main.quality_page(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Проверка качества".encode(), response.body)
        self.assertIn("Дублей событий".encode(), response.body)

    def test_slices_csv_export(self):
        response = main.export_slices_csv()
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv".encode(), response.headers["content-type"].encode())

    def test_catalog_search_finds_molecule_outside_feed(self):
        response = main.radar_page(self.request, q="olaparib")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Olaparib".encode(), response.body)
        self.assertNotIn("не найдены".encode(), response.body)

    def test_dossier_card_tab(self):
        response = main.dossier_tab_fragment(self.request, self.dossier_id, "card")
        self.assertEqual(response.status_code, 200)
        self.assertIn("КАРТОЧКА ПРЕПАРАТА".encode(), response.body)
        self.assertIn("Скачать PDF".encode(), response.body)

    def test_dossier_pdf_and_xlsx(self):
        pdf = main.dossier_pdf(self.dossier_id)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.body[:5], b"%PDF-")
        xlsx = main.dossier_xlsx(self.dossier_id)
        self.assertEqual(xlsx.status_code, 200)
        self.assertEqual(xlsx.body[:2], b"PK")

    def test_watchlist_page(self):
        response = main.watchlist_page(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Подписки на молекулы".encode(), response.body)


if __name__ == "__main__":
    unittest.main()
