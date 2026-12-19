from flask import Blueprint, render_template, request, Response, session, send_file, jsonify, abort
from utils.queries_dashboard import (
    obtener_datos_dashboard,
    obtener_detalle_dashboard,
    obtener_info_sala,
    obtener_registros_csv,
)
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
import csv
import json
import time
import io
import pandas as pd

# El Blueprint para el dashboard y la raíz de /admin
admin_dashboard_bp = Blueprint('admin_dashboard', __name__, url_prefix='/admin')

SEDES_VALIDAS = ['Todas', 'Central', 'La Merced', 'Tarma', 'Oxapampa', 'Paucartambo', 'Yanahuanca']
TURNOS_VALIDOS = ['Todos', 'Mañana', 'Tarde', 'Otro']
TIPOS_USUARIO_VALIDOS = ['Todos', 'Alumno', 'Egresado', 'Docente', 'Administrativo', 'Visitante']

COLUMNAS_EXPORTACION = [
    'ID',
    'Usuario',
    'DNI',
    'Código Matrícula',
    'Perfil',
    'Sede',
    'Piso',
    'Sala',
    'Turno',
    'Fecha',
    'Hora',
    'Facultad / Área',
    'Escuela / Institución / Oficina',
]


def _parse_int_positivo(val):
    if val is None:
        return None
    s = str(val).strip()
    if s.isdigit() and int(s) > 0:
        return int(s)
    return None


def _extraer_filtros_request(estricto_supervisor=False):
    """
    Extrae y normaliza filtros del query string respetando RBAC de Supervisor.
    Si estricto_supervisor=True y un Supervisor solicita explícitamente otra sede,
    lanza HTTP 403 en lugar de sobrescribir silenciosamente.
    """
    f_inicio = (request.args.get('inicio') or '').strip() or None
    f_fin = (request.args.get('fin') or '').strip() or None
    hora_inicio = (request.args.get('hora_inicio') or '').strip() or None
    hora_fin = (request.args.get('hora_fin') or '').strip() or None

    sede_req = (request.args.get('sede') or '').strip()
    if session.get('admin_rol') == 'Supervisor':
        sede_sup = (session.get('admin_sede') or '').strip()
        if not sede_sup:
            abort(403)
        if estricto_supervisor and sede_req and sede_req != 'Todas' and sede_req != sede_sup:
            abort(403)
        sede_filtro = sede_sup
    else:
        sede_filtro = sede_req if sede_req in SEDES_VALIDAS and sede_req != 'Todas' else None

    turno_req = (request.args.get('turno') or '').strip()
    turno_filtro = turno_req if turno_req in TURNOS_VALIDOS and turno_req != 'Todos' else None

    tipo_req = (request.args.get('tipo_usuario') or '').strip()
    tipo_usuario_filtro = tipo_req if tipo_req in TIPOS_USUARIO_VALIDOS and tipo_req != 'Todos' else None

    piso_filtro = _parse_int_positivo(request.args.get('piso'))
    sala_id_filtro = _parse_int_positivo(request.args.get('sala_id'))
    busqueda = (request.args.get('q') or '').strip()[:120] or None

    return {
        'f_inicio': f_inicio,
        'f_fin': f_fin,
        'hora_inicio': hora_inicio,
        'hora_fin': hora_fin,
        'sede_filtro': sede_filtro,
        'turno_filtro': turno_filtro,
        'tipo_usuario_filtro': tipo_usuario_filtro,
        'piso_filtro': piso_filtro,
        'sala_id_filtro': sala_id_filtro,
        'busqueda': busqueda,
    }


def _consultar_dashboard(filtros, usar_cache=True):
    """Invoca obtener_datos_dashboard preservando firma posicional cuando no hay filtros extra."""
    kwargs = {}
    if filtros['turno_filtro']:
        kwargs['turno_filtro'] = filtros['turno_filtro']
    if filtros['tipo_usuario_filtro']:
        kwargs['tipo_usuario_filtro'] = filtros['tipo_usuario_filtro']
    if not usar_cache:
        kwargs['usar_cache'] = False
    return obtener_datos_dashboard(
        filtros['f_inicio'],
        filtros['f_fin'],
        filtros['sede_filtro'],
        filtros['hora_inicio'],
        filtros['hora_fin'],
        **kwargs,
    )


