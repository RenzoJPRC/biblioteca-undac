from datetime import datetime, timedelta, timezone
import threading
import time
from db import get_db_connection


PERU_TZ = timezone(timedelta(hours=-5))

# Caché en memoria thread-safe:
# - Histórico cerrado (f_fin < hoy Perú): 90 s (vuelta instantánea entre Resumen y Detalle)
# - Datos de Hoy / rango abierto: 5 s (se invalida además al instante tras cada ingreso)
_CACHE_LOCK = threading.Lock()
_DASH_CACHE = {}
_CACHE_MAX_ITEMS = 128
_TTL_HOY_SEG = 5.0
_TTL_HISTORICO_SEG = 90.0


def invalidar_cache_dashboard():
    """Limpia la caché del dashboard en memoria tras un nuevo ingreso."""
    with _CACHE_LOCK:
        _DASH_CACHE.clear()


def _hoy_peru():
    return datetime.now(PERU_TZ).date()


def _cache_get(key):
    ahora = time.monotonic()
    with _CACHE_LOCK:
        entry = _DASH_CACHE.get(key)
        if not entry:
            return None
        expira, valor = entry
        if ahora >= expira:
            _DASH_CACHE.pop(key, None)
            return None
        return valor


def _cache_set(key, valor, ttl):
    if ttl <= 0:
        return
    expira = time.monotonic() + ttl
    with _CACHE_LOCK:
        if len(_DASH_CACHE) >= _CACHE_MAX_ITEMS:
            # Limpiar expirados o el más antiguo
            ahora = time.monotonic()
            vencidos = [k for k, (e, _) in _DASH_CACHE.items() if ahora >= e]
            for k in vencidos:
                _DASH_CACHE.pop(k, None)
            if len(_DASH_CACHE) >= _CACHE_MAX_ITEMS:
                _DASH_CACHE.pop(next(iter(_DASH_CACHE)), None)
        _DASH_CACHE[key] = (expira, valor)


def _ttl_para_rango(f_inicio, f_fin):
    d_fin = _parsear_fecha_iso(f_fin)
    if d_fin and d_fin < _hoy_peru():
        return _TTL_HISTORICO_SEG
    return _TTL_HOY_SEG


def _formatear_fecha_hora(valor):
    """Formatea DATETIME nativo de SQL Server sin usar FORMAT() en T-SQL."""
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y"), valor.strftime("%H:%M:%S")
    if isinstance(valor, str):
        texto = valor.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(texto[:26], fmt)
                return dt.strftime("%d/%m/%Y"), dt.strftime("%H:%M:%S")
            except ValueError:
                continue
        return texto[:10], texto[11:19]
    return "", ""


def _formatear_fecha_corta(valor):
    if hasattr(valor, "strftime"):
        return valor.strftime("%d/%m")
    s = str(valor or "").strip()
    if len(s) >= 10 and s[4] == "-":
        return f"{s[8:10]}/{s[5:7]}"
    return s


