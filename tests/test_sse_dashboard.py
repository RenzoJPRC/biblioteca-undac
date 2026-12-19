import json
import unittest
from unittest.mock import MagicMock, patch

from flask import Flask


class TestSSEDashboard(unittest.TestCase):

    def setUp(self):
        from routes.admin_dashboard import admin_dashboard_bp
        self.app = Flask(__name__)
        self.app.secret_key = "test_secret_key"
        self.app.register_blueprint(admin_dashboard_bp, url_prefix="/admin")
        self.client = self.app.test_client()

    @patch("utils.queries_dashboard.get_db_connection")
    def test_01_obtener_datos_dashboard_cierra_conexion_en_error_select(self, mock_get_conn):
        """Si ocurre un error SQLSTATE 08S01 (10060) en SELECT, conn.close() se ejecuta garantizadamente en finally."""
        from utils.queries_dashboard import obtener_datos_dashboard

        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_get_conn.return_value = mock_conn
        mock_conn.cursor.return_value = mock_cursor

        # Simular fallo en la primera ejecución de SQLExecDirectW (timeout 10060 / 08S01)
        import pyodbc
        mock_cursor.execute.side_effect = pyodbc.OperationalError("08S01", "[08S01] Communication link failure (10060)")

        with self.assertRaises(pyodbc.OperationalError):
            obtener_datos_dashboard(None, None, "Central", None, None)

        # Verificar que conn.close() fue llamado a pesar de la excepción
        mock_conn.close.assert_called_once()

    @patch("routes.admin_dashboard.obtener_datos_dashboard")
    @patch("time.sleep", return_value=None)
    def test_02_sse_generador_termina_tras_errores_consecutivos(self, mock_sleep, mock_dash_data):
        """Si la conexión a la base de datos falla consecutivamente, el stream no entra en bucle infinito y termina."""
        mock_dash_data.side_effect = RuntimeError("Conexión perdida SQLSTATE 08S01 error 10060")

        with self.client.session_transaction() as sess:
            sess["admin_rol"] = "Administrador"

        res = self.client.get("/admin/api/dashboard_stream")
        self.assertEqual(res.status_code, 200)

        eventos = []
        # Consumir el generador completo
        for chunk in res.response:
            eventos.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)

        # Debe haber finalizado (no colgarse) y haber emitido el evento de error
        self.assertGreaterEqual(len(eventos), 1)
        texto_eventos = "".join(eventos)
        self.assertIn("event: error", texto_eventos)
        self.assertIn("Conexión interrumpida", texto_eventos)

        # Se llamó exactamente 3 veces antes de abortar
        self.assertEqual(mock_dash_data.call_count, 3)

    @patch("routes.admin_dashboard.obtener_datos_dashboard")
    def test_03_sse_cierre_del_cliente_generator_exit(self, mock_dash_data):
        """Cuando el cliente desconecta o cierra la conexión (GeneratorExit), el generador finaliza de inmediato."""
        mock_dash_data.return_value = {
            "total_hoy": 10,
            "total_alumnos": 8,
            "total_visitantes": 2,
            "total_egresados": 0,
            "total_personal": 0,
            "total_docentes": 0,
            "pisos": {},
            "salas": {},
            "sedes": {},
            "ultimos": []
        }

        with self.client.session_transaction() as sess:
            sess["admin_rol"] = "Administrador"

        res = self.client.get("/admin/api/dashboard_stream")
        generador = res.response

        # Obtener el primer elemento
        primer_item = next(generador)
        self.assertIn("data: ", primer_item.decode("utf-8") if isinstance(primer_item, bytes) else primer_item)

        # Simular cierre del stream por parte de Waitress / cliente desconectado
        generador.close()

        # Al llamar next() en un generador cerrado, debe levantar StopIteration inmediatamente
        with self.assertRaises(StopIteration):
            next(generador)


if __name__ == "__main__":
    unittest.main()