def _construir_payload_live(dash_data):
    return {
        'total_hoy': dash_data.get('total_hoy', 0),
        'total_alumnos': dash_data.get('total_alumnos', 0),
        'total_visitantes': dash_data.get('total_visitantes', 0),
        'total_egresados': dash_data.get('total_egresados', 0),
        'total_personal': dash_data.get('total_personal', 0),
        'total_docentes': dash_data.get('total_docentes', 0),
        'pisos': dash_data.get('pisos', {}),
        'salas': dash_data.get('salas', {}),
        'salas_ids': dash_data.get('salas_ids', {}),
        'sedes': dash_data.get('sedes', {}),
        'sedes_comparativo': dash_data.get('sedes_comparativo', []),
        'turnos': dash_data.get('turnos', {'Mañana': 0, 'Tarde': 0, 'Otro': 0}),
        'turnos_pct': dash_data.get('turnos_pct', {'Mañana': 0.0, 'Tarde': 0.0, 'Otro': 0.0}),
        'chart_horas_labels': dash_data.get('chart_horas_labels', []),
        'chart_horas_values': dash_data.get('chart_horas_values', []),
        'chart_escuelas_labels': dash_data.get('chart_escuelas_labels', []),
        'chart_escuelas_values': dash_data.get('chart_escuelas_values', []),
        'ultimos': dash_data.get('ultimos', []),
    }


def _construir_contexto_titulo_detalle(filtros, sala_info):
    """Construye título y breadcrumb legible para /admin/detalle."""
    crumbs = [('Resumen General', '/admin/')]
    if sala_info:
        sede_sala = sala_info['sede']
        crumbs.append((f"Sede {sede_sala}", f"/admin/detalle?sede={sede_sala}"))
        if sede_sala == 'Central' and sala_info.get('piso'):
            piso_s = sala_info['piso']
            crumbs.append((f"Piso {piso_s}", f"/admin/detalle?sede=Central&piso={piso_s}"))
        crumbs.append((sala_info['nombre'], None))
        titulo = sala_info['nombre']
        subtitulo = f"Sede {sede_sala}" + (f" · Piso {sala_info['piso']}" if sala_info.get('piso') else "")
        return titulo, subtitulo, crumbs

    if filtros['sede_filtro'] and filtros['piso_filtro']:
        crumbs.append((f"Sede {filtros['sede_filtro']}", f"/admin/detalle?sede={filtros['sede_filtro']}"))
        crumbs.append((f"Piso {filtros['piso_filtro']}", None))
        return f"Sede {filtros['sede_filtro']} · Piso {filtros['piso_filtro']}", "Desglose por salas y accesos del piso", crumbs

    if filtros['sede_filtro']:
        crumbs.append((f"Sede {filtros['sede_filtro']}", None))
        return f"Detalle de Sede: {filtros['sede_filtro']}", "Afluencia, horarios, orígenes y registros de la sede", crumbs

    if filtros['tipo_usuario_filtro']:
        crumbs.append((f"Perfil: {filtros['tipo_usuario_filtro']}", None))
        return f"Ingresos de {filtros['tipo_usuario_filtro']}", "Detalle consolidado por perfil de usuario", crumbs

    crumbs.append(('Detalle General de Ingresos', None))
    return "Detalle General de Ingresos", "Explorador completo de accesos registrados", crumbs


