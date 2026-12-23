/* Espacio D8 — Sentinel Omega. Estático: lee solo snapshots JSON
   (estado/snapshots/) + auditoria_delta.json. Sin código de base de
   datos. Reglas de presentación (SPEC §4, diseño §4.3): null → "sin
   lectura" en gris, nunca 0; muro en 4 desde total_walls; cada % con
   su n; cada vista muestra la edad de su snapshot + LIVE/STALE; sin
   snapshot → <SinDatos>. Delta nunca en rojo/ALERT (techo WATCH por
   diseño). Sin acciones: no reinicia, no reentrena, no despliega. */
"use strict";

var SNAP = "snapshots/";
var POLL_MS = 60000;
var STALE_MIN = 30;

var VISTAS = [
  ["principal", "Principal"],
  ["muro", "Muro"],
  ["precursores", "Precursores"],
  ["detecciones", "Detecciones"],
  ["ciclos", "Ciclos"],
  ["aciertos", "Aciertos"],
  ["cimatica", "Cimática"],
  ["clima", "Clima espacial"],
  ["nodos", "Nodos y sismos"],
  ["delta", "Delta"]
];

var cache = {}; /* nombre -> envoltorio de snapshot o null */
var estatico = null; /* auditoria_delta.json */

/* ------------------------------------------------------------------ */
/* Utilidades                                                          */
/* ------------------------------------------------------------------ */

