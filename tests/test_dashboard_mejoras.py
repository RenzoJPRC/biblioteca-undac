import unittest
from datetime import datetime, date
from unittest.mock import MagicMock, patch

from app import app
from utils.queries_dashboard import invalidar_cache_dashboard


class TestDashboardMejoras(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        invalidar_cache_dashboard()

    @patch("utils.queries_dashboard.get_db_connection")
    def test_01_sql_sargable_unificado_6_consultas_y_cache_invalidable(self, mock_get_conn):
        from utils.queries_dashboard import obtener_datos_dashboard

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cur

        mock_cur.fetchall.side_effect = [
            [(15, 10, 1, 2, 1, 1)],
            [("Central", 2, 11), ("Central", 3, 2), ("Tarma", 1, 2)],
            [(2, "Sala de Humanidades", 11, 3), (3, "Sala de Tesis", 2, 6)],
            [(9, 6), (10, 9)],
            [("Sistemas", 8), ("Contabilidad", 4)],
            [("Usuario Prueba", 2, datetime(2026, 12, 19, 9, 30, 5), "Sistemas", "Alumno", "Central", "Sala de Humanidades")],
        ]

        res = obtener_datos_dashboard(
            None, None, sede_filtro=None, hora_inicio=None, hora_fin=None,
            turno_filtro="Mañana", tipo_usuario_filtro="Alumno"
        )

        self.assertEqual(mock_cur.execute.call_count, 6)
        # Verificar filtro SARGable (sin CAST(FechaHora AS DATE) en WHERE)
        primer_sql = mock_cur.execute.call_args_list[0][0][0]
        self.assertIn("FechaHora >= ? AND FechaHora < ?", primer_sql)
        self.assertNotIn("CAST(FechaHora AS DATE)", primer_sql)

        mock_conn.close.assert_called_once()
        self.assertEqual(res["total_hoy"], 15)
        self.assertEqual(res["total_docentes"], 1)
        self.assertEqual(res["salas_ids"], {"Sala de Humanidades": 3, "Sala de Tesis": 6})
        self.assertEqual(res["sedes_comparativo"][0]["sede"], "Central")
        self.assertEqual(res["sedes_comparativo"][0]["cantidad"], 13)

        # Segunda llamada idéntica debe servirse de caché sin abrir nueva conexión
        res2 = obtener_datos_dashboard(
            None, None, sede_filtro=None, hora_inicio=None, hora_fin=None,
            turno_filtro="Mañana", tipo_usuario_filtro="Alumno"
        )
        self.assertEqual(mock_get_conn.call_count, 1)
        self.assertEqual(res2["total_hoy"], 15)

    @patch("utils.queries_dashboard.get_db_connection")
    def test_02_rango_multidia_incluye_tendencia_diaria(self, mock_get_conn):
        from utils.queries_dashboard import obtener_datos_dashboard

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cur

        mock_cur.fetchall.side_effect = [
            [(120, 100, 0, 10, 5, 5)],
            [("Central", 2, 100), ("La Merced", 1, 20)],
            [(2, "Sala de Humanidades", 100, 3)],
            [(10, 120)],
            [("Sistemas", 50)],
            [],
            [(date(2026, 12, 16), 40), (date(2026, 12, 17), 30), (date(2026, 12, 18), 50)],
        ]

        res = obtener_datos_dashboard("2026-12-16", "2026-12-18")
        self.assertEqual(res["chart_dias_labels"], ["16/12", "17/12", "18/12"])
        self.assertEqual(res["chart_dias_values"], [40, 30, 50])

    @patch("routes.admin_dashboard.obtener_datos_dashboard")
    def test_03_supervisor_no_puede_escapar_de_su_sede_via_querystring(self, mock_dash):
        mock_dash.return_value = {
            "total_hoy": 3, "total_alumnos": 3, "total_visitantes": 0,
            "total_egresados": 0, "total_personal": 0, "total_docentes": 0,
            "pisos": {}, "salas": {}, "salas_ids": {}, "sedes": {"Tarma": 3},
            "sedes_comparativo": [], "chart_dias_labels": [], "chart_dias_values": [],
            "chart_horas_labels": ["10:00"], "chart_horas_values": [3],
            "chart_escuelas_labels": ["Obstetricia"], "chart_escuelas_values": [3],
            "ultimos": [], "ultimos_crudos": [], "filtro_label": "Datos de Hoy · Sede: Tarma",
        }
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "sup_tarma"
            sess["admin_rol"] = "Supervisor"
            sess["admin_sede"] = "Tarma"

        res = self.client.get("/admin/?sede=Central&turno=Tarde")
        self.assertEqual(res.status_code, 200)
        args, kwargs = mock_dash.call_args
        self.assertEqual(args[2], "Tarma")
        self.assertEqual(kwargs.get("turno_filtro"), "Tarde")

    @patch("routes.admin_dashboard.obtener_datos_dashboard")
    def test_04_api_dashboard_data_incluye_sedes_comparativo_y_graficos(self, mock_dash):
        mock_dash.return_value = {
            "total_hoy": 5, "total_alumnos": 3, "total_visitantes": 0,
            "total_egresados": 1, "total_personal": 0, "total_docentes": 1,
            "pisos": {2: 4}, "salas": {"2": {"Sala de Humanidades": 4}},
            "salas_ids": {"Sala de Humanidades": 3},
            "sedes": {"La Merced": 1},
            "sedes_comparativo": [{"sede": "Central", "cantidad": 4, "pct": 80.0}, {"sede": "La Merced", "cantidad": 1, "pct": 20.0}],
            "chart_horas_labels": ["08:00"], "chart_horas_values": [5],
            "chart_escuelas_labels": ["Sistemas"], "chart_escuelas_values": [5],
            "ultimos": [],
        }
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "admin"
            sess["admin_rol"] = "SuperAdmin"

        res = self.client.get("/admin/api/dashboard_data")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["total_docentes"], 1)
        self.assertEqual(len(body["sedes_comparativo"]), 2)

    @patch("routes.admin_dashboard.obtener_datos_dashboard")
    def test_05_render_html_incluye_sidebar_corregido_csv_comparativo_y_sin_boton_refresh(self, mock_dash):
        mock_dash.return_value = {
            "total_hoy": 79, "total_alumnos": 70, "total_visitantes": 0,
            "total_egresados": 2, "total_personal": 2, "total_docentes": 5,
            "pisos": {2: 79}, "salas": {"2": {"Sala de Humanidades": 79}},
            "salas_ids": {"Sala de Humanidades": 3},
            "sedes": {"La Merced": 52},
            "sedes_comparativo": [{"sede": "Central", "cantidad": 79, "pct": 60.3}],
            "chart_dias_labels": ["17/12", "18/12"], "chart_dias_values": [50, 79],
            "chart_horas_labels": [], "chart_horas_values": [],
            "chart_escuelas_labels": [], "chart_escuelas_values": [],
            "ultimos": [], "ultimos_crudos": [], "filtro_label": "Datos de Hoy",
        }
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "admin"
            sess["admin_rol"] = "SuperAdmin"

        res = self.client.get("/admin/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        for marker in [
            'href="/admin/"',
            'id="comparativo-sedes-list"',
            'id="chartDias"',
            'exportarCSVConFiltros()',
            'abrirDetalleDashboard(',
            'id="nav-loading-bar"',
            'Ver todos los accesos',
            '<span id="lbl-piso-activo">2</span>',
        ]:
            self.assertIn(marker, html)
        self.assertNotIn("Actualizar ahora", html)

    @patch("utils.queries_dashboard.get_db_connection")
    def test_06_detalle_una_sola_conexion_y_bloqueo_supervisor_sala_ajena(self, mock_get_conn):
        from utils.queries_dashboard import obtener_detalle_dashboard

        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cur

        # Supervisor de Tarma pide sala_id=3 (Central) -> forbidden en la misma conexión
        mock_cur.fetchone.return_value = (3, "Sala de Humanidades", 2, "Central", True)
        det_forb = obtener_detalle_dashboard(
            f_inicio="2026-12-18", f_fin="2026-12-18",
            sala_id_filtro=3, supervisor_sede="Tarma", usar_cache=False
        )
        self.assertTrue(det_forb.get("forbidden"))
        self.assertEqual(mock_get_conn.call_count, 1)
        mock_conn.close.assert_called_once()

    @patch("routes.admin_dashboard.obtener_detalle_dashboard")
    def test_07_ruta_detalle_retorna_403_cuando_supervisor_accede_sala_ajena(self, mock_det):
        mock_det.return_value = {"forbidden": True}
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "sup_tarma"
            sess["admin_rol"] = "Supervisor"
            sess["admin_sede"] = "Tarma"

        res1 = self.client.get("/admin/detalle?sede=Central")
        self.assertEqual(res1.status_code, 403)
        res2 = self.client.get("/admin/detalle?sala_id=3")
        self.assertEqual(res2.status_code, 403)

    @patch("routes.admin_dashboard.obtener_registros_csv")
    def test_08_exportar_csv_ligero_devuelve_utf8_bom_y_respeta_filtros(self, mock_csv):
        mock_csv.return_value = [
            (1, "Ana Demo", "12345678", "20241001", "Alumno", "Central", 2, "Sala de Humanidades", "Mañana", "18/12/2026", "09:15:00", "Ingeniería", "Sistemas")
        ]
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "admin"
            sess["admin_rol"] = "SuperAdmin"

        res = self.client.get("/admin/exportar_ingresos_csv?inicio=2026-12-18&fin=2026-12-18&sala_id=3")
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/csv", res.content_type)
        raw = res.get_data()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        self.assertIn("Sala de Humanidades", text)
        self.assertIn("Ana Demo", text)


    @patch("routes.admin_dashboard.obtener_detalle_dashboard")
    def test_09_render_html_detalle_sin_error_jinja_en_un_dia_y_multidia(self, mock_det):
        mock_det.return_value = {
            "sala_info": {"sala_id": 3, "nombre": "Sala de Humanidades", "piso": 2, "sede": "Central", "activo": True},
            "sede_efectiva": "Central",
            "total": 79, "usuarios_unicos": 60, "reingresos": 19, "promedio_por_usuario": 1.32,
            "perfiles": {"Alumno": 70, "Egresado": 2, "Docente": 5, "Administrativo": 2, "Visitante": 0},
            "turnos": {"Mañana": 35, "Tarde": 44, "Otro": 0},
            "turnos_pct": {"Mañana": 44.3, "Tarde": 55.7, "Otro": 0.0},
            "comparativo": {"disponible": True, "etiqueta": "17/12/2026", "anterior": 50, "delta_abs": 29, "delta_pct": 58.0},
            "hora_pico": {"franja": "10:00 – 11:00", "cantidad": 35},
            "chart_horas_labels": ["10:00"], "chart_horas_values": [35],
            "chart_escuelas_labels": ["Sistemas"], "chart_escuelas_values": [30],
            "chart_dias_labels": ["17/12", "18/12"], "chart_dias_values": [50, 79],
            "salas_desglose": [], "registros": [],
            "total_filtrado": 0, "page": 1, "per_page": 25, "total_pages": 1,
            "filtro_label": "Desde 2026-12-17 hasta 2026-12-18 · Sede: Central · Piso 2",
        }
        with self.client.session_transaction() as sess:
            sess["admin_user"] = "admin"
            sess["admin_rol"] = "SuperAdmin"

        res = self.client.get("/admin/detalle?inicio=2026-12-17&fin=2026-12-18&sede=Central&piso=2&sala_id=3")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Sala de Humanidades", html)
        self.assertIn("detChartDias", html)
        self.assertIn("exportarDetalleCSV()", html)


if __name__ == "__main__":
    unittest.main()