@admin_dashboard_bp.route('/')
def admin_dashboard():
    filtros = _extraer_filtros_request()
    dash_data = _consultar_dashboard(filtros, usar_cache=True) or {}

    return render_template(
        'admin_dashboard.html',
        total_hoy=dash_data.get('total_hoy', 0),
        total_alumnos=dash_data.get('total_alumnos', 0),
        total_visitantes=dash_data.get('total_visitantes', 0),
        total_egresados=dash_data.get('total_egresados', 0),
        total_personal=dash_data.get('total_personal', 0),
        total_docentes=dash_data.get('total_docentes', 0),
        pisos=dash_data.get('pisos', {}),
        salas=dash_data.get('salas', {}),
        salas_ids=dash_data.get('salas_ids', {}),
        sedes=dash_data.get('sedes', {}),
        sedes_comparativo=dash_data.get('sedes_comparativo', []),
        turnos=dash_data.get('turnos', {'Mañana': 0, 'Tarde': 0, 'Otro': 0}),
        turnos_pct=dash_data.get('turnos_pct', {'Mañana': 0.0, 'Tarde': 0.0, 'Otro': 0.0}),
        ultimos=dash_data.get('ultimos_crudos', []),
        labels_horas=dash_data.get('chart_horas_labels', []),
        data_horas=dash_data.get('chart_horas_values', []),
        labels_escuelas=dash_data.get('chart_escuelas_labels', []),
        data_escuelas=dash_data.get('chart_escuelas_values', []),
        labels_dias=dash_data.get('chart_dias_labels', []),
        data_dias=dash_data.get('chart_dias_values', []),
        filtro_label=dash_data.get('filtro_label', 'Datos de Hoy'),
        params_inicio=filtros['f_inicio'] or '',
        params_fin=filtros['f_fin'] or '',
        params_hora_inicio=filtros['hora_inicio'] or '',
        params_hora_fin=filtros['hora_fin'] or '',
        params_sede=filtros['sede_filtro'] or 'Todas',
        params_turno=filtros['turno_filtro'] or 'Todos',
        params_tipo_usuario=filtros['tipo_usuario_filtro'] or 'Todos',
        sedes_opciones=SEDES_VALIDAS,
        turnos_opciones=TURNOS_VALIDOS,
        tipos_usuario_opciones=TIPOS_USUARIO_VALIDOS,
    )


@admin_dashboard_bp.route('/detalle')
def admin_dashboard_detalle():
    """Sub-dashboard interactivo de drill-down en UNA sola conexión SQL."""
    filtros = _extraer_filtros_request(estricto_supervisor=True)
    supervisor_sede = session.get('admin_sede') if session.get('admin_rol') == 'Supervisor' else None

    page = _parse_int_positivo(request.args.get('page')) or 1
    per_page = _parse_int_positivo(request.args.get('per_page')) or 25
    if per_page not in (25, 50, 100):
        per_page = 25

    detalle = obtener_detalle_dashboard(
        f_inicio=filtros['f_inicio'],
        f_fin=filtros['f_fin'],
        sede_filtro=filtros['sede_filtro'],
        piso_filtro=filtros['piso_filtro'],
        sala_id_filtro=filtros['sala_id_filtro'],
        hora_inicio=filtros['hora_inicio'],
        hora_fin=filtros['hora_fin'],
        turno_filtro=filtros['turno_filtro'],
        tipo_usuario_filtro=filtros['tipo_usuario_filtro'],
        busqueda=filtros['busqueda'],
        page=page,
        per_page=per_page,
        supervisor_sede=supervisor_sede,
    ) or {}

    if detalle.get('forbidden'):
        abort(403)

    sala_info = detalle.get('sala_info')
    if detalle.get('sede_efectiva') and not filtros['sede_filtro']:
        filtros['sede_filtro'] = detalle['sede_efectiva']

    titulo_detalle, subtitulo_detalle, breadcrumbs = _construir_contexto_titulo_detalle(filtros, sala_info)

    return render_template(
        'admin_dashboard_detalle.html',
        titulo_detalle=titulo_detalle,
        subtitulo_detalle=subtitulo_detalle,
        breadcrumbs=breadcrumbs,
        sala_info=sala_info,
        detalle=detalle,
        filtro_label=detalle.get('filtro_label', 'Datos de Hoy'),
        params_inicio=filtros['f_inicio'] or '',
        params_fin=filtros['f_fin'] or '',
        params_hora_inicio=filtros['hora_inicio'] or '',
        params_hora_fin=filtros['hora_fin'] or '',
        params_sede=filtros['sede_filtro'] or '',
        params_piso=filtros['piso_filtro'] or '',
        params_sala_id=filtros['sala_id_filtro'] or '',
        params_turno=filtros['turno_filtro'] or 'Todos',
        params_tipo_usuario=filtros['tipo_usuario_filtro'] or 'Todos',
        params_q=filtros['busqueda'] or '',
        params_per_page=detalle.get('per_page', per_page),
        turnos_opciones=TURNOS_VALIDOS,
        tipos_usuario_opciones=TIPOS_USUARIO_VALIDOS,
    )