function esc(v) {
  return String(v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function sinLectura() {
  return '<span class="dato-ausente">sin lectura</span>';
}

function val(v, dec) {
  if (v === null || v === undefined || v === "") return sinLectura();
  if (typeof v === "number") {
    var n = (dec === undefined) ? v : v.toFixed(dec);
    return '<span class="tnum">' + esc(n) + '</span>';
  }
  return esc(v);
}

function num(v, dec) {
  if (v === null || v === undefined) return null;
  if (typeof v === "number") return dec === undefined ? String(v) : v.toFixed(dec);
  return String(v);
}

function edad(ts) {
  if (ts === null || ts === undefined) return "edad desconocida";
  var s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return "hace " + s + " s";
  if (s < 3600) return "hace " + Math.floor(s / 60) + " min";
  if (s < 86400) return "hace " + Math.floor(s / 3600) + " h";
  return "hace " + Math.floor(s / 86400) + " d";
}

function esStale(ts) {
  if (ts === null || ts === undefined) return true;
  return (Date.now() / 1000 - ts) > STALE_MIN * 60;
}

function pastillaFrescura(ts) {
  if (ts === null || ts === undefined)
    return '<span class="pastilla pastilla-gris">SIN DATOS</span>';
  return esStale(ts)
    ? '<span class="pastilla pastilla-roja">STALE</span>'
    : '<span class="pastilla pastilla-verde">LIVE</span>';
}

function cabeceraVista(titulo, snapNombres) {
  var partes = [];
  var tsMin = null;
  snapNombres.forEach(function (n) {
    var s = cache[n];
    if (s && s.snapshot_ts !== undefined && s.snapshot_ts !== null) {
      if (tsMin === null || s.snapshot_ts < tsMin) tsMin = s.snapshot_ts;
    }
  });
  partes.push("<h1>" + esc(titulo) + "</h1>");
  if (tsMin === null) {
    partes.push('<p class="frescura"><span class="pastilla pastilla-gris">SIN DATOS</span> sin snapshot</p>');
  } else {
    partes.push('<p class="frescura">' + pastillaFrescura(tsMin) +
      ' actualizado ' + esc(edad(tsMin)) +
      ' <span class="muted">(' + esc(snapNombres.join(", ")) + ')</span></p>');
  }
  return partes.join("\n");
}

function sinDatos(nombre) {
  return '<div class="sindatos">&lt;SinDatos&gt; — el snapshot <code>' +
    esc(nombre) + '</code> no existe o no se pudo leer. ' +
    'El publicador lo escribe cada 15 min; si la edad crece, el snapshot viejo queda, nunca un JSON vacío.</div>';
}

function parseStrJSON(v) {
  /* precursor_types y fetch_flags son strings JSON, no listas (C-B17). */
  if (v === null || v === undefined) return null;
  if (Array.isArray(v)) return v;
  if (typeof v === "string") {
    try { return JSON.parse(v); } catch (e) { return [v]; }
  }
  return [v];
}

function fetchJSON(url) {
  return fetch(url, { cache: "no-store" })
    .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
    .catch(function () { return null; });
}

function tabla(cabeceras, filas) {
  var h = "<table><thead><tr>" +
    cabeceras.map(function (c) { return "<th>" + esc(c) + "</th>"; }).join("") +
    "</tr></thead><tbody>";
  filas.forEach(function (f) {
    h += "<tr>" + f.map(function (c) { return "<td>" + c + "</td>"; }).join("") + "</tr>";
  });
  return h + "</tbody></table>";
}

function kv(pares) {
  var h = '<table class="kv"><tbody>';
  pares.forEach(function (p) {
    h += "<tr><th>" + esc(p[0]) + "</th><td>" + p[1] + "</td></tr>";
  });
  return h + "</tbody></table>";
}

/* ------------------------------------------------------------------ */
/* Tira Delta (diseño §2.1, corrección C-M23: voto vivo 1.0172 desde  */
/* el reinicio 00:55, no el texto pre-reinicio). Nunca un solo número */
/* de mérito sin el otro: el par computado/votando es el dato.        */
/* ------------------------------------------------------------------ */

function meritoDelta() {
  /* Devuelve {computado, votando, fuente} o null. */
  var b = cache["bots"];
  if (b && b.payload && Array.isArray(b.payload.items)) {
    var it = null;
    b.payload.items.forEach(function (x) { if (x.bot_name === "delta") it = x; });
    if (it && it.merito !== undefined && it.merito !== null) {
      return {
        computado: it.merito,
        votando: (it.peso_voto !== undefined && it.peso_voto !== null) ? it.peso_voto : it.merito,
        fuente: "bots.json",
        fresca: !esStale(b.snapshot_ts)
      };
    }
  }
  if (estatico && estatico.b3_bots) {
    var d = null;
    estatico.b3_bots.bots.forEach(function (x) { if (x.bot === "delta") d = x; });
    if (d) return { computado: d.peso_episodio, votando: d.peso_episodio,
      fuente: "auditoria_delta.json (estático, " + estatico.actualizado + ")",
      fresca: false };
  }
  return null;
}

function tiraDelta() {
  var m = meritoDelta();
  var d = cache["delta"];
  var c = cache["consenso"];
  var comb = null, combOrigen = null;
  if (d && d.combined_recomputado && d.combined_recomputado.valor !== undefined) {
    comb = d.combined_recomputado.valor;
    combOrigen = "recomputado";
  }
  var cons = null;
  if (c && c.payload && c.payload.latest) cons = c.payload.latest.geo_signal;
  var h = '<section class="tira" id="tira-delta"><h2>Delta</h2><p>';
  h += '<span class="pastilla pastilla-ambar">WATCH moderado</span> ';
  h += '· combined ' + (comb !== null
    ? '<span class="tnum">' + esc(num(comb, 3)) + '</span> <span class="muted">(' + esc(combOrigen) + ')</span>'
    : sinLectura());
  h += ' · mérito por episodio ' + (m
    ? '<span class="tnum">' + esc(num(m.computado, 4)) + '</span> (voto vivo: <span class="tnum">' +
      esc(num(m.votando, 4)) + '</span>, desde el reinicio 00:55)'
    : sinLectura());
  h += ' · consenso ' + (cons ? '<strong>' + esc(String(cons).toUpperCase()) + '</strong>' : sinLectura());
  h += ' · <a href="?vista=delta">ver Delta →</a></p>';
  if (!m || !m.fresca) {
    h += '<p class="muted">Mérito desde ' + esc(m ? m.fuente : "sin fuente") + '.</p>';
  }
  h += '</section>';
  return h;
}

/* ------------------------------------------------------------------ */
/* Vistas 1–9                                                          */
/* ------------------------------------------------------------------ */

function renderPrincipal() {
  var o = cache["overview"];
  var h = cabeceraVista("Principal", ["overview"]);
  if (!o || !o.payload) return h + sinDatos("overview.json");
  var p = o.payload;
  var f = p.fantasma || {};
  var mu = p.muro || {};
  var ci = p.ciclo || {};
  var co = p.counts || {};
  var rd = p.risk_distribution || {};
  var ar = p.cycle_alert_rate || {};
  var he = p.health || {};
  h += "<section><h2>Fantasma</h2>" + kv([
    ["Valor", val(f.value, 3)],
    ["Nivel de riesgo", val(f.nivel_riesgo)],
    ["Schumann", (f.schumann_hz === null || f.schumann_hz === undefined) ? sinLectura() : val(f.schumann_hz, 2) + " Hz"],
    ["Actividad Schumann", val(f.schumann_activity, 2)],
    ["Kp", val(f.kp, 2)],
    ["Bz", val(f.bz_nT, 2) + " nT"],
    ["Viento solar", val(f.viento_km_s, 1) + " km/s"]
  ]) + "</section>";
  h += "<section><h2>Muro</h2>" + kv([
    ["Paredes activas", val(mu.walls_active) + " / " + val(mu.total_walls) + " (desde total_walls, nunca 5)"],
    ["Breach", val(mu.muro_breach)],
    ["Correlation score", val(mu.correlation_score, 3)],
    ["Risk label", val(mu.risk_label)]
  ]) + "</section>";
  h += tiraDelta();
  h += "<section><h2>Último ciclo</h2>" + kv([
    ["Ciclo", val(ci.id)],
    ["Señal", val(ci.geo_signal)],
    ["Confianza", val(ci.geo_confidence, 2)],
    ["Consenso", val(ci.geo_consensus)],
    ["Fantasma", val(ci.fantasma, 3)],
    ["Precursores", val(ci.precursors_count) + " — " + (function () {
      var t = parseStrJSON(ci.precursor_types);
      return t ? esc(t.join(", ")) : sinLectura();
    })()],
    ["Muro", val(ci.muro_walls_active) + " / " + val(mu.total_walls)],
    ["Alertas despachadas", val(ci.alerts_dispatched)]
  ]) + "</section>";
  h += "<section><h2>Conteos</h2>" + kv([
    ["Nodos", val(co.nodos)],
    ["Sismos M≥4.5", val(co.sismos_m45)],
    ["Detecciones (últimas)", val(co.detecciones_latest)]
  ]) + "</section>";
  h += "<section><h2>Distribución de riesgo</h2>" + kv([
    ["CRITICAL", val(rd.CRITICAL)], ["HIGH", val(rd.HIGH)],
    ["MODERATE", val(rd.MODERATE)], ["LOW", val(rd.LOW)]
  ]) + "</section>";
  h += "<section><h2>Tasa de alerta por ciclo</h2>" + kv([
    ["Ciclos totales", val(ar.total_cycles)],
    ["Ciclos con alerta", val(ar.alert_cycles)],
    ["Ciclos con breach", val(ar.breach_cycles)],
    ["Tasa de alerta", val(ar.alert_rate, 4)],
    ["Tasa de breach", val(ar.breach_rate, 4)],
    ["Fantasma medio", val(ar.avg_fantasma, 3)]
  ]) + "</section>";
  h += "<section><h2>Salud</h2>" + kv([
    ["Último ciclo", he.last_cycle_ts ? esc(edad(he.last_cycle_ts)) : sinLectura()],
    ["Stale", he.stale ? "sí" : "no"],
    ["Segundos stale", val(he.stale_seconds, 0)]
  ]) + "</section>";
  return h;
}

function renderMuro() {
  var m = cache["muro"];
  var h = cabeceraVista("Muro", ["muro"]);
  if (!m || !Array.isArray(m.payload)) return h + sinDatos("muro.json");
  var rows = m.payload;
  var u = rows[0] || {};
  h += "<section><h2>Último registro</h2>" + kv([
    ["Paredes activas", val(u.walls_active) + " / " + val(u.total_walls) + " (desde total_walls)"],
    ["Breach", val(u.muro_breach)],
    ["Correlation score", val(u.correlation_score, 3)],
    ["Risk label", val(u.risk_label)],
    ["Geofísico", val(u.wall_geofisico)], ["Atmosférico", val(u.wall_atmosferico)],
    ["Oceánico", val(u.wall_oceanico)], ["Solar", val(u.wall_solar)],
    ["Financiero", val(u.wall_financiero) + " — retirado (D11), registra, no cuenta"],
    ["Tipos activos", (u.active_types || []).map(esc).join(", ") || sinLectura()],
    ["Ciclo", val(u.cycle_id)], ["Creado", val(u.created_at)]
  ]) + "</section>";
  h += "<section><h2>Historial (" + rows.length + " filas)</h2>" + tabla(
    ["id", "creado", "ciclo", "activas", "total", "breach", "risk", "tipos"],
    rows.map(function (r) { return [
      val(r.id), val(r.created_at), val(r.cycle_id),
      val(r.walls_active), val(r.total_walls), val(r.muro_breach),
      val(r.risk_label), esc((r.active_types || []).join(", "))
    ]; })
  ) + "</section>";
  return h;
}

function renderPrecursores() {
  var p = cache["precursores"];
  var h = cabeceraVista("Precursores", ["precursores"]);
  if (!p || !Array.isArray(p.payload)) return h + sinDatos("precursores.json");
  var rows = p.payload;
  h += '<p class="muted">Precursores geofísicos (' + rows.length + ' filas). No son los de Delta: CORRELACION_FINANCIERA vive en Detecciones.</p>';
  h += tabla(
    ["id", "creado", "Bz nT", "viento km/s", "protones", "Kp", "LoD ms", "Schumann Hz", "act. Schumann", "fase lunar", "presión hPa", "fantasma", "riesgo"],
    rows.map(function (r) { return [
      val(r.id), val(r.created_at), val(r.bz_nT, 2), val(r.viento_km_s, 1),
      val(r.protones, 3), val(r.kp, 1), val(r.lod_ms, 3),
      val(r.schumann_hz, 2), val(r.schumann_activity, 2),
      val(r.fase_lunar, 3), val(r.presion_hpa, 1),
      val(r.fantasma, 3), val(r.nivel_riesgo)
    ]; })
  );
  return h;
}

function renderDetecciones() {
  var d = cache["detecciones"];
  var h = cabeceraVista("Detecciones", ["detecciones"]);
  if (!d || !Array.isArray(d.payload)) return h + sinDatos("detecciones.json");
  var rows = d.payload;
  h += tabla(
    ["id", "creado", "ciclo", "tipo", "nombre", "estación", "confianza", "muro", "valores"],
    rows.map(function (r) {
      var v = r.values || {};
      var vs = Object.keys(v).map(function (k) {
        return esc(k) + "=" + (v[k] === null ? "sin lectura" : esc(String(v[k])));
      }).join(", ");
      return [val(r.id), val(r.created_at), val(r.cycle_id), val(r.tipo),
        val(r.display_name), val(r.station), val(r.confidence, 2),
        val(r.wall_name) || "—", vs];
    })
  );
  return h;
}

function renderCiclos() {
  var c = cache["ciclos"];
  var h = cabeceraVista("Ciclos", ["ciclos"]);
  if (!c || !Array.isArray(c.payload)) return h + sinDatos("ciclos.json");
  var rows = c.payload;
  h += tabla(
    ["id", "creado", "señal", "conf.", "consenso", "fantasma", "riesgo", "prec.", "tipos", "muro", "breach", "alertas"],
    rows.map(function (r) {
      var t = parseStrJSON(r.precursor_types);
      return [val(r.id), val(r.created_at), val(r.geo_signal),
        val(r.geo_confidence, 2), val(r.geo_consensus), val(r.fantasma, 3),
        val(r.nivel_riesgo), val(r.precursors_count),
        t ? esc(t.join(", ")) : sinLectura(),
        val(r.muro_walls_active), val(r.muro_breach), val(r.alerts_dispatched)];
    })
  );
  return h;
}

function renderAciertos() {
  var a = cache["aciertos"];
  var h = cabeceraVista("Aciertos", ["aciertos"]);
  if (!a || !a.payload) return h + sinDatos("aciertos.json");
  var p = a.payload;
  var s = p.summary || {};
  h += "<section><h2>Resumen (con su n)</h2>" + kv([
    ["Aciertos", val(s.aciertos)],
    ["Fallos", val(s.fallos)],
    ["Falsos positivos", val(s.falsos_positivos)],
    ["Asertividad", s.asertividad !== null && s.asertividad !== undefined
      ? val(s.asertividad, 4) + " (n = " + val(s.total_resueltos) + " veredictos resueltos)" : sinLectura()],
    ["Nota asertividad", val(s.asertividad_nota)],
    ["Ganancia real", val(s.ganancia_real, 3)],
    ["Precisión de alarma", val(s.precision_alarma, 4)],
    ["Tasa base", val(s.tasa_base, 4)],
    ["Asertividad bot mudo", val(s.asertividad_bot_mudo, 4)],
    ["Veredicto ganancia", val(s.veredicto_ganancia)],
    ["Eventos detectados", val(s.eventos_detectados)]
  ]) + "</section>";
  var pesos = p.pesos || [];
  h += "<section><h2>Pesos por bot (paseo almacenado)</h2>" + tabla(
    ["bot", "peso", "aciertos", "fallos", "actualizado"],
    pesos.map(function (b) { return [val(b.bot_name), val(b.peso, 4), val(b.aciertos), val(b.fallos), val(b.updated_at)]; })
  ) + '<p class="muted">El peso aquí es el paseo almacenado, NO el mérito por episodio (ese vive en la Vista Delta, Bloque B).</p></section>';
  var rec = p.recent || [];
  h += "<section><h2>Veredictos recientes (" + rec.length + ")</h2>" + tabla(
    ["id", "fecha", "bot", "predicción", "confianza", "verdad", "resultado", "fase", "severidad"],
    rec.map(function (r) { return [val(r.id), val(r.timestamp), val(r.bot_name),
      val(r.prediccion), val(r.confianza, 2), val(r.verdad), val(r.resultado),
      val(r.fase), val(r.severidad)]; })
  ) + "</section>";
  return h;
}

function renderCimatica() {
  var c = cache["cimatica_ahora"];
  var h = cabeceraVista("Cimática", ["cimatica_ahora"]);
  if (!c || !c.payload) return h + sinDatos("cimatica_ahora.json");
  var p = c.payload;
  var fig = p.current_figura || {};
  var pat = p.latest_pattern || {};
  var lib = p.library || {};
  h += "<section><h2>Ahora</h2>" + kv([
    ["Presente", p.present ? "sí" : "no"],
    ["Entrenamiento en vivo", p.live_train ? "sí" : "no — solo lectura"],
    ["Biblioteca (n)", val(p.biblioteca_n)],
    ["Biblioteca presente", p.biblioteca_presente ? "sí" : "no"],
    ["Patrones (n)", val(p.patrones_n)],
    ["Clave actual", val(p.current_clave)]
  ]) + "</section>";
  h += "<section><h2>Figura actual</h2>" + kv(Object.keys(fig).map(function (k) {
    return [k, val(fig[k], 3)];
  })) + "</section>";
  h += "<section><h2>Último patrón</h2>" + kv([
    ["Patrón", val(pat.patron_id)], ["Clave", val(pat.clave)],
    ["Ámbito", val(pat.ambito)], ["Nodo", val(pat.id_nodo)],
    ["Clase de evento", val(pat.event_class)], ["Frecuencia", val(pat.frecuencia)],
    ["Primera vez", val(pat.primera_vez)], ["Última vez", val(pat.ultima_vez)]
  ]) + "</section>";
  h += "<section><h2>Biblioteca</h2>" + kv([
    ["Similares", val(lib.similares)], ["Hits", val(lib.n_hits)],
    ["Mejor similitud", val(lib.best_similarity, 4)],
    ["Entrenamiento en vivo", lib.live_train ? "sí" : "no"],
    ["Búsqueda disponible", lib.lookup_available ? "sí" : "no"]
  ]) + "</section>";
  var bec = p.by_event_class || [];
  h += "<section><h2>Por clase de evento (" + bec.length + ")</h2>" + tabla(
    ["clase", "n", "eventos"],
    bec.map(function (r) { return [val(r.event_class), val(r.n), val(r.eventos)]; })
  ) + "</section>";
  if (p.caption) h += '<p class="muted">' + esc(p.caption) + '</p>';
  return h;
}

function renderClima() {
  var ce = cache["clima_espacial"];
  var sv = cache["schumann_vivo"];
  var h = cabeceraVista("Clima espacial + Schumann vivo", ["clima_espacial", "schumann_vivo"]);
  if (!ce || !ce.payload) h += sinDatos("clima_espacial.json");
  else {
    var p = ce.payload;
    var l = p.latest || {};
    h += "<section><h2>Clima espacial — último</h2>" + kv([
      ["Fecha", val(l.timestamp_blk)],
      ["Bz promedio", val(l.bz_promedio, 2)], ["Bz derivada", val(l.bz_derivada, 3)],
      ["Bz mín", val(l.bz_min, 2)], ["Bz máx", val(l.bz_max, 2)],
      ["Viento solar prom.", val(l.viento_solar_avg, 1)], ["Viento solar máx", val(l.viento_solar_max, 1)],
      ["Kp máx", val(l.kp_max, 2)], ["Kp promedio", val(l.kp_promedio, 2)],
      ["Flujo protones 10 MeV", val(l.proton_flux_10mev, 3)],
      ["n", val(p.n)], ["Fuente", val(p.source)]
    ]) + "</section>";
  }
  if (!sv || !sv.payload) h += sinDatos("schumann_vivo.json");
  else {
    var q = sv.payload;
    var m = q.latest || {};
    h += "<section><h2>Schumann vivo — último</h2>" + kv([
      ["Fecha", val(m.timestamp_blk)],
      ["Schumann", val(m.schumann_hz, 2) + " Hz"],
      ["Actividad", val(m.schumann_activity, 2)],
      ["n", val(q.n)], ["Fuente", val(q.source)]
    ]) + "</section>";
    if (q.caption) h += '<p class="muted">' + esc(q.caption) + '</p>';
  }
  return h;
}

function renderNodos() {
  var n = cache["nodos"];
  var s = cache["sismos"];
  var h = cabeceraVista("Nodos y sismos", ["nodos", "sismos"]);
  var params = new URLSearchParams(location.search);
  var nodoQ = params.get("nodo");
  if (!n || !Array.isArray(n.payload)) h += sinDatos("nodos.json");
  else {
    var rows = n.payload;
    if (nodoQ) {
      var uno = null;
      rows.forEach(function (r) { if (String(r.node_id) === nodoQ) uno = r; });
      if (uno) {
        h += "<section><h2>Nodo " + esc(uno.node_id) + " — " + esc(uno.nombre || "") + "</h2>" + kv([
          ["Nombre", val(uno.nombre)], ["Lat", val(uno.lat, 2)], ["Lon", val(uno.lon, 2)],
          ["Tipo", val(uno.tipo)], ["Conductividad telúrica", val(uno.conductividad_telurica, 2)],
          ["Energía acumulada", val(uno.energia_acumulada, 2)], ["Saturación", val(uno.saturacion, 2)],
          ["Región", val(uno.region)], ["Activo", uno.activo ? "sí" : "no"],
          ["Actualizado", val(uno.updated_at)], ["Fuente coords", val(uno.coord_source)]
        ]) + '<p><a href="?vista=nodos">← todos los nodos</a></p></section>';
      } else {
        h += '<p class="muted">Nodo ' + esc(nodoQ) + ' sin lectura en el snapshot.</p>';
      }
    }
    h += "<section><h2>Nodos (" + rows.length + ")</h2>" + tabla(
      ["id", "nombre", "lat", "lon", "tipo", "cond. telúrica", "energía", "saturación", "región", "activo"],
      rows.map(function (r) { return [
        '<a href="?vista=nodos&nodo=' + esc(r.node_id) + '">' + val(r.node_id) + "</a>",
        val(r.nombre), val(r.lat, 2), val(r.lon, 2), val(r.tipo),
        val(r.conductividad_telurica, 2), val(r.energia_acumulada, 2),
        val(r.saturacion, 2), val(r.region), r.activo ? "sí" : "no"
      ]; })
    ) + "</section>";
  }
  if (!s || !s.payload) h += sinDatos("sismos.json");
  else {
    var sp = s.payload;
    var items = sp.items || [];
    h += "<section><h2>Sismos M≥" + esc(num(sp.min_magnitude, 1)) + " (" + esc(String(sp.count)) +
      " de " + esc(String(sp.total_matching)) + ")</h2>" + tabla(
      ["id", "fecha", "lat", "lon", "prof. km", "magnitud", "tipo", "región", "fuente"],
      items.map(function (r) { return [val(r.event_id), val(r.timestamp),
        val(r.lat, 2), val(r.lon, 2), val(r.depth_km, 1),
        val(r.magnitude, 1), val(r.mag_type), val(r.region), val(r.source)]; })
    ) + "</section>";
  }
  return h;
}

/* ------------------------------------------------------------------ */
/* Vista 10 — Delta                                                    */
/* ------------------------------------------------------------------ */

function bloqueA() {
  var d = cache["delta"];
  var det = cache["detecciones"];
  var mu = cache["muro"];
  var h = '<section id="bloque-a"><h2>Bloque A — Estado ahora</h2>';
  if (!d || !d.payload) { h += sinDatos("delta.json") + "</section>"; return h; }
  var p = d.payload;
  var ps = p.latest_psique || {};
  var dl = p.latest_delta || {};
  var comb = d.combined_recomputado || null;
  h += kv([
    ["Nivel", '<span class="pastilla pastilla-ambar">WATCH moderado</span> — nunca ALERT por diseño (SIN_ALERTA)'],
    ["Combined", comb && comb.valor !== undefined
      ? '<span class="tnum grande">' + esc(num(comb.valor, 3)) + '</span> <span class="muted">(recomputado)</span>'
      : sinLectura()]
  ]);
  if (comb && comb.componentes) {
    var cp = comb.componentes;
    var barras = [
      ["FGI < 20", cp.fgi_menor_20], ["FGI > 80", cp.fgi_mayor_80],
      ["VIX", cp.vix], ["Spread", cp.spread]
    ];
    h += '<div class="barras">';
    barras.forEach(function (b) {
      var pct = Math.round((b[1] || 0) / 0.4 * 100);
      h += '<div class="barra"><span class="barra-etiqueta">' + esc(b[0]) +
        ' <span class="tnum">' + esc(num(b[1], 1)) + '</span></span>' +
        '<span class="barra-fondo"><span class="barra-lleno" style="width:' + pct + '%"></span></span></div>';
    });
    h += "</div>";
    h += '<p class="muted">Fórmula: ' + esc(comb.formula || "") +
      '. Procedencia: ' + esc(comb.procedencia || "") +
      '. Test fijado: ' + esc(comb.test_fijado || "") + '.</p>';
  }
  h += kv([
    ["Umbrales", "WATCH moderado &gt; 0.35 · WATCH fuerte ≥ 0.6 (no alcanzado)"],
    ["Régimen", val(dl.regime_label)],
    ["Completitud", val(dl.data_completeness, 2)],
    ["Composite score", val(dl.composite_score, 4)],
    ["Confianza (enriquecido)", val(dl.confidence, 4)],
    ["Cross-coupling", val(dl.cross_coupling)],
    ["Acopl. geomagnético", val(dl.geomagnetic_coupling, 4)],
    ["Acopl. Schumann", val(dl.schumann_coupling)],
    ["Acopl. sentimiento", val(dl.sentiment_coupling, 2)],
    ["Kp máx 3d", val(dl.geo_kp_max_3d, 3)],
    ["Tormenta geo activa", dl.geo_storm_active === null || dl.geo_storm_active === undefined ? sinLectura() : (dl.geo_storm_active ? "sí" : "no")],
    ["Desviación Schumann geo", val(dl.geo_schumann_deviation)]
  ]);
  var ff = parseStrJSON(ps.fetch_flags);
  h += "<h3>Señales en vivo</h3>" + kv([
    ["FGI", val(ps.fear_greed, 1)],
    ["VIX", val(ps.vix, 2)],
    ["BTC", val(ps.btc_precio_usd, 2) + " USD"],
    ["Volatilidad 24 h", val(ps.volatilidad_24h, 3)],
    ["Dominancia BTC", val(ps.btc_dominance, 3)],
    ["Spread", val(ps.yield_spread, 3)],
    ["BTC −14 días", (function () {
      if (det && Array.isArray(det.payload)) {
        var last = null;
        det.payload.forEach(function (r) { if (r.tipo === "CORRELACION_FINANCIERA") last = r; });
        if (last && last.values && last.values.btc_change_pct !== undefined && last.values.btc_change_pct !== null)
          return '<span class="tnum">' + esc(num(last.values.btc_change_pct, 2)) + " %</span> en ventana de 14 días";
      }
      return sinLectura();
    })()],
    ["Fetch flags", ff ? esc(JSON.stringify(ff)) : sinLectura()],
    ["Psique (fecha)", val(ps.timestamp_blk)]
  ]);
  /* Precursor */
  var prec = null;
  if (det && Array.isArray(det.payload)) {
    det.payload.forEach(function (r) { if (r.tipo === "CORRELACION_FINANCIERA") prec = r; });
  }
  var cont = estatico ? estatico.conteos : null;
  h += "<h3>Precursor</h3>";
  if (prec) {
    h += kv([
      ["Tipo", "<strong>CORRELACION_FINANCIERA</strong>"],
      ["Señales", "2 de 3 (FGI + BTC; VIX no)"],
      ["Confianza", val(prec.confidence, 1)],
      ["Ciclos disparando", cont ? esc(String(cont.ciclos_precursor.valor)) + " sin interrupción desde 2026-11-14 00:06:49 UTC" : sinLectura()],
      ["Última detección", "id " + val(prec.id) + ", ciclo " + val(prec.cycle_id) + ", " + val(prec.created_at)],
      ["Vivas", cont ? esc(String(cont.detecciones_vivas.valor)) + " a las " + esc(cont.detecciones_vivas.fecha) +
        " (" + esc(cont.detecciones_vivas.anterior) + ")" : sinLectura()],
      ["Señales activas", prec.values && prec.values.active_financial_signals !== undefined ? val(prec.values.active_financial_signals) : sinLectura()],
      ["market_signal", prec.values ? val(prec.values.market_signal) : sinLectura()]
    ]);
  } else {
    h += "<p>" + sinLectura() + " — sin CORRELACION_FINANCIERA en detecciones.json.</p>";
  }
  /* Muro */
  var muroTxt = null;
  if (mu && Array.isArray(mu.payload) && mu.payload.length) {
    var u = mu.payload[0];
    muroTxt = val(u.walls_active) + " / " + val(u.total_walls) + " — retirado (D11). Registra, no cuenta.";
  }
  h += "<h3>Muro financiero</h3><p>" + (muroTxt || sinLectura()) +
    ' <span class="muted">El precursor se registra, el Muro no lo suma; recalibración pausada hasta ~14 dic (F-DELTA-2).</span></p>';
  h += '<p class="muted">Este bloque dice qué está pasando, no si Delta está bien o mal. Eso lo responde el Mérito (Bloque B).</p>';
  h += "</section>";
  return h;
}

function bloqueB() {
  var h = '<section id="bloque-b"><h2>Bloque B — Mérito</h2>';
  if (!estatico) { h += sinDatos("auditoria_delta.json") + "</section>"; return h; }
  var pd = estatico.p_dep || {};
  var b2 = estatico.b2_ventana_vs_episodio || {};
  var b3 = estatico.b3_bots || {};
  /* B.1 banner retirado (registro histórico) */
  h += "<h3>B.1 — Banner de despliegue</h3>";
  h += '<div class="banner-retirado"><p><s>Código desplegado computa Delta 1.0172 · voto vivo usa 0.5324 · la API sirve el mérito viejo (voto disponible=false).</s></p>';
  h += "<p><strong>Banner RETIRADO 2026-11-26 00:55.</strong> " + esc(pd.detalle || "") + "</p>";
  h += "<p>" + esc(pd.banner || "") + "</p>";
  h += "<p class=\"muted\">" + esc(pd.asimetria_nota || "") + "</p></div>";
  /* B.2 */
  var m = meritoDelta();
  h += "<h3>B.2 — Comparación ventana vs episodio (solo Delta, dos columnas)</h3>";
  var filas = (b2.filas || []).map(function (f) {
    var ep = f.episodio;
    if (f.concepto === "Peso Delta" && m) ep = '<span class="tnum">' + esc(num(m.computado, 4)) + '</span>' +
      (m.fresca ? "" : ' <span class="muted">(estático ' + esc(estatico.actualizado) + ')</span>');
    return [esc(f.concepto), esc(f.ventana), ep];
  });
  h += tabla(["", "Por ventana (viejo)", "Por episodio (nuevo, desplegado)"], filas);
  var cf = b2.confianza_ponderada || {};
  h += "<p>Confianza ponderada: hoy <span class=\"tnum\">" + esc(cf.ventana || "sin lectura") +
    "</span> → por episodio <span class=\"tnum\">" + esc(cf.episodio || "sin lectura") +
    "</span> <span class=\"muted\">(fórmula: " + esc(cf.formula || "combined × mérito") + ").</span></p>";
  h += "<p><strong>" + esc(b2.frase || "") + "</strong> " + esc(b2.frase_detalle || "") + "</p>";
  h += "<p>" + esc(b2.consenso_frase || "") + "</p>";
  h += "<p class=\"muted\">" + esc(b2.nota || "") + "</p>";
  h += '<p class="muted">Fuente: ' + esc(b2.fuente || "") + '</p>';
  /* B.3 merge */
  h += "<h3>B.3 — Tabla de los 8 bots por episodio</h3>";
  var botsSnap = null;
  var botsFresco = false;
  if (cache["bots"] && cache["bots"].payload && Array.isArray(cache["bots"].payload.items)) {
    botsSnap = {};
    cache["bots"].payload.items.forEach(function (x) { botsSnap[x.bot_name] = x; });
    botsFresco = !esStale(cache["bots"].snapshot_ts);
  }
  var filas3 = (b3.bots || []).map(function (b) {
    var peso = '<span class="tnum">' + esc(num(b.peso_episodio, 4)) + '</span>';
    var origen = "";
    if (botsSnap && botsSnap[b.bot] && botsSnap[b.bot].merito !== undefined && botsSnap[b.bot].merito !== null) {
      peso = '<span class="tnum">' + esc(num(botsSnap[b.bot].merito, 4)) + '</span>';
      origen = botsFresco ? "" : ' <span class="muted">(bots.json STALE)</span>';
    } else {
      origen = ' <span class="muted">(estático ' + esc(estatico.actualizado) + ')</span>';
    }
    var nombre = b.bot === "delta" ? "<strong>delta</strong>" : esc(b.bot);
    return [nombre, peso + origen, val(b.coste), val(b.mudo), val(b.episodios), val(b.posicion) + "º"];
  });
  h += tabla(["Bot", "Peso episodio", "Coste", "Mudo", "Episodios", "Posición"], filas3);
  h += "<p>" + esc(b3.pie || "") + "</p>";
  h += '<p class="muted">' + esc(b3.nota || "") + '</p>';
  h += '<p class="muted">Fuente: ' + esc(b3.fuente || "") + ' Fecha de verificación: ' + esc(b3.fecha_verificacion || "") + '.</p>';
  /* B.4 */
  var c = cache["consenso"];
  h += "<h3>B.4 — Consenso (una línea)</h3>";
  if (c && c.payload && c.payload.latest) {
    var l = c.payload.latest;
    h += "<p>Último ciclo " + val(l.id) + ": <strong>" + esc(String(l.geo_signal || "").toUpperCase()) +
      " / " + esc(num(l.geo_confidence, 1)) + " / " + esc(num(l.geo_consensus, 0)) +
      "</strong> — solo Delta activo (1 familia, 1 WATCH). Su WATCH es invisible en el consenso por diseño (regla cross-family), no por exclusión.</p>";
  } else {
    h += sinDatos("consenso.json");
  }
  h += "</section>";
  return h;
}

function bloqueC() {
  var h = '<section id="bloque-c"><h2>Bloque C — Auditoría</h2>';
  if (!estatico) { h += sinDatos("auditoria_delta.json") + "</section>"; return h; }
  var f = estatico.fuentes || {};
  h += "<p>La auditoría es un documento con estado, no un número vivo. Frescura: fecha del archivo de auditoría, no del snapshot.</p>";
  h += "<h3>C.1 — Línea de tiempo</h3>";
  h += tabla(["Paso", "Fecha", "Autor", "Estado", "Fuente"],
    (estatico.linea_tiempo_c1 || []).map(function (r) {
      return [esc(r.paso), esc(r.fecha), esc(r.autor), esc(r.estado), esc(r.fuente)];
    }));
  h += "<h3>C.2 — Tabla de hallazgos (" + (estatico.hallazgos_c2 || []).length + ")</h3>";
  h += "<p>Estado inicial de todos: Pendiente (en cola de paquetes; orden de la auditoría §7: H07 primero — sin clon sincronizado no hay paquete fiable — luego H01/H06-decisión/H10/H20/H09/H02/H03/H04). Cada paquete: revisión del Vigía antes de desplegar → despliegue → verificación en vivo del Vigía → TABLERO → Elán. Los hallazgos de la opción B ya cerrados no se re-listan: van en la línea de tiempo (§C.1) como cerrados, con su verificación.</p>";
  h += tabla(["ID", "Sev.", "Hallazgo", "Archivo + línea", "Estado"],
    (estatico.hallazgos_c2 || []).map(function (x) {
      return ["<strong>" + esc(x.id) + "</strong>", esc(x.severidad), esc(x.hallazgo),
        esc(x.archivo_linea), esc(x.estado)];
    }));
  var td = estatico.tres_deltas_c3 || {};
  h += "<h3>C.3 — Los tres Deltas, separados por diseño</h3>";
  ["a_agente_reglas", "b_enriquecido", "c_motor_repo"].forEach(function (k) {
    var t = td[k];
    if (t) h += "<p><strong>" + esc(t.titulo) + "</strong> " + esc(t.texto) + " <span class=\"muted\">" + esc(t.archivo_linea || "") + "</span></p>";
  });
  h += "<p><strong>" + esc(td.nota || "") + "</strong></p>";
  h += "<h3>Lo no verificado (auditoría §9)</h3><ul>" +
    (estatico.no_verificado || []).map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>";
  h += "<h3>Revisión de Datos (R-REV-1..13)</h3><p>R-REV-1 corrige la propia línea base (nada que rearrancar, incorrecto; cerrado por el GO 00:53); R-REV-2 = H09; R-REV-3 (la auditoría no existía al medir) queda superada por la entrega; R-REV-4 = H21; R-REV-5 = P-DEP-2; R-REV-6/7/8 corrigen cifras puntuales (diagnóstico 194 l.; precursor 93 vivas, id 60374, ciclo 28358 — con su fecha).</p>";
  h += "</section>";
  return h;
}

function bloqueD() {
  var h = '<section id="bloque-d"><h2>Bloque D — Reentrenamiento</h2>';
  if (!estatico) { h += sinDatos("auditoria_delta.json") + "</section>"; return h; }
  var fd = estatico.fases_d || {};
  h += "<p>" + esc(fd.nota || "") + "</p>";
  h += "<h3>Fases con candado</h3>";
  ["fase_1", "fase_2", "fase_3"].forEach(function (k) {
    var fa = fd[k];
    if (!fa) return;
    var cls = fa.estado === "Entregada" ? "pastilla-verde" : (fa.estado === "En curso" ? "pastilla-ambar" : "pastilla-gris");
    h += '<div class="fase"><h4>' + esc(fa.nombre) + ' <span class="pastilla ' + cls + '">' + esc(fa.estado) + "</span></h4>";
    h += "<p>" + esc(fa.que_es) + "</p>";
    h += "<p>" + esc(fa.detalle || "") + "</p>";
    h += '<p class="muted">Desbloquea cuando: ' + esc(fa.desbloquea_cuando || "") + "</p></div>";
  });
  ["d1_que_es_reentrenar_todo", "d2_precondiciones", "d3_mapa_impacto", "d4_cruce_nuevo", "d5_que_llena"].forEach(function (k) {
    var d = fd[k];
    if (!d) return;
    h += "<h3>" + esc(d.titulo || k) + "</h3>";
    if (d.texto) h += "<p>" + esc(d.texto) + "</p>";
    if (d.items) h += "<ul>" + d.items.map(function (x) { return "<li>" + esc(x) + "</li>"; }).join("") + "</ul>";
    if (d.estado) h += "<p>" + esc(d.estado) + "</p>";
    if (d.condicion) h += "<p>Condición: " + esc(d.condicion) + "</p>";
    if (d.implica) h += "<p>Implica: " + esc(d.implica.join("; ")) + "</p>";
    if (d.no_implica) h += "<p>" + esc(d.no_implica) + "</p>";
    if (d.sutura) h += "<p>Sutura: " + esc(d.sutura) + "</p>";
    if (d.a_pesos) h += "<p><strong>A. Pesos:</strong> " + esc(d.a_pesos) + "</p>";
    if (d.b_predicciones) h += "<p><strong>B. Predicciones:</strong> " + esc(d.b_predicciones) + "</p>";
    if (d.c_alcances) h += "<p><strong>C. Alcances:</strong> " + esc(d.c_alcances) + "</p>";
    if (d.nota) h += "<p>" + esc(d.nota) + "</p>";
    if (d.regla_cierre) h += "<p><strong>Regla de cierre:</strong> " + esc(d.regla_cierre) + "</p>";
    if (d.no_cambia) h += "<p><strong>Lo que NO cambia:</strong> " + esc(d.no_cambia) + "</p>";
  });
  var lb = fd.linea_base_casilla || {};
  h += "<h3>" + esc(lb.titulo || "Línea base de Datos") + "</h3>";
  h += "<p>" + esc(lb.texto || "") + "</p>";
  h += "<p>" + esc(lb.medicion_despues || "") + "</p>";
  h += "<h3>Preguntas a Elán</h3>";
  h += tabla(["ID", "Pregunta", "Estado según la documentación", "Posición del Vigía"],
    (estatico.preguntas_elan || []).map(function (x) {
      return ["<strong>" + esc(x.id) + "</strong>", esc(x.pregunta),
        esc(x.estado_segun_documentacion), esc(x.posicion_vigia || "—")];
    }));
  h += '<p class="muted">Nada en vivo sin GO: cada fase lleva su candado visible. El espacio no es consola de operación: no hay botones de entrenar, reiniciar ni desplegar. Solo estado y enlaces a los reportes.</p>';
  var dec = estatico.decisiones_elan_2026_11_26_0125 || null;
  if (dec && dec.respuestas) {
    h += "<h3>Decisiones de Elán (" + esc(dec.fecha || "") + ")</h3>";
    h += "<p>" + esc(dec.fuente || "") + "</p>";
    h += tabla(["ID", "Decisión"],
      dec.respuestas.map(function (r) {
        return ["<strong>" + esc(r.id) + "</strong>", esc(r.respuesta)];
      }));
  }
  h += "</section>";
  return h;
}

function renderDelta() {
  var h = cabeceraVista("Delta", ["delta", "consenso", "bots", "detecciones", "muro"]);
  h += "<p class=\"muted\">Vista 10 — cuatro bloques. Cada bloque lleva su propia frescura (el Estado se mueve cada 15 min, el Mérito cambia con cada despliegue, la Auditoría cambia cuando el Sabueso entrega, el Reentrenamiento cambia por fases). El mérito que se muestra es el que vota en vivo, verificado.</p>";
  h += bloqueA();
  h += bloqueB();
  h += bloqueC();
  h += bloqueD();
  return h;
}

/* ------------------------------------------------------------------ */
/* Arranque                                                            */
/* ------------------------------------------------------------------ */

function cargarTodo() {
  var nombres = ["overview", "muro", "precursores", "detecciones", "ciclos",
    "aciertos", "cimatica_ahora", "clima_espacial", "schumann_vivo",
    "nodos", "sismos", "delta", "consenso", "bots"];
  var promesas = nombres.map(function (n) {
    return fetchJSON(SNAP + n + ".json").then(function (j) { cache[n] = j; });
  });
  promesas.push(fetchJSON("auditoria_delta.json").then(function (j) { estatico = j; }));
  return Promise.all(promesas);
}

function render() {
  var params = new URLSearchParams(location.search);
  var vista = params.get("vista") || "principal";
  var conocido = false;
  VISTAS.forEach(function (v) { if (v[0] === vista) conocido = true; });
  if (!conocido) vista = "principal";
  var nav = '<nav>' + VISTAS.map(function (v) {
    return '<a href="?vista=' + v[0] + '"' + (v[0] === vista ? ' class="activo"' : "") + ">" + esc(v[1]) + "</a>";
  }).join("") + "</nav>";
  var cuerpo = "";
  if (vista === "principal") cuerpo = renderPrincipal();
  else if (vista === "muro") cuerpo = renderMuro();
  else if (vista === "precursores") cuerpo = renderPrecursores();
  else if (vista === "detecciones") cuerpo = renderDetecciones();
  else if (vista === "ciclos") cuerpo = renderCiclos();
  else if (vista === "aciertos") cuerpo = renderAciertos();
  else if (vista === "cimatica") cuerpo = renderCimatica();
  else if (vista === "clima") cuerpo = renderClima();
  else if (vista === "nodos") cuerpo = renderNodos();
  else if (vista === "delta") cuerpo = renderDelta();
  document.getElementById("nav").innerHTML = nav;
  document.getElementById("vista").innerHTML = cuerpo;
  document.getElementById("pie").innerHTML =
    '<p class="muted">Espacio D8 — Sentinel Omega. Estático: lee solo snapshots de estado/snapshots/ + auditoria_delta.json. ' +
    'Sin código de base de datos. Relee los JSON cada 60 s. ' +
    'Fuentes: auditoría Delta 351 l. md5 2110aa3e… (congelada), propuesta 168 l. md5 1b979e13… (congelada), ' +
    'línea base 109 l. md5 3b3848bc…, diseño 717 l. md5 e79c9427….</p>';
}

function arrancar() {
  cargarTodo().then(function () {
    render();
    setInterval(function () { cargarTodo().then(render); }, POLL_MS);
  });
}

document.addEventListener("DOMContentLoaded", arrancar);