def _parsear_fecha_iso(valor):
    if not valor:
        return None
    try:
        return datetime.strptime(str(valor).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _es_rango_multidia(f_inicio, f_fin):
    d_ini = _parsear_fecha_iso(f_inicio)
    d_fin = _parsear_fecha_iso(f_fin)
    return bool(d_ini and d_fin and d_fin > d_ini)


def _calcular_periodo_anterior(f_inicio, f_fin):
    """Devuelve (prev_ini_str, prev_fin_str, etiqueta) para un rango equivalente anterior."""
    hoy_pe = _hoy_peru()
    d_ini = _parsear_fecha_iso(f_inicio)
    d_fin = _parsear_fecha_iso(f_fin)

    if d_ini and d_fin and d_fin >= d_ini:
        dias = (d_fin - d_ini).days + 1
        p_fin = d_ini - timedelta(days=1)
        p_ini = p_fin - timedelta(days=dias - 1)
        etiqueta = f"{p_ini.strftime('%d/%m/%Y')}" if dias == 1 else f"{p_ini.strftime('%d/%m')}–{p_fin.strftime('%d/%m')}"
        return p_ini.isoformat(), p_fin.isoformat(), etiqueta
    if not d_ini and not d_fin:
        ayer = hoy_pe - timedelta(days=1)
        return ayer.isoformat(), ayer.isoformat(), f"ayer ({ayer.strftime('%d/%m/%Y')})"
    return None, None, None


def _construir_comparativo_sedes(pisos_dict, sedes_dict):
    """Construye ranking proporcional de sedes (Central + Filiales) en Python sin consultas SQL extra."""
    central_total = sum(int(v or 0) for v in (pisos_dict or {}).values())
    conteos = {}
    if central_total > 0:
        conteos["Central"] = central_total
    for sede_nombre, cant in (sedes_dict or {}).items():
        c = int(cant or 0)
        if c > 0:
            conteos[sede_nombre] = conteos.get(sede_nombre, 0) + c

    total_general = sum(conteos.values())
    ordenado = sorted(conteos.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        {
            "sede": nombre,
            "cantidad": cant,
            "pct": round((cant / total_general) * 100, 1) if total_general > 0 else 0.0,
        }
        for nombre, cant in ordenado
    ]


def _construir_filtros_where(
    f_inicio,
    f_fin,
    sede_filtro=None,
    hora_inicio=None,
    hora_fin=None,
    turno_filtro=None,
    tipo_usuario_filtro=None,
    sala_id_filtro=None,
    piso_filtro=None,
):
    """
    Construye cláusulas WHERE SARGables y parametrizadas (sin alias y con alias 'R')
    evitando CAST(FechaHora AS DATE) sobre la columna para mejor rendimiento en SQL Server.
    """
    d_ini = _parsear_fecha_iso(f_inicio)
    d_fin = _parsear_fecha_iso(f_fin)

    if d_ini and d_fin:
        fin_excl = (d_fin + timedelta(days=1)).isoformat() + " 00:00:00"
        ini_str = d_ini.isoformat() + " 00:00:00"
        date_where_g = "FechaHora >= ? AND FechaHora < ?"
        date_where_r = "R.FechaHora >= ? AND R.FechaHora < ?"
        base_params = [ini_str, fin_excl]
        filtro_label = f"Desde {f_inicio} hasta {f_fin}"
    elif d_ini:
        ini_str = d_ini.isoformat() + " 00:00:00"
        date_where_g = "FechaHora >= ?"
        date_where_r = "R.FechaHora >= ?"
        base_params = [ini_str]
        filtro_label = f"Desde {f_inicio}"
    elif d_fin:
        fin_excl = (d_fin + timedelta(days=1)).isoformat() + " 00:00:00"
        date_where_g = "FechaHora < ?"
        date_where_r = "R.FechaHora < ?"
        base_params = [fin_excl]
        filtro_label = f"Hasta {f_fin}"
    else:
        hoy_pe = _hoy_peru()
        ini_str = hoy_pe.isoformat() + " 00:00:00"
        fin_excl = (hoy_pe + timedelta(days=1)).isoformat() + " 00:00:00"
        date_where_g = "FechaHora >= ? AND FechaHora < ?"
        date_where_r = "R.FechaHora >= ? AND R.FechaHora < ?"
        base_params = [ini_str, fin_excl]
        filtro_label = "Datos de Hoy"

    if hora_inicio and hora_fin:
        date_where_g += " AND CAST(FechaHora AS TIME) >= ? AND CAST(FechaHora AS TIME) <= ?"
        date_where_r += " AND CAST(R.FechaHora AS TIME) >= ? AND CAST(R.FechaHora AS TIME) <= ?"
        base_params.extend([hora_inicio, hora_fin])
        filtro_label += f" ({hora_inicio} - {hora_fin})"
    elif hora_inicio:
        date_where_g += " AND CAST(FechaHora AS TIME) >= ?"
        date_where_r += " AND CAST(R.FechaHora AS TIME) >= ?"
        base_params.append(hora_inicio)
        filtro_label += f" (desde {hora_inicio})"
    elif hora_fin:
        date_where_g += " AND CAST(FechaHora AS TIME) <= ?"
        date_where_r += " AND CAST(R.FechaHora AS TIME) <= ?"
        base_params.append(hora_fin)
        filtro_label += f" (hasta {hora_fin})"

    date_where_g += " AND ISNULL(EsPrueba, 0) = 0"
    date_where_r += " AND ISNULL(R.EsPrueba, 0) = 0"

    params_g = list(base_params)
    params_r = list(base_params)

    if sede_filtro and sede_filtro != "Todas":
        if sede_filtro == "Central":
            date_where_g += " AND ISNULL(Sede, 'Central') = 'Central'"
            date_where_r += " AND ISNULL(R.Sede, 'Central') = 'Central'"
        else:
            date_where_g += " AND ISNULL(Sede, 'Central') = ?"
            date_where_r += " AND ISNULL(R.Sede, 'Central') = ?"
            params_g.append(sede_filtro)
            params_r.append(sede_filtro)
        filtro_label += f" · Sede: {sede_filtro}"

    if piso_filtro is not None and str(piso_filtro).strip() != "":
        try:
            piso_int = int(piso_filtro)
            if piso_int > 0:
                date_where_g += " AND Piso = ?"
                date_where_r += " AND R.Piso = ?"
                params_g.append(piso_int)
                params_r.append(piso_int)
                filtro_label += f" · Piso {piso_int}"
        except (TypeError, ValueError):
            pass

    if turno_filtro and turno_filtro != "Todos":
        date_where_g += " AND ISNULL(Turno, 'Otro') = ?"
        date_where_r += " AND ISNULL(R.Turno, 'Otro') = ?"
        params_g.append(turno_filtro)
        params_r.append(turno_filtro)
        filtro_label += f" · Turno: {turno_filtro}"

    if tipo_usuario_filtro and tipo_usuario_filtro != "Todos":
        date_where_g += " AND TipoUsuario = ?"
        date_where_r += " AND R.TipoUsuario = ?"
        params_g.append(tipo_usuario_filtro)
        params_r.append(tipo_usuario_filtro)
        filtro_label += f" · Perfil: {tipo_usuario_filtro}"

    if sala_id_filtro:
        try:
            sala_int = int(sala_id_filtro)
            if sala_int > 0:
                date_where_g += " AND SalaID = ?"
                date_where_r += " AND R.SalaID = ?"
                params_g.append(sala_int)
                params_r.append(sala_int)
        except (TypeError, ValueError):
            pass

    return date_where_g, date_where_r, tuple(params_g), tuple(params_r), filtro_label


def _soporta_batch_nextset(cursor):
    """Detecta cursores reales con nextset() (ej. pyodbc) evitando falsos positivos en mocks."""
    return callable(getattr(type(cursor), "nextset", None))


def _ejecutar_lote_selects(cursor, consultas):
    """
    Ejecuta múltiples consultas SELECT parametrizadas en UN solo round-trip de red
    mediante SET NOCOUNT ON + nextset() cuando el driver lo soporta (pyodbc/SQL Server).
    Si el driver no soporta nextset() (p. ej. PyMSSQLCursorWrapper o mocks), ejecuta
    secuencialmente devolviendo exactamente la misma lista de resultados.
    """
    if not consultas:
        return []

    if _soporta_batch_nextset(cursor) and len(consultas) > 1:
        sql_unido = "SET NOCOUNT ON;\n" + ";\n".join(sql.strip().rstrip(";") for sql, _ in consultas)
        params_unidos = []
        for _, p in consultas:
            if p:
                params_unidos.extend(p)
        cursor.execute(sql_unido, tuple(params_unidos))
        resultados = []
        for idx in range(len(consultas)):
            resultados.append(cursor.fetchall())
            if idx < len(consultas) - 1:
                has_next = cursor.nextset()
                if not has_next:
                    break
        if len(resultados) == len(consultas):
            return resultados

    resultados = []
    for sql, params in consultas:
        cursor.execute(sql, params)
        resultados.append(cursor.fetchall())
    return resultados


def _leer_info_sala_en_cursor(cursor, sala_id):
    if not sala_id:
        return None
    try:
        sala_int = int(sala_id)
    except (TypeError, ValueError):
        return None
    cursor.execute(
        "SELECT SalaID, NombreSala, Piso, ISNULL(Sede, 'Central'), Activo FROM Salas WHERE SalaID = ?",
        (sala_int,),
    )
    row = cursor.fetchone()
    if not row:
        return None
    return {
        "sala_id": int(row[0]),
        "nombre": row[1],
        "piso": int(row[2]) if row[2] is not None else None,
        "sede": row[3],
        "activo": bool(row[4]),
    }


def obtener_info_sala(sala_id):
    """Obtiene metadatos de una sala (solo lectura) para validación RBAC en exportaciones."""
    if not sala_id:
        return None
    conn = get_db_connection()
    if not conn:
        return None
    try:
        return _leer_info_sala_en_cursor(conn.cursor(), sala_id)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def obtener_datos_dashboard(
    f_inicio,
    f_fin,
    sede_filtro=None,
    hora_inicio=None,
    hora_fin=None,
    turno_filtro=None,
    tipo_usuario_filtro=None,
    sala_id_filtro=None,
    usar_cache=True,
):
    cache_key = (
        "dash",
        f_inicio or "",
        f_fin or "",
        sede_filtro or "",
        hora_inicio or "",
        hora_fin or "",
        turno_filtro or "",
        tipo_usuario_filtro or "",
        str(sala_id_filtro or ""),
        _hoy_peru().isoformat(),
    )
    if usar_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    conn = get_db_connection()
    if not conn:
        return {}

    try:
        cursor = conn.cursor()

        date_where_g, date_where_r, params_g, params_r, filtro_label = _construir_filtros_where(
            f_inicio=f_inicio,
            f_fin=f_fin,
            sede_filtro=sede_filtro,
            hora_inicio=hora_inicio,
            hora_fin=hora_fin,
            turno_filtro=turno_filtro,
            tipo_usuario_filtro=tipo_usuario_filtro,
            sala_id_filtro=sala_id_filtro,
        )

        es_multidia = _es_rango_multidia(f_inicio, f_fin)
        params_origenes = params_r * 5

        # Ejecutar las 6 (o 7) consultas en UN solo viaje de red (batch multi-resultset)
        consultas_lote = [
            (
                f"""
                SELECT
                    COUNT(*) AS total_hoy,
                    ISNULL(SUM(CASE WHEN TipoUsuario = 'Alumno' THEN 1 ELSE 0 END), 0) AS total_alumnos,
                    ISNULL(SUM(CASE WHEN TipoUsuario = 'Visitante' THEN 1 ELSE 0 END), 0) AS total_visitantes,
                    ISNULL(SUM(CASE WHEN TipoUsuario = 'Egresado' THEN 1 ELSE 0 END), 0) AS total_egresados,
                    ISNULL(SUM(CASE WHEN TipoUsuario = 'Administrativo' THEN 1 ELSE 0 END), 0) AS total_personal,
                    ISNULL(SUM(CASE WHEN TipoUsuario = 'Docente' THEN 1 ELSE 0 END), 0) AS total_docentes,
                    ISNULL(SUM(CASE WHEN ISNULL(Turno, 'Otro') = 'Mañana' THEN 1 ELSE 0 END), 0) AS turno_manana,
                    ISNULL(SUM(CASE WHEN ISNULL(Turno, 'Otro') = 'Tarde' THEN 1 ELSE 0 END), 0) AS turno_tarde,
                    ISNULL(SUM(CASE WHEN ISNULL(Turno, 'Otro') NOT IN ('Mañana', 'Tarde') THEN 1 ELSE 0 END), 0) AS turno_otro
                FROM RegistroIngresos
                WHERE {date_where_g}
                """,
                params_g,
            ),
            (
                f"""
                SELECT ISNULL(Sede, 'Central') AS SedeNorm, Piso, COUNT(*) AS Cantidad
                FROM RegistroIngresos
                WHERE {date_where_g}
                GROUP BY ISNULL(Sede, 'Central'), Piso
                """,
                params_g,
            ),
            (
                f"""
                SELECT S.Piso, S.NombreSala, COUNT(R.RegistroID), S.SalaID
                FROM RegistroIngresos R
                JOIN Salas S ON R.SalaID = S.SalaID
                WHERE S.Sede = 'Central' AND {date_where_r}
                GROUP BY S.Piso, S.NombreSala, S.SalaID
                ORDER BY S.Piso, COUNT(R.RegistroID) DESC, S.NombreSala
                """,
                params_r,
            ),
            (
                f"""
                SELECT DATEPART(HOUR, FechaHora) AS Hora, COUNT(*)
                FROM RegistroIngresos
                WHERE {date_where_g}
                GROUP BY DATEPART(HOUR, FechaHora)
                ORDER BY Hora
                """,
                params_g,
            ),
            (
                f"""
                SELECT TOP 5 Origen, COUNT(*) AS Cantidad FROM (
                    SELECT A.Escuela AS Origen FROM RegistroIngresos R JOIN Alumnos A ON R.AlumnoID = A.AlumnoID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(A.Escuela)), '') IS NOT NULL
                    UNION ALL
                    SELECT V.Institucion AS Origen FROM RegistroIngresos R JOIN Visitantes V ON R.VisitanteID = V.VisitanteID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(V.Institucion)), '') IS NOT NULL
                    UNION ALL
                    SELECT E.EscuelaProfesional AS Origen FROM RegistroIngresos R JOIN Egresados E ON R.EgresadoID = E.EgresadoID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(E.EscuelaProfesional)), '') IS NOT NULL
                    UNION ALL
                    SELECT P.Oficina AS Origen FROM RegistroIngresos R JOIN PersonalAdministrativo P ON R.PersonalID = P.PersonalID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(P.Oficina)), '') IS NOT NULL
                    UNION ALL
                    SELECT D.Facultad AS Origen FROM RegistroIngresos R JOIN Docentes D ON R.DocenteID = D.DocenteID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(D.Facultad)), '') IS NOT NULL
                ) AS T
                GROUP BY Origen
                ORDER BY Cantidad DESC
                """,
                params_origenes,
            ),
            (
                f"""
                SELECT TOP 10
                    COALESCE(A.NombreCompleto, V.NombreCompleto, E.NombreCompleto, P.ApellidosNombres, D.ApellidosNombres),
                    R.Piso,
                    R.FechaHora,
                    COALESCE(A.Escuela, V.Institucion, E.EscuelaProfesional, P.Oficina, 'Escuela de ' + D.Facultad),
                    CASE
                        WHEN R.VisitanteID IS NOT NULL THEN 'Visitante'
                        WHEN R.EgresadoID IS NOT NULL THEN 'Egresado'
                        WHEN R.PersonalID IS NOT NULL THEN 'Administrativo'
                        WHEN R.DocenteID IS NOT NULL THEN 'Docente'
                        ELSE 'Alumno'
                    END,
                    ISNULL(R.Sede, 'Central'),
                    S.NombreSala
                FROM RegistroIngresos R
                LEFT JOIN Alumnos A ON R.AlumnoID = A.AlumnoID
                LEFT JOIN Visitantes V ON R.VisitanteID = V.VisitanteID
                LEFT JOIN Egresados E ON R.EgresadoID = E.EgresadoID
                LEFT JOIN PersonalAdministrativo P ON R.PersonalID = P.PersonalID
                LEFT JOIN Docentes D ON R.DocenteID = D.DocenteID
                LEFT JOIN Salas S ON R.SalaID = S.SalaID
                WHERE {date_where_r}
                ORDER BY R.FechaHora DESC
                """,
                params_r,
            ),
        ]
        if es_multidia:
            consultas_lote.append(
                (
                    f"""
                    SELECT CAST(FechaHora AS DATE) AS Dia, COUNT(*)
                    FROM RegistroIngresos
                    WHERE {date_where_g}
                    GROUP BY CAST(FechaHora AS DATE)
                    ORDER BY Dia
                    """,
                    params_g,
                )
            )

        lote = _ejecutar_lote_selects(cursor, consultas_lote)
        tot_rows, sedes_pisos_rows, salas_rows, datos_horas, datos_escuelas, ultimos_rows = lote[:6]
        tot_row = tot_rows[0] if tot_rows else None
        total_hoy = int(tot_row[0] or 0) if tot_row else 0
        total_alumnos = int(tot_row[1] or 0) if tot_row else 0
        total_visitantes = int(tot_row[2] or 0) if tot_row else 0
        total_egresados = int(tot_row[3] or 0) if tot_row else 0
        total_personal = int(tot_row[4] or 0) if tot_row else 0
        total_docentes = int(tot_row[5] or 0) if tot_row else 0
        turno_manana = int(tot_row[6] or 0) if (tot_row and len(tot_row) > 6) else 0
        turno_tarde = int(tot_row[7] or 0) if (tot_row and len(tot_row) > 7) else 0
        turno_otro = int(tot_row[8] or 0) if (tot_row and len(tot_row) > 8) else 0
        turnos_dict = {"Mañana": turno_manana, "Tarde": turno_tarde, "Otro": turno_otro}
        turnos_pct = {
            k: round((v / total_hoy) * 100, 1) if total_hoy > 0 else 0.0
            for k, v in turnos_dict.items()
        }

        pisos_dict = {}
        sedes_dict = {}
        for sede_norm, piso, cant in sedes_pisos_rows:
            cant_int = int(cant or 0)
            if sede_norm == "Central":
                pisos_dict[piso] = pisos_dict.get(piso, 0) + cant_int
            else:
                sedes_dict[sede_norm] = sedes_dict.get(sede_norm, 0) + cant_int

        salas_dict = {}
        salas_ids = {}
        for row_s in salas_rows:
            piso, nombre_sala, cant = row_s[0], row_s[1], row_s[2]
            sala_id_val = row_s[3] if len(row_s) > 3 else None
            piso_key = str(piso)
            if piso_key not in salas_dict:
                salas_dict[piso_key] = {}
            salas_dict[piso_key][nombre_sala] = int(cant or 0)
            if sala_id_val is not None:
                salas_ids[nombre_sala] = int(sala_id_val)

        chart_horas_labels = [f"{int(row[0]):02d}:00" for row in datos_horas]
        chart_horas_values = [int(row[1] or 0) for row in datos_horas]

        chart_escuelas_labels = [row[0] for row in datos_escuelas]
        chart_escuelas_values = [int(row[1] or 0) for row in datos_escuelas]

        ultimos_crudos = []
        ultimos = []
        for row in ultimos_rows:
            fecha_str, hora_str = _formatear_fecha_hora(row[2])
            ultimos_crudos.append((row[0], row[1], hora_str, row[3], row[4], fecha_str, row[5], row[6]))
            ultimos.append(
                {
                    "nombre": row[0],
                    "piso": row[1],
                    "hora": hora_str,
                    "origen": row[3],
                    "tipo": row[4],
                    "fecha": fecha_str,
                    "sede": row[5],
                    "nombre_sala": row[6],
                }
            )

        chart_dias_labels = []
        chart_dias_values = []
        if es_multidia and len(lote) > 6:
            for dia_row in lote[6]:
                chart_dias_labels.append(_formatear_fecha_corta(dia_row[0]))
                chart_dias_values.append(int(dia_row[1] or 0))

        resultado = {
            "total_hoy": total_hoy,
            "total_alumnos": total_alumnos,
            "total_visitantes": total_visitantes,
            "total_egresados": total_egresados,
            "total_personal": total_personal,
            "total_docentes": total_docentes,
            "pisos": pisos_dict,
            "salas": salas_dict,
            "salas_ids": salas_ids,
            "sedes": sedes_dict,
            "sedes_comparativo": _construir_comparativo_sedes(pisos_dict, sedes_dict),
            "turnos": turnos_dict,
            "turnos_pct": turnos_pct,
            "chart_horas_labels": chart_horas_labels,
            "chart_horas_values": chart_horas_values,
            "chart_escuelas_labels": chart_escuelas_labels,
            "chart_escuelas_values": chart_escuelas_values,
            "chart_dias_labels": chart_dias_labels,
            "chart_dias_values": chart_dias_values,
            "ultimos": ultimos,
            "ultimos_crudos": ultimos_crudos,
            "filtro_label": filtro_label,
        }
        if usar_cache:
            _cache_set(cache_key, resultado, _ttl_para_rango(f_inicio, f_fin))
        return resultado
    finally:
        try:
            conn.close()
        except Exception:
            pass


def obtener_detalle_dashboard(
    f_inicio,
    f_fin,
    sede_filtro=None,
    piso_filtro=None,
    sala_id_filtro=None,
    hora_inicio=None,
    hora_fin=None,
    turno_filtro=None,
    tipo_usuario_filtro=None,
    busqueda=None,
    page=1,
    per_page=25,
    supervisor_sede=None,
    usar_cache=True,
):
    """
    Consultas de SOLO LECTURA en UNA sola conexión para /admin/detalle:
    resuelve sala_info (y validación RBAC de supervisor), KPIs, usuarios únicos,
    reingresos, turnos, comparativo periodo anterior, hora pico, tendencia diaria
    (si multi-día), desglose por salas y tabla paginada con buscador.
    """
    page = max(1, int(page or 1))
    per_page = int(per_page or 25)
    if per_page not in (25, 50, 100):
        per_page = 25
    q_clean = (busqueda or "").strip()

    cache_key = (
        "det",
        f_inicio or "",
        f_fin or "",
        sede_filtro or "",
        str(piso_filtro or ""),
        str(sala_id_filtro or ""),
        hora_inicio or "",
        hora_fin or "",
        turno_filtro or "",
        tipo_usuario_filtro or "",
        q_clean.lower(),
        page,
        per_page,
        supervisor_sede or "",
        _hoy_peru().isoformat(),
    )
    if usar_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    conn = get_db_connection()
    if not conn:
        return {}

    try:
        cursor = conn.cursor()
        offset = (page - 1) * per_page

        # 0. Resolver metadatos de sala en la MISMA conexión (evita 2da conexión TCP)
        sala_info = None
        if sala_id_filtro:
            sala_info = _leer_info_sala_en_cursor(cursor, sala_id_filtro)
            if sala_info and supervisor_sede and sala_info["sede"] != supervisor_sede:
                return {"forbidden": True}
            if sala_info and not sede_filtro:
                sede_filtro = sala_info["sede"]

        date_where_g, date_where_r, params_g, params_r, filtro_label = _construir_filtros_where(
            f_inicio=f_inicio,
            f_fin=f_fin,
            sede_filtro=sede_filtro,
            hora_inicio=hora_inicio,
            hora_fin=hora_fin,
            turno_filtro=turno_filtro,
            tipo_usuario_filtro=tipo_usuario_filtro,
            sala_id_filtro=sala_id_filtro,
            piso_filtro=piso_filtro,
        )

        # Agrupar todas las consultas analíticas y la página actual en UN solo batch SQL
        prev_ini, prev_fin, prev_lbl = _calcular_periodo_anterior(f_inicio, f_fin)
        es_multidia = _es_rango_multidia(f_inicio, f_fin)
        params_orig = params_r * 5

        joins_sql = """
            FROM RegistroIngresos R
            LEFT JOIN Alumnos A ON R.AlumnoID = A.AlumnoID
            LEFT JOIN Visitantes V ON R.VisitanteID = V.VisitanteID
            LEFT JOIN Egresados E ON R.EgresadoID = E.EgresadoID
            LEFT JOIN PersonalAdministrativo P ON R.PersonalID = P.PersonalID
            LEFT JOIN Docentes D ON R.DocenteID = D.DocenteID
            LEFT JOIN Salas S ON R.SalaID = S.SalaID
        """
        where_tabla = date_where_r
        params_tabla = list(params_r)
        if q_clean:
            like = f"%{q_clean}%"
            where_tabla += """
                AND (
                    COALESCE(A.NombreCompleto, V.NombreCompleto, E.NombreCompleto, P.ApellidosNombres, D.ApellidosNombres, '') LIKE ?
                    OR COALESCE(A.DNI, V.DNI, E.DNI, P.DNI, D.DNI, '') LIKE ?
                    OR COALESCE(A.CodigoMatricula, E.CodigoMatricula, '') LIKE ?
                    OR COALESCE(A.Escuela, V.Institucion, E.EscuelaProfesional, P.Oficina, D.Facultad, '') LIKE ?
                    OR ISNULL(S.NombreSala, '') LIKE ?
                )
            """
            params_tabla.extend([like, like, like, like, like])

        lote_det_sql = []
        idx_map = {}

        idx_map["kpis"] = len(lote_det_sql)
        lote_det_sql.append(
            (
                f"""
                SELECT
                    COUNT(*) AS total,
                    COUNT(DISTINCT COALESCE(
                        CASE WHEN R.AlumnoID IS NOT NULL THEN 'A:' + CAST(R.AlumnoID AS VARCHAR(20)) END,
                        CASE WHEN R.EgresadoID IS NOT NULL THEN 'E:' + CAST(R.EgresadoID AS VARCHAR(20)) END,
                        CASE WHEN R.DocenteID IS NOT NULL THEN 'D:' + CAST(R.DocenteID AS VARCHAR(20)) END,
                        CASE WHEN R.PersonalID IS NOT NULL THEN 'P:' + CAST(R.PersonalID AS VARCHAR(20)) END,
                        CASE WHEN R.VisitanteID IS NOT NULL THEN 'V:' + CAST(R.VisitanteID AS VARCHAR(20)) END
                    )) AS usuarios_unicos,
                    ISNULL(SUM(CASE WHEN R.TipoUsuario = 'Alumno' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN R.TipoUsuario = 'Egresado' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN R.TipoUsuario = 'Docente' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN R.TipoUsuario = 'Administrativo' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN R.TipoUsuario = 'Visitante' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN ISNULL(R.Turno, 'Otro') = 'Mañana' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN ISNULL(R.Turno, 'Otro') = 'Tarde' THEN 1 ELSE 0 END), 0),
                    ISNULL(SUM(CASE WHEN ISNULL(R.Turno, 'Otro') NOT IN ('Mañana', 'Tarde') THEN 1 ELSE 0 END), 0)
                FROM RegistroIngresos R
                WHERE {date_where_r}
                """,
                params_r,
            )
        )

        if prev_ini and prev_fin:
            _, prev_where_r, _, prev_params_r, _ = _construir_filtros_where(
                f_inicio=prev_ini,
                f_fin=prev_fin,
                sede_filtro=sede_filtro,
                hora_inicio=hora_inicio,
                hora_fin=hora_fin,
                turno_filtro=turno_filtro,
                tipo_usuario_filtro=tipo_usuario_filtro,
                sala_id_filtro=sala_id_filtro,
                piso_filtro=piso_filtro,
            )
            idx_map["prev"] = len(lote_det_sql)
            lote_det_sql.append((f"SELECT COUNT(*) FROM RegistroIngresos R WHERE {prev_where_r}", prev_params_r))

        idx_map["horas"] = len(lote_det_sql)
        lote_det_sql.append(
            (
                f"""
                SELECT DATEPART(HOUR, R.FechaHora) AS Hora, COUNT(*) AS Cantidad
                FROM RegistroIngresos R
                WHERE {date_where_r}
                GROUP BY DATEPART(HOUR, R.FechaHora)
                ORDER BY Hora
                """,
                params_r,
            )
        )

        idx_map["orig"] = len(lote_det_sql)
        lote_det_sql.append(
            (
                f"""
                SELECT TOP 8 Origen, COUNT(*) AS Cantidad FROM (
                    SELECT A.Escuela AS Origen FROM RegistroIngresos R JOIN Alumnos A ON R.AlumnoID = A.AlumnoID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(A.Escuela)), '') IS NOT NULL
                    UNION ALL
                    SELECT V.Institucion AS Origen FROM RegistroIngresos R JOIN Visitantes V ON R.VisitanteID = V.VisitanteID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(V.Institucion)), '') IS NOT NULL
                    UNION ALL
                    SELECT E.EscuelaProfesional AS Origen FROM RegistroIngresos R JOIN Egresados E ON R.EgresadoID = E.EgresadoID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(E.EscuelaProfesional)), '') IS NOT NULL
                    UNION ALL
                    SELECT P.Oficina AS Origen FROM RegistroIngresos R JOIN PersonalAdministrativo P ON R.PersonalID = P.PersonalID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(P.Oficina)), '') IS NOT NULL
                    UNION ALL
                    SELECT D.Facultad AS Origen FROM RegistroIngresos R JOIN Docentes D ON R.DocenteID = D.DocenteID
                    WHERE {date_where_r} AND NULLIF(LTRIM(RTRIM(D.Facultad)), '') IS NOT NULL
                ) AS T
                GROUP BY Origen
                ORDER BY Cantidad DESC
                """,
                params_orig,
            )
        )

        if not sala_id_filtro:
            idx_map["salas"] = len(lote_det_sql)
            lote_det_sql.append(
                (
                    f"""
                    SELECT S.SalaID, S.NombreSala, S.Piso, ISNULL(S.Sede, 'Central'), COUNT(R.RegistroID) AS Cantidad
                    FROM RegistroIngresos R
                    JOIN Salas S ON R.SalaID = S.SalaID
                    WHERE {date_where_r}
                    GROUP BY S.SalaID, S.NombreSala, S.Piso, ISNULL(S.Sede, 'Central')
                    ORDER BY Cantidad DESC, S.NombreSala
                    """,
                    params_r,
                )
            )

        if es_multidia:
            idx_map["dias"] = len(lote_det_sql)
            lote_det_sql.append(
                (
                    f"""
                    SELECT CAST(R.FechaHora AS DATE) AS Dia, COUNT(*)
                    FROM RegistroIngresos R
                    WHERE {date_where_r}
                    GROUP BY CAST(R.FechaHora AS DATE)
                    ORDER BY Dia
                    """,
                    params_r,
                )
            )

        if q_clean:
            idx_map["cnt_q"] = len(lote_det_sql)
            lote_det_sql.append((f"SELECT COUNT(*) {joins_sql} WHERE {where_tabla}", tuple(params_tabla)))

        idx_map["tabla"] = len(lote_det_sql)
        lote_det_sql.append(
            (
                f"""
                SELECT
                    R.RegistroID,
                    R.FechaHora,
                    COALESCE(A.NombreCompleto, V.NombreCompleto, E.NombreCompleto, P.ApellidosNombres, D.ApellidosNombres, 'Sin nombre'),
                    COALESCE(A.DNI, V.DNI, E.DNI, P.DNI, D.DNI, ''),
                    COALESCE(A.CodigoMatricula, E.CodigoMatricula, ''),
                    COALESCE(
                        NULLIF(R.TipoUsuario, ''),
                        CASE
                            WHEN R.VisitanteID IS NOT NULL THEN 'Visitante'
                            WHEN R.EgresadoID IS NOT NULL THEN 'Egresado'
                            WHEN R.PersonalID IS NOT NULL THEN 'Administrativo'
                            WHEN R.DocenteID IS NOT NULL THEN 'Docente'
                            ELSE 'Alumno'
                        END
                    ),
                    COALESCE(A.Escuela, V.Institucion, E.EscuelaProfesional, P.Oficina, D.Facultad, ''),
                    ISNULL(R.Sede, 'Central'),
                    R.Piso,
                    ISNULL(S.NombreSala, 'N/A'),
                    ISNULL(R.Turno, 'Otro')
                {joins_sql}
                WHERE {where_tabla}
                ORDER BY R.FechaHora DESC
                OFFSET ? ROWS FETCH NEXT ? ROWS ONLY
                """,
                tuple(params_tabla) + (offset, per_page),
            )
        )

        lote_det = _ejecutar_lote_selects(cursor, lote_det_sql)

        krows = lote_det[idx_map["kpis"]]
        krow = krows[0] if krows else (0,) * 10
        total = int(krow[0] or 0)
        usuarios_unicos = int(krow[1] or 0)
        reingresos = max(0, total - usuarios_unicos)
        promedio_por_usuario = round(total / usuarios_unicos, 2) if usuarios_unicos > 0 else 0.0

        perfiles = {
            "Alumno": int(krow[2] or 0),
            "Egresado": int(krow[3] or 0),
            "Docente": int(krow[4] or 0),
            "Administrativo": int(krow[5] or 0),
            "Visitante": int(krow[6] or 0),
        }
        turnos = {
            "Mañana": int(krow[7] or 0),
            "Tarde": int(krow[8] or 0),
            "Otro": int(krow[9] or 0),
        }
        turnos_pct = {
            k: round((v / total) * 100, 1) if total > 0 else 0.0
            for k, v in turnos.items()
        }

        comparativo = {
            "disponible": False,
            "etiqueta": None,
            "anterior": 0,
            "delta_abs": 0,
            "delta_pct": None,
        }
        if "prev" in idx_map:
            prev_rows = lote_det[idx_map["prev"]]
            prev_total = int(prev_rows[0][0] or 0) if prev_rows else 0
            comparativo["etiqueta"] = prev_lbl
            comparativo["anterior"] = prev_total
            comparativo["delta_abs"] = total - prev_total
            if prev_total > 0:
                comparativo["disponible"] = True
                comparativo["delta_pct"] = round(((total - prev_total) / prev_total) * 100, 1)

        horas_rows = lote_det[idx_map["horas"]]
        chart_horas_labels = [f"{int(r[0]):02d}:00" for r in horas_rows]
        chart_horas_values = [int(r[1] or 0) for r in horas_rows]
        hora_pico = None
        if horas_rows:
            pico_row = max(horas_rows, key=lambda r: int(r[1] or 0))
            h_int = int(pico_row[0])
            hora_pico = {
                "franja": f"{h_int:02d}:00 – {h_int + 1:02d}:00",
                "cantidad": int(pico_row[1] or 0),
            }

        orig_rows = lote_det[idx_map["orig"]]
        chart_escuelas_labels = [r[0] for r in orig_rows]
        chart_escuelas_values = [int(r[1] or 0) for r in orig_rows]

        salas_desglose = []
        if "salas" in idx_map:
            for r in lote_det[idx_map["salas"]]:
                cant_s = int(r[4] or 0)
                salas_desglose.append(
                    {
                        "sala_id": int(r[0]),
                        "nombre": r[1],
                        "piso": int(r[2]) if r[2] is not None else None,
                        "sede": r[3],
                        "cantidad": cant_s,
                        "pct": round((cant_s / total) * 100, 1) if total > 0 else 0.0,
                    }
                )

        chart_dias_labels = []
        chart_dias_values = []
        if "dias" in idx_map:
            for dr in lote_det[idx_map["dias"]]:
                chart_dias_labels.append(_formatear_fecha_corta(dr[0]))
                chart_dias_values.append(int(dr[1] or 0))

        if "cnt_q" in idx_map:
            cnt_rows = lote_det[idx_map["cnt_q"]]
            total_filtrado = int(cnt_rows[0][0] or 0) if cnt_rows else 0
        else:
            total_filtrado = total

        total_pages = max(1, (total_filtrado + per_page - 1) // per_page)
        tabla_rows = lote_det[idx_map["tabla"]]
        if page > total_pages:
            page = total_pages
            offset = (page - 1) * per_page
            cursor.execute(lote_det_sql[idx_map["tabla"]][0], tuple(params_tabla) + (offset, per_page))
            tabla_rows = cursor.fetchall()

        registros = []
        for r in tabla_rows:
            fecha_str, hora_str = _formatear_fecha_hora(r[1])
            registros.append(
                {
                    "id": r[0],
                    "fecha": fecha_str,
                    "hora": hora_str,
                    "nombre": r[2],
                    "dni": r[3],
                    "codigo": r[4],
                    "tipo": r[5],
                    "origen": r[6],
                    "sede": r[7],
                    "piso": r[8],
                    "sala": r[9],
                    "turno": r[10],
                }
            )

        resultado = {
            "sala_info": sala_info,
            "sede_efectiva": sede_filtro,
            "total": total,
            "usuarios_unicos": usuarios_unicos,
            "reingresos": reingresos,
            "promedio_por_usuario": promedio_por_usuario,
            "perfiles": perfiles,
            "turnos": turnos,
            "turnos_pct": turnos_pct,
            "comparativo": comparativo,
            "hora_pico": hora_pico,
            "chart_horas_labels": chart_horas_labels,
            "chart_horas_values": chart_horas_values,
            "chart_escuelas_labels": chart_escuelas_labels,
            "chart_escuelas_values": chart_escuelas_values,
            "chart_dias_labels": chart_dias_labels,
            "chart_dias_values": chart_dias_values,
            "salas_desglose": salas_desglose,
            "registros": registros,
            "total_filtrado": total_filtrado,
            "page": page,
            "per_page": per_page,
            "total_pages": total_pages,
            "filtro_label": filtro_label,
        }
        if usar_cache:
            _cache_set(cache_key, resultado, _ttl_para_rango(f_inicio, f_fin))
        return resultado
    finally:
        try:
            conn.close()
        except Exception:
            pass


def obtener_registros_csv(
    f_inicio,
    f_fin,
    sede_filtro=None,
    hora_inicio=None,
    hora_fin=None,
    turno_filtro=None,
    tipo_usuario_filtro=None,
    sala_id_filtro=None,
    piso_filtro=None,
    busqueda=None,
):
    conn = get_db_connection()
    if not conn:
        return []

    try:
        cursor = conn.cursor()

        _, date_where_r, _, params_r, _ = _construir_filtros_where(
            f_inicio=f_inicio,
            f_fin=f_fin,
            sede_filtro=sede_filtro,
            hora_inicio=hora_inicio,
            hora_fin=hora_fin,
            turno_filtro=turno_filtro,
            tipo_usuario_filtro=tipo_usuario_filtro,
            sala_id_filtro=sala_id_filtro,
            piso_filtro=piso_filtro,
        )

        params_list = list(params_r)
        q_clean = (busqueda or "").strip()
        if q_clean:
            like = f"%{q_clean}%"
            date_where_r += """
                AND (
                    COALESCE(A.NombreCompleto, V.NombreCompleto, E.NombreCompleto, P.ApellidosNombres, D.ApellidosNombres, '') LIKE ?
                    OR COALESCE(A.DNI, V.DNI, E.DNI, P.DNI, D.DNI, '') LIKE ?
                    OR COALESCE(A.CodigoMatricula, E.CodigoMatricula, '') LIKE ?
                    OR COALESCE(A.Escuela, V.Institucion, E.EscuelaProfesional, P.Oficina, D.Facultad, '') LIKE ?
                    OR ISNULL(S.NombreSala, '') LIKE ?
                )
            """
            params_list.extend([like, like, like, like, like])

        sql = f"""
            SELECT
                R.RegistroID AS ID,
                COALESCE(
                    A.NombreCompleto,
                    V.NombreCompleto,
                    E.NombreCompleto,
                    P.ApellidosNombres,
                    D.ApellidosNombres,
                    'Sin nombre'
                ) AS Usuario,
                COALESCE(
                    A.DNI,
                    V.DNI,
                    E.DNI,
                    P.DNI,
                    D.DNI,
                    ''
                ) AS DNI,
                COALESCE(
                    A.CodigoMatricula,
                    E.CodigoMatricula,
                    ''
                ) AS CodigoMatricula,
                COALESCE(
                    NULLIF(R.TipoUsuario, ''),
                    CASE
                        WHEN R.AlumnoID IS NOT NULL THEN 'Alumno'
                        WHEN R.VisitanteID IS NOT NULL THEN 'Visitante'
                        WHEN R.EgresadoID IS NOT NULL THEN 'Egresado'
                        WHEN R.PersonalID IS NOT NULL THEN 'Administrativo'
                        WHEN R.DocenteID IS NOT NULL THEN 'Docente'
                        ELSE 'Desconocido'
                    END
                ) AS Perfil,
                ISNULL(R.Sede, 'Central') AS Sede,
                R.Piso AS Piso,
                ISNULL(S.NombreSala, 'N/A') AS Sala,
                ISNULL(R.Turno, 'Sin Turno') AS Turno,
                R.FechaHora,
                COALESCE(
                    A.Facultad,
                    E.Facultad,
                    D.Facultad,
                    P.Oficina,
                    V.Institucion,
                    ''
                ) AS FacultadArea,
                COALESCE(
                    A.Escuela,
                    E.EscuelaProfesional,
                    V.Institucion,
                    P.Oficina,
                    D.Facultad,
                    ''
                ) AS Origen
            FROM RegistroIngresos R
            LEFT JOIN Alumnos A ON R.AlumnoID = A.AlumnoID
            LEFT JOIN Visitantes V ON R.VisitanteID = V.VisitanteID
            LEFT JOIN Egresados E ON R.EgresadoID = E.EgresadoID
            LEFT JOIN PersonalAdministrativo P ON R.PersonalID = P.PersonalID
            LEFT JOIN Docentes D ON R.DocenteID = D.DocenteID
            LEFT JOIN Salas S ON R.SalaID = S.SalaID
            WHERE {date_where_r}
            ORDER BY R.FechaHora DESC
        """

        cursor.execute(sql, tuple(params_list))
        resultados = []
        for row in cursor.fetchall():
            fecha_str, hora_str = _formatear_fecha_hora(row[9])
            resultados.append(
                (
                    row[0],
                    row[1],
                    row[2],
                    row[3],
                    row[4],
                    row[5],
                    row[6],
                    row[7],
                    row[8],
                    fecha_str,
                    hora_str,
                    row[10],
                    row[11],
                )
            )
        return resultados

    finally:
        try:
            conn.close()
        except Exception:
            pass