@admin_dashboard_bp.route('/api/dashboard_stream')
def api_dashboard_stream():
    filtros = _extraer_filtros_request()
    filtros['f_inicio'] = None
    filtros['f_fin'] = None

    def generate():
        consecutive_errors = 0
        max_consecutive_errors = 3
        try:
            while True:
                try:
                    dash_data = _consultar_dashboard(filtros, usar_cache=False)
                    if not dash_data or 'total_hoy' not in dash_data:
                        raise RuntimeError("No se pudieron obtener datos del dashboard desde la base de datos.")

                    payload = _construir_payload_live(dash_data)
                    consecutive_errors = 0
                    yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except GeneratorExit:
                    break
                except Exception as e:
                    consecutive_errors += 1
                    print(f"SSE Error ({consecutive_errors}/{max_consecutive_errors}): {e}")
                    if consecutive_errors >= max_consecutive_errors:
                        try:
                            yield f"event: error\ndata: {json.dumps({'error': 'Conexión interrumpida con la base de datos. Stream finalizado.'}, ensure_ascii=False)}\n\n"
                        except GeneratorExit:
                            pass
                        break

                time.sleep(5)
        except GeneratorExit:
            pass

    return Response(generate(), mimetype='text/event-stream')


@admin_dashboard_bp.route('/api/dashboard_data')
def api_dashboard_data():
    """
    Endpoint de respaldo HTTP Polling para proxies y túneles web (Cloudflare / Ngrok / Render).
    """
    filtros = _extraer_filtros_request()
    filtros['f_inicio'] = None
    filtros['f_fin'] = None
    try:
        dash_data = _consultar_dashboard(filtros, usar_cache=False)
        if not dash_data or 'total_hoy' not in dash_data:
            return jsonify({'status': 'error', 'msg': 'No se pudieron obtener datos del dashboard.'}), 503
        payload = _construir_payload_live(dash_data)
        payload['status'] = 'success'
        return jsonify(payload)
    except Exception as e:
        return jsonify({'status': 'error', 'msg': str(e)}), 500


def _validar_sala_supervisor(filtros):
    if filtros['sala_id_filtro'] and session.get('admin_rol') == 'Supervisor':
        sala_info = obtener_info_sala(filtros['sala_id_filtro'])
        if sala_info and sala_info['sede'] != session.get('admin_sede'):
            abort(403)
        return sala_info
    return None


@admin_dashboard_bp.route('/exportar_ingresos_csv')
def exportar_ingresos_csv():
    """Exportación CSV ligera UTF-8 con BOM para descargas rápidas de grandes volúmenes."""
    filtros = _extraer_filtros_request(estricto_supervisor=True)
    _validar_sala_supervisor(filtros)

    registros = obtener_registros_csv(
        filtros['f_inicio'],
        filtros['f_fin'],
        filtros['sede_filtro'],
        filtros['hora_inicio'],
        filtros['hora_fin'],
        turno_filtro=filtros['turno_filtro'],
        tipo_usuario_filtro=filtros['tipo_usuario_filtro'],
        sala_id_filtro=filtros['sala_id_filtro'],
        piso_filtro=filtros['piso_filtro'],
        busqueda=filtros['busqueda'],
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNAS_EXPORTACION)
    for row in registros:
        writer.writerow(tuple(row))

    csv_bytes = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    if filtros['f_inicio'] and filtros['f_fin']:
        filename = f"Reporte_Ingresos_{filtros['f_inicio']}_al_{filtros['f_fin']}.csv"
    else:
        filename = "Reporte_Ingresos_Hoy.csv"

    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@admin_dashboard_bp.route('/exportar_ingresos_excel')
