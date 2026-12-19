// FUNCIONES JS AISLADAS DE ADMIN DASHBOARD
let chartHorasInstance = null;
let chartEscuelasInstance = null;
let chartDiasInstance = null;
let dashboardEvtSource = null;

function cerrarStreamDashboard() {
    if (dashboardEvtSource) {
        try { dashboardEvtSource.close(); } catch (e) {}
        dashboardEvtSource = null;
    }
    if (window.pollingInterval) {
        clearInterval(window.pollingInterval);
        window.pollingInterval = null;
    }
}

window.addEventListener('beforeunload', cerrarStreamDashboard);

function escaparHTML(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function inicializarGraficos(labelsHoras, dataHoras, labelsOrigenes, dataOrigenes, labelsDias = [], dataDias = []) {
    // GRÁFICO HORAS
    const ctxHoras = document.getElementById('chartHoras');
    if (ctxHoras) {
        if (chartHorasInstance) chartHorasInstance.destroy();
        chartHorasInstance = new Chart(ctxHoras, {
            type: 'line',
            data: {
                labels: labelsHoras || [],
                datasets: [{
                    label: 'Ingresos',
                    data: dataHoras || [],
                    borderColor: '#3b82f6',
                    backgroundColor: 'rgba(59, 130, 246, 0.1)',
                    borderWidth: 2,
                    tension: 0.3,
                    fill: true,
                    pointRadius: 4
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                layout: { padding: { top: 8, right: 8, bottom: 2, left: 2 } },
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true, grace: '10%', ticks: { precision: 0 } } }
            }
        });
    }

    // GRÁFICO ORÍGENES
    const ctxEscuelas = document.getElementById('chartEscuelas');
    if (ctxEscuelas) {
        if (chartEscuelasInstance) chartEscuelasInstance.destroy();
        chartEscuelasInstance = new Chart(ctxEscuelas, {
            type: 'doughnut',
            data: {
                labels: labelsOrigenes || [],
                datasets: [{
                    label: 'Cantidad',
                    data: dataOrigenes || [],
                    backgroundColor: ['#f97316', '#3b82f6', '#10b981', '#8b5cf6', '#f43f5e', '#14b8a6', '#eab308'],
                    hoverOffset: 4,
                    borderWidth: 2
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: true,
                        position: 'right',
                        labels: { boxWidth: 10, padding: 10, font: { size: 11 } }
                    }
                },
                cutout: '62%',
                layout: { padding: 4 }
            }
        });
    }

    alternarEstadoVacioGrafico('chartHoras', 'empty-chart-horas', (dataHoras || []).length > 0);
    alternarEstadoVacioGrafico('chartEscuelas', 'empty-chart-escuelas', (dataOrigenes || []).length > 0);

    // GRÁFICO EVOLUCIÓN DIARIA (solo en rangos multi-día)
    const ctxDias = document.getElementById('chartDias');
    if (ctxDias && Array.isArray(dataDias) && dataDias.length > 0) {
        if (chartDiasInstance) chartDiasInstance.destroy();
        chartDiasInstance = new Chart(ctxDias, {
            type: 'bar',
            data: {
                labels: labelsDias || [],
                datasets: [{
                    label: 'Ingresos por día',
                    data: dataDias,
                    backgroundColor: 'rgba(37, 99, 235, 0.78)',
                    borderRadius: 6
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                layout: { padding: { top: 8, right: 8, bottom: 2, left: 2 } },
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true, grace: '10%', ticks: { precision: 0 } } }
            }
        });
    }
}

function alternarEstadoVacioGrafico(canvasId, emptyId, tieneDatos) {
    const canvas = document.getElementById(canvasId);
    const empty = document.getElementById(emptyId);
    if (!canvas || !empty) return;
    if (tieneDatos) {
        canvas.classList.remove('hidden');
        empty.classList.add('hidden');
    } else {
        canvas.classList.add('hidden');
        empty.classList.remove('hidden');
    }
}

function inicializarFormularioRangoFechas() {
    const formFechas = document.getElementById('form-fechas');
    if (formFechas) {
        formFechas.addEventListener('submit', function (e) {
            e.preventDefault();
            const ini = document.getElementById('fecha-inicio').value;
            const fin = document.getElementById('fecha-fin').value;
            if (ini && fin) {
                window.location.href = `/admin/reporte_rango?inicio=${ini}&fin=${fin}`;
                document.getElementById('modal-fechas').classList.add('hidden');
            } else {
                if (typeof showToast !== 'undefined') {
                    showToast("Selecciona ambas fechas.", "error");
                } else {
                    alert("Selecciona ambas fechas.");
                }
            }
        });
    }
}

function actualizarEstadoEnVivo(modo, conectado) {
    const textEl = document.getElementById('live-status-text');
    const dotEl = document.getElementById('live-status-dot');
    const badgeEl = document.getElementById('live-status-badge');
    const syncEl = document.getElementById('stat-last-sync');
    if (textEl) textEl.innerText = modo;
    if (dotEl) {
        dotEl.className = conectado
            ? 'w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse'
            : 'w-1.5 h-1.5 rounded-full bg-amber-500';
    }
    if (badgeEl) {
        badgeEl.className = conectado
            ? 'inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200'
            : 'inline-flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200';
    }
    if (syncEl && conectado) {
        const ahora = new Date();
        const hh = String(ahora.getHours()).padStart(2, '0');
        const mm = String(ahora.getMinutes()).padStart(2, '0');
        const ss = String(ahora.getSeconds()).padStart(2, '0');
        syncEl.innerText = `Última actualización: ${hh}:${mm}:${ss}`;
    }
}

function aplicarDatosDashboard(data) {
    // 1. Tarjeta principal y los 5 perfiles (incluyendo Docentes)
    const setText = (id, text) => {
        const el = document.getElementById(id);
        if (el) el.innerText = text;
    };
    setText('stat-total-hoy', data.total_hoy ?? 0);
    setText('stat-total-alumnos', `${data.total_alumnos ?? 0} Alumnos`);
    setText('stat-total-egresados', `${data.total_egresados ?? 0} Egresados`);
    setText('stat-total-visitantes', `${data.total_visitantes ?? 0} Externos`);
    setText('stat-total-personal', `${data.total_personal ?? 0} Trabajadores`);
    setText('stat-total-docentes', `${data.total_docentes ?? 0} Docentes`);

    // 2. Contadores por Piso y tarjetas dinámicas de Salas (Central)
    const pisos = data.pisos || {};
    const salas = data.salas || {};
    const salasIds = data.salas_ids || {};
    for (let i = 1; i <= 3; i++) {
        const cantPiso = pisos[String(i)] ?? pisos[i] ?? 0;
        setText(`piso-count-${i}`, cantPiso);

        const grid = document.getElementById(`salas-grid-${i}`);
        if (grid) {
            const salasPiso = salas[String(i)] || {};
            const entries = Object.entries(salasPiso);
            if (entries.length > 0) {
                grid.innerHTML = entries.map(([nombre, cant]) => {
                    const sid = salasIds[nombre] ?? '';
                    return `
                    <button type="button"
                        onclick="abrirDetalleDashboard({sede: 'Central', piso: '${i}', sala_id: '${escaparHTML(sid)}'})"
                        title="Ver detalle completo de ${escaparHTML(nombre)}"
                        class="group text-left bg-sky-50/40 hover:bg-sky-50 hover:border-sky-300 hover:shadow-sm p-3 rounded-lg border border-sky-100 flex flex-col justify-between transition-all cursor-pointer">
                        <div class="flex items-start justify-between gap-1 w-full mb-1">
                            <p class="text-[10px] font-bold text-sky-600 uppercase leading-tight">${escaparHTML(nombre)}</p>
                            <i class="ph ph-arrow-up-right text-xs text-sky-400 group-hover:text-sky-600 shrink-0"></i>
                        </div>
                        <h3 class="text-2xl font-black text-slate-700 group-hover:text-sky-800">${escaparHTML(cant)}</h3>
                    </button>
                `;
                }).join('');
            } else {
                grid.innerHTML = `
                    <div class="col-span-full py-4 text-center text-slate-400 flex flex-col items-center gap-1">
                        <i class="ph ph-door-open text-2xl text-slate-300"></i>
                        <p class="text-xs">No hay actividad registrada en Salas de este piso para el filtro actual.</p>
                    </div>
                `;
            }
        }
    }

    // 3. Tarjetas de Filiales
    const sedes = data.sedes || {};
    document.querySelectorAll('[data-filial-count]').forEach(el => {
        const nombreFilial = el.getAttribute('data-filial-count');
        el.innerText = sedes[nombreFilial] ?? 0;
    });

    // 3.5 Comparativo visual entre Sedes
    const compList = document.getElementById('comparativo-sedes-list');
    if (compList && Array.isArray(data.sedes_comparativo)) {
        if (data.sedes_comparativo.length > 0) {
            compList.innerHTML = data.sedes_comparativo.map(item => {
                const barColor = item.sede === 'Central' ? 'bg-blue-600' : 'bg-emerald-500';
                return `
                    <button type="button" onclick="abrirDetalleDashboard({sede: '${escaparHTML(item.sede)}'})"
                        class="w-full text-left group cursor-pointer focus:outline-none">
                        <div class="flex items-center justify-between text-xs mb-1">
                            <span class="font-bold text-slate-700 group-hover:text-blue-600 transition-colors">${escaparHTML(item.sede)}</span>
                            <span class="font-mono text-slate-600"><strong>${escaparHTML(item.cantidad)}</strong> <span class="text-slate-400">(${escaparHTML(item.pct)}%)</span></span>
                        </div>
                        <div class="w-full h-2.5 bg-slate-100 rounded-full overflow-hidden">
                            <div style="width: ${Number(item.pct) || 0}%" class="h-full rounded-full transition-all ${barColor}"></div>
                        </div>
                    </button>
                `;
            }).join('');
        } else {
            compList.innerHTML = '<p class="text-xs text-slate-400 text-center py-4">Sin actividad comparativa entre sedes para el filtro actual.</p>';
        }
    }

    // 3.6 Distribución por Turno en vivo
    if (data.turnos && data.turnos_pct) {
        const setW = (id, pct) => { const el = document.getElementById(id); if (el) el.style.width = `${Number(pct) || 0}%`; };
        setW('bar-turno-manana', data.turnos_pct['Mañana']);
        setW('bar-turno-tarde', data.turnos_pct['Tarde']);
        setW('bar-turno-otro', data.turnos_pct['Otro']);
        setText('stat-turno-manana', data.turnos['Mañana'] ?? 0);
        setText('stat-turno-manana-pct', `(${data.turnos_pct['Mañana'] ?? 0}%)`);
        setText('stat-turno-tarde', data.turnos['Tarde'] ?? 0);
        setText('stat-turno-tarde-pct', `(${data.turnos_pct['Tarde'] ?? 0}%)`);
        setText('stat-turno-otro', data.turnos['Otro'] ?? 0);
        setText('stat-turno-otro-pct', `(${data.turnos_pct['Otro'] ?? 0}%)`);
    }

    // 4. Gráficos Chart.js en vivo
    if (Array.isArray(data.chart_horas_labels) && Array.isArray(data.chart_horas_values)) {
        alternarEstadoVacioGrafico('chartHoras', 'empty-chart-horas', data.chart_horas_values.length > 0);
        if (chartHorasInstance) {
            chartHorasInstance.data.labels = data.chart_horas_labels;
            chartHorasInstance.data.datasets[0].data = data.chart_horas_values;
            chartHorasInstance.update('none');
        }
    }
    if (Array.isArray(data.chart_escuelas_labels) && Array.isArray(data.chart_escuelas_values)) {
        alternarEstadoVacioGrafico('chartEscuelas', 'empty-chart-escuelas', data.chart_escuelas_values.length > 0);
        if (chartEscuelasInstance) {
            chartEscuelasInstance.data.labels = data.chart_escuelas_labels;
            chartEscuelasInstance.data.datasets[0].data = data.chart_escuelas_values;
            chartEscuelasInstance.update('none');
        }
    }

    // 5. Tabla Últimos Accesos (con escape seguro + estado vacío)
    const tbody = document.getElementById('tbody-ultimos');
    if (tbody && Array.isArray(data.ultimos)) {
        if (data.ultimos.length === 0) {
            tbody.innerHTML = `
                <tr id="row-ultimos-vacio">
                    <td colspan="4" class="px-6 py-10 text-center text-slate-400">
                        <div class="flex flex-col items-center gap-1.5">
                            <i class="ph ph-users-three text-3xl text-slate-300"></i>
                            <p class="text-xs font-semibold text-slate-500">No hay accesos registrados para los filtros seleccionados.</p>
                            <p class="text-[11px] text-slate-400">Prueba con el atajo "7 días" o "Este mes" para revisar actividad reciente.</p>
                        </div>
                    </td>
                </tr>
            `;
        } else {
            const pills = {
                'Visitante': '<span class="text-[10px] bg-orange-100 text-orange-700 font-bold px-1 rounded ml-1">EXT</span>',
                'Administrativo': '<span class="text-[10px] bg-purple-100 text-purple-700 font-bold px-1 rounded ml-1">ADM</span>',
                'Docente': '<span class="text-[10px] bg-indigo-100 text-indigo-700 font-bold px-1 rounded ml-1">DOC</span>',
                'Alumno': '<span class="text-[10px] bg-sky-100 text-sky-700 font-bold px-1 rounded ml-1">ALU</span>',
                'Egresado': '<span class="text-[10px] bg-emerald-100 text-emerald-700 font-bold px-1 rounded ml-1">EGR</span>',
            };
            tbody.innerHTML = data.ultimos.map(reg => {
                const pillHTML = pills[reg.tipo] || '';
                const sedeStr = reg.sede || 'Central';
                let ubicacionHTML = '';
                if (sedeStr === 'Central') {
                    if (reg.nombre_sala) {
                        ubicacionHTML = `<div class="flex flex-col items-center gap-1"><span class="text-slate-400 font-medium text-xs">Piso ${escaparHTML(reg.piso)}</span><span class="text-[10px] bg-sky-100 text-sky-700 font-bold px-2 py-1.5 rounded-md shadow-sm border border-sky-200/50 uppercase">${escaparHTML(reg.nombre_sala)}</span></div>`;
                    } else {
                        ubicacionHTML = `<span class="text-slate-500 font-medium">Piso ${escaparHTML(reg.piso)}</span>`;
                    }
                } else {
                    ubicacionHTML = `<span class="text-[10px] bg-emerald-100 text-emerald-700 font-bold px-2 py-1 rounded truncate inline-block max-w-[100px] uppercase">${escaparHTML(sedeStr)}</span>`;
                }

                return `
                    <tr data-sede="${escaparHTML(sedeStr)}">
                        <td class="px-6 py-3 text-slate-500">
                            <span class="block text-xs font-bold text-slate-400 mb-0.5">${escaparHTML(reg.fecha)}</span>
                            <span class="font-mono text-[13px]">${escaparHTML(reg.hora)}</span>
                        </td>
                        <td class="px-6 py-3 font-medium">
                            ${escaparHTML(reg.nombre || 'Desconocido')} ${pillHTML}
                        </td>
                        <td class="px-6 py-3 text-slate-500">${escaparHTML(reg.origen || '')}</td>
                        <td class="px-6 py-3 text-center font-medium text-slate-600">${ubicacionHTML}</td>
                    </tr>
                `;
            }).join('');

            if (window.currentFiltroSede) {
                filtrarUltimos(window.currentFiltroSede, null, true);
            }
        }
    }
}

function inicializarAutoRefresh(isToday, liveQuery = '') {
    if (isToday !== 'true') return;

    cerrarStreamDashboard();
    const querySuffix = liveQuery || '';
    const evtSource = new EventSource('/admin/api/dashboard_stream' + querySuffix);
    dashboardEvtSource = evtSource;

    evtSource.onmessage = function (event) {
        try {
            const data = JSON.parse(event.data);
            aplicarDatosDashboard(data);
            actualizarEstadoEnVivo('En vivo', true);
        } catch (error) {
            console.log("Error procesando stream SSE:", error);
        }
    };

    evtSource.onerror = function () {
        if (dashboardEvtSource === evtSource) {
            dashboardEvtSource = null;
        }
        evtSource.close();
        actualizarEstadoEnVivo('Polling 5s', true);
        if (!window.pollingInterval) {
            cargarDatosDashboardPolling(querySuffix);
            window.pollingInterval = setInterval(() => cargarDatosDashboardPolling(querySuffix), 5000);
        }
    };
}

function cargarDatosDashboardPolling(querySuffix = '') {
    fetch('/admin/api/dashboard_data' + querySuffix)
        .then(res => res.json())
        .then(data => {
            if (data.status === 'success') {
                aplicarDatosDashboard(data);
                actualizarEstadoEnVivo('Polling 5s', true);
            } else {
                actualizarEstadoEnVivo('Reconectando…', false);
            }
        })
        .catch(() => {
            actualizarEstadoEnVivo('Sin conexión', false);
        });
}

function filtrarUltimos(categoria, btnElement = null, isAutoRefresh = false) {
    window.currentFiltroSede = categoria;

    if (!isAutoRefresh && btnElement) {
        document.querySelectorAll('.tab-btn').forEach(btn => {
            btn.classList.remove('bg-slate-800', 'text-white');
            btn.classList.add('text-slate-500', 'hover:bg-slate-100');
        });
        btnElement.classList.remove('text-slate-500', 'hover:bg-slate-100');
        btnElement.classList.add('bg-slate-800', 'text-white');
    }

    const filas = document.querySelectorAll('#tbody-ultimos tr[data-sede]');
    filas.forEach(fila => {
        const sedeFila = fila.getAttribute('data-sede');
        if (categoria === 'Todos') {
            fila.style.display = '';
        } else if (categoria === 'Central') {
            fila.style.display = sedeFila === 'Central' ? '' : 'none';
        } else if (categoria === 'Filiales') {
            fila.style.display = sedeFila !== 'Central' ? '' : 'none';
        }
    });
}