def exportar_ingresos_excel():
    filtros = _extraer_filtros_request(estricto_supervisor=True)
    _validar_sala_supervisor(filtros)

    registros = obtener_registros_csv(
        filtros['f_inicio'],
        filtros['f_fin'],
        filtros['sede_filtro'],
        filtros['hora_inicio'],
        filtros['hora_fin'],
        turno_filtro=filtros['turno_filtro'],
        tipo_usuario_filtro=filtros['tipo_usuario_filtro'],
        sala_id_filtro=filtros['sala_id_filtro'],
        piso_filtro=filtros['piso_filtro'],
        busqueda=filtros['busqueda'],
    )

    datos_limpios = [tuple(r) for r in registros]
    df = pd.DataFrame(datos_limpios, columns=COLUMNAS_EXPORTACION)

    output = io.BytesIO()

    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Ingresos')

        ws = writer.sheets['Ingresos']

        header_fill = PatternFill("solid", fgColor="1F4E78")
        header_font = Font(color="FFFFFF", bold=True)
        thin_border = Border(
            left=Side(style='thin', color='D9E2F3'),
            right=Side(style='thin', color='D9E2F3'),
            top=Side(style='thin', color='D9E2F3'),
            bottom=Side(style='thin', color='D9E2F3')
        )

        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = thin_border

        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.border = thin_border
                cell.alignment = Alignment(vertical="center")

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        for column_cells in ws.columns:
            max_length = 0
            column_letter = get_column_letter(column_cells[0].column)

            for cell in column_cells:
                try:
                    if cell.value:
                        max_length = max(max_length, len(str(cell.value)))
                except Exception:
                    pass

            adjusted_width = min(max_length + 3, 45)
            ws.column_dimensions[column_letter].width = adjusted_width

        ws.row_dimensions[1].height = 22

    output.seek(0)

    if filtros['f_inicio'] and filtros['f_fin']:
        filename = f"Reporte_Ingresos_{filtros['f_inicio']}_al_{filtros['f_fin']}.xlsx"
    else:
        filename = "Reporte_Ingresos_Hoy.xlsx"

    return send_file(
        output,
        download_name=filename,
        as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


@admin_dashboard_bp.route('/imprimir_reporte')
def imprimir_reporte():
    filtros = _extraer_filtros_request(estricto_supervisor=True)
    sala_info = None
    if filtros['sala_id_filtro']:
        sala_info = obtener_info_sala(filtros['sala_id_filtro'])
        if sala_info and session.get('admin_rol') == 'Supervisor' and sala_info['sede'] != session.get('admin_sede'):
            abort(403)

    registros = obtener_registros_csv(
        filtros['f_inicio'],
        filtros['f_fin'],
        filtros['sede_filtro'],
        filtros['hora_inicio'],
        filtros['hora_fin'],
        turno_filtro=filtros['turno_filtro'],
        tipo_usuario_filtro=filtros['tipo_usuario_filtro'],
        sala_id_filtro=filtros['sala_id_filtro'],
        piso_filtro=filtros['piso_filtro'],
        busqueda=filtros['busqueda'],
    )

    if filtros['f_inicio'] and filtros['f_fin']:
        if filtros['f_inicio'] == filtros['f_fin']:
            titulo = f"Reporte de Ingresos del {filtros['f_inicio']}"
        else:
            titulo = f"Reporte de Ingresos desde {filtros['f_inicio']} hasta {filtros['f_fin']}"
    else:
        titulo = "Reporte de Ingresos de Hoy"

    if filtros['hora_inicio'] and filtros['hora_fin']:
        titulo += f" (De {filtros['hora_inicio']} a {filtros['hora_fin']})"
    if sala_info:
        titulo += f" · {sala_info['nombre']}"
    elif filtros['sede_filtro']:
        titulo += f" · Sede: {filtros['sede_filtro']}"
        if filtros['piso_filtro']:
            titulo += f" · Piso {filtros['piso_filtro']}"
    if filtros['turno_filtro']:
        titulo += f" · Turno: {filtros['turno_filtro']}"
    if filtros['tipo_usuario_filtro']:
        titulo += f" · Perfil: {filtros['tipo_usuario_filtro']}"

    return render_template('admin_reporte_print.html', registros=registros, titulo=titulo)
