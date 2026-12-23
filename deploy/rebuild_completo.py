#!/usr/bin/env python3
"""
Rebuild completo y autónomo de Sentinel Omega — corre solo, deja el reporte.

Hace TODA la chamba de una corrida en orden, sin intervención:
  1. Para el launcher: stop del servicio systemd (+ watchdog, que lo
     re-levanta) y kill del PID como respaldo (A8).
  2. Respaldo verificado de la DB con timestamp (C-M15) y LUEGO VACÍA la
     memoria aprendida (firmas, pesos, correlaciones, orden, sesgo, lags,
     secuencias, cimática) — se conserva la fase 'viva' del Juez
     (append-only) y TODO el backcast crudo. Si el respaldo falla o no se
     verifica, el wipe NO corre y el rebuild aborta.
  3. init_database → aplica migración 1NF (eventos_json→hija, muestreo),
     índices (incl. el compuesto), tablas nuevas y vistas.
  4. TUNING previo: ANALYZE + PRAGMA optimize (planner al día tras los
     cambios de índice).
  5. Entrenamiento completo (sesgo PRE → Fase 1 + 1b → Fase 2 → lags →
     correlaciones → cimática histórica → sesgo POST) con el código NUEVO
     (registrar normalizado, sin el O(n²) — mucho más rápido que la corrida
     vieja).
  6. Disciplina de trasfondo + barrido diario (que ahora corre TODOS los
     cruces: orden de precursores multi-bot, secuencia de nodos global/local,
     poda cimática).
  7. TUNING final: VACUUM (recupera disco de los arrays viejos) + ANALYZE.
  8. Genera el reporte y escribe un REPORTE_REBUILD.md con el resumen.

Uso:
    python deploy/rebuild_completo.py            # todo
    python deploy/rebuild_completo.py --no-wipe  # sin vaciar (continuar)

Diseñado para correr en background y sobrevivir solo:
    nohup python deploy/rebuild_completo.py > estado/rebuild.log 2>&1 &
"""

import argparse
import hashlib
import logging
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [REBUILD] %(levelname)s %(message)s",
)
logger = logging.getLogger("rebuild")

DB = str(RAIZ / "sentinel_omega" / "data" / "SENTINEL_OMEGA_PRO.db")
PID = RAIZ / "sentinel_omega" / "data" / "sentinel_omega.pid"
REPORTE_OUT = RAIZ / "estado" / "REPORTE_REBUILD.md"

# Respaldo previo al wipe (C-M15): copia con timestamp de la DB, verificada
# antes de borrar nada. Regla permanente de Elán: verificar → respaldar →
# verificar respaldo → GO → borrar.
RESPALDOS_DIR = RAIZ / "respaldos-rebuild"

# Memoria aprendida a vaciar (se reconstruye desde cero). La lista vive en
# core/memoria_aprendida.py porque `entrenar()` exige esas mismas tablas vacías.
# NUNCA se tocan las predicciones en vivo del Juez ('viva', 'pre_*') ni el
# backcast crudo.
from sentinel_omega.core.memoria_aprendida import MEMORIA, vaciar  # noqa: E402

WIPE = [(tabla, f"DELETE FROM {tabla} {donde}".strip()) for tabla, donde in MEMORIA]

resumen: dict = {"pasos": [], "inicio": None, "fin": None}


def _paso(nombre, fn):
    t0 = time.time()
    logger.info(f"▶ {nombre}")
    try:
        detalle = fn()
        dt = time.time() - t0
        logger.info(f"✔ {nombre} ({dt:.0f}s)")
        resumen["pasos"].append({"paso": nombre, "ok": True,
                                 "seg": round(dt), "detalle": detalle})
    except Exception as e:
        dt = time.time() - t0
        logger.error(f"[X] {nombre} FALLO: {e}")
        resumen["pasos"].append({"paso": nombre, "ok": False,
                                 "seg": round(dt), "error": str(e)})


def parar_launcher():
    # A8 2026-11-13: matar solo el PID NO basta. El launcher corre bajo
    # systemd con Restart=always (10 s; verificado: systemctl --user show
    # sentinel-omega.service -> Restart=always) y ADEMAS el watchdog lo
    # re-levanta cada 60 s si lo ve inactivo (network_watchdog.py:60-61,
    # WATCHDOG_RESTORE_UNITS incluye sentinel-omega; CHECK_INTERVAL_S=60).
    # Sin parar ambos, systemd o el watchdog reinician el launcher en
    # medio del wipe. Orden: watchdog primero (si no, re-levanta el
    # launcher entre los dos stops), luego el launcher. Todo fail-soft:
    # si no hay systemd o el servicio no existe, sigue el kill del PID
    # (caso nohup manual). vigilar_rebuild.sh vuelve a arrancar ambos
    # al final del rebuild.
    import subprocess
    for svc in ("sentinel-omega-watchdog.service",
                "sentinel-omega.service"):
        try:
            subprocess.run(["systemctl", "--user", "stop", svc],
                           check=False, capture_output=True, timeout=60)
        except Exception:
            pass
    if PID.exists():
        try:
            import os
            import signal
            pid = int(PID.read_text().strip())
            os.kill(pid, signal.SIGTERM)
            time.sleep(3)
        except (ProcessLookupError, ValueError, OSError):
            pass
        PID.unlink(missing_ok=True)
    return "PID limpio"


def vaciar_memoria():
    conn = sqlite3.connect(DB, timeout=60)
    try:
        return vaciar(conn)
    finally:
        conn.close()


def respaldar_memoria():
    """Copia con timestamp de la DB ANTES del wipe, y la verifica.

    Regla permanente de Elán (verificar → respaldar → verificar respaldo
    → GO → borrar): si el respaldo falla o no se verifica, levanta
    RuntimeError y el wipe NO corre — main() aborta antes de vaciar
    (ver respaldo_o_abortar).

    El launcher ya está parado (parar_launcher corre antes), así que la DB
    no tiene escritores; el checkpoint WAL se fuerza aquí para que la copia
    incluya todo lo confirmado. El wipe solo toca tablas de esta DB, así
    que una copia del archivo la cubre entera.
    """
    if not Path(DB).exists():
        raise RuntimeError(f"respaldo imposible: no existe la DB {DB}")
    # 1. Checkpoint WAL: lo confirmado pasa al archivo principal. Si otro
    # proceso tiene la DB abierta, el checkpoint queda ocupado (busy) y el
    # respaldo no es seguro: se niega en vez de copiar a medias.
    conn = sqlite3.connect(DB)
    try:
        ocupado, _log, _chk = conn.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if ocupado:
            raise RuntimeError(
                "checkpoint WAL ocupado: otro proceso tiene la DB abierta; "
                "el respaldo no es seguro")
        conn.commit()
    finally:
        conn.close()
    # 2. Copiar con timestamp (UTC, al segundo).
    RESPALDOS_DIR.mkdir(parents=True, exist_ok=True)
    marca = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    destino = RESPALDOS_DIR / f"SENTINEL_OMEGA_PRO_{marca}.db"
    if destino.exists():
        raise RuntimeError(f"respaldo imposible: ya existe {destino}")
    shutil.copy2(DB, destino)
    # 3. Verificar: presencia + tamaño + integridad + contenido (conteos
    # de cada tabla que el wipe va a vaciar, leídos de la COPIA).
    if not destino.exists():
        raise RuntimeError(f"respaldo no apareció: {destino}")
    tam_origen = Path(DB).stat().st_size
    tam_copia = destino.stat().st_size
    if tam_copia != tam_origen:
        raise RuntimeError(
            f"respaldo con tamaño distinto: origen {tam_origen} B, "
            f"copia {tam_copia} B ({destino})")
    copia = sqlite3.connect(f"file:{destino}?mode=ro", uri=True)
    try:
        integ = copia.execute("PRAGMA integrity_check").fetchone()[0]
        if integ != "ok":
            raise RuntimeError(
                f"respaldo con integridad {integ!r}: {destino}")
        conteos = {}
        for nombre, _sql in WIPE:
            tabla = nombre.split("(")[0]
            try:
                conteos[tabla] = copia.execute(
                    f"SELECT COUNT(*) FROM {tabla}").fetchone()[0]
            except sqlite3.OperationalError:
                conteos[tabla] = "n/a"
    finally:
        copia.close()
    # 4. Huella sha256 de la copia (recibo).
    h = hashlib.sha256()
    with open(destino, "rb") as f:
        for bloque in iter(lambda: f.read(1 << 20), b""):
            h.update(bloque)
    sha = h.hexdigest()
    logger.info("Respaldo verificado: %s (%d B, sha256 %s…, integridad ok)",
                destino, tam_copia, sha[:16])
    return {"respaldo": str(destino), "bytes": tam_copia, "sha256": sha,
            "integridad": "ok", "conteos": conteos}


def respaldo_o_abortar():
    """Paso de respaldo con puerta: si no se verifica, aborta (SystemExit).

    El wipe NUNCA corre sin respaldo verificado. Se registra como paso en
    el resumen (sale en REPORTE_REBUILD.md) y, si falla, el rebuild se
    detiene aquí mismo.
    """
    _paso("Respaldar memoria aprendida", respaldar_memoria)
    if not resumen["pasos"][-1]["ok"]:
        logger.error(
            "Respaldo NO verificado: el wipe NO corre; abortando el "
            "rebuild (regla verificar → respaldar → verificar respaldo "
            "→ GO → borrar)")
        raise SystemExit(1)
    return resumen["pasos"][-1]["detalle"]


def inicializar():
    from sentinel_omega.infrastructure.database.schema import init_database
    conn = init_database(DB)   # migración + índices + tablas + vistas
    conn.close()
    return "esquema, migración, índices y vistas aplicados"


def tuning(vacuum: bool):
    conn = sqlite3.connect(DB)
    if vacuum:
        conn.execute("VACUUM")
    conn.execute("ANALYZE")
    conn.execute("PRAGMA optimize")
    conn.commit()
    conn.close()
    return f"ANALYZE + optimize{' + VACUUM' if vacuum else ''}"


def entrenar(continuar: bool = False):
    from sentinel_omega.infrastructure.pipeline.entrenamiento import entrenar
    # La Fase 1 por bot, un proceso cada uno. El módulo existía con sus pruebas
    # desde antes y NADIE lo llamaba --- el rebuild usaba el secuencial. Techo
    # medido el 2026-09-26, ya con la matriz viva del motor de firmas: 2,53x, y
    # lo fija el padre, que ve todos los eventos y no se puede partir.
    #
    # Se elige con REBUILD_PARALELO en vez de dejarlo fijo, porque la decisión
    # tiene riesgo: el paralelo nunca ha corrido completo. Sus pruebas pasan y
    # la equivalencia está argumentada, pero NO medida --- si produjera firmas
    # mal, se descubriría con la memoria ya reconstruida. Por defecto, serie.
    import os
    paralelo = os.environ.get("REBUILD_PARALELO", "0") == "1"
    logger.info("Fase 1 en %s", "PARALELO (por bot)" if paralelo else "SERIE")
    return entrenar(DB, paralelo=paralelo, continuar=continuar)


def bandas_por_lugar():
    from sentinel_omega.core.firmas.bandas_lugar_memoria import entrenar_bandas_lugar
    return {b: f"{e['acierto']:.3f} [{e['ic_bajo']:.3f}, {e['ic_alto']:.3f}]"
               + ("" if e["habla"] else " calla")
            for b, e in entrenar_bandas_lugar(DB).items()}


def aprender_de_errores():
    """Arma a los hijos y al Padre ONNX con la historia y con sus errores.

    Hasta el 2026-12-16 el rebuild botaba firmas y pesos pero dejaba los modelos
    de la corrida anterior: el Padre no se armaba aquí en ninguna fase. Es el
    mismo script del timer semanal, para que no haya dos maneras de entrenarlo.
    Va después de `entrenar` porque ese paso deja al día los eventos."""
    import subprocess
    r = subprocess.run(["bash", str(RAIZ / "deploy" / "aprendizaje_semanal.sh"),
                        "--en-rebuild"], check=False)
    if r.returncode:
        raise RuntimeError(f"{r.returncode} paso(s) fallaron; siguen los modelos anteriores")
    return "hijos y Padre reentrenados (models/sombra)"


def disciplina_y_barrido():
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        disciplina_trasfondo,
    )
    from sentinel_omega.infrastructure.pipeline.mantenimiento import (
        barrido_diario,
    )
    out = {}
    try:
        out["disciplina"] = disciplina_trasfondo(DB)
    except Exception as e:
        out["disciplina"] = f"error: {e}"
    out["barrido"] = barrido_diario(DB)
    return out


def generar_reportes():
    import subprocess
    # A8 2026-11-13: check=False tragaba el crash de generar_reporte.py
    # (M1, AttributeError cada 2 h) en silencio y el rebuild se marcaba
    # OK. Ahora cada script corre con check=True y los fallos se juntan:
    # los dos reportes se intentan siempre y el paso falla (visible como
    # [X] en el log del rebuild, via _paso) si alguno cae.
    fallos = []
    for script in ("generar_reporte.py", "reporte_ejecutivo.py"):
        try:
            subprocess.run([sys.executable, str(RAIZ / "deploy" / script)],
                           check=True)
        except subprocess.CalledProcessError as e:
            fallos.append(f"{script}: exit {e.returncode}")
    if fallos:
        raise RuntimeError("generar_reportes con fallos: "
                           + "; ".join(fallos))
    return "REPORTE.md + REPORTE_EJECUTIVO.md"


def escribir_reporte_rebuild():
    conn = sqlite3.connect(DB)

    def q1(sql, d=0):
        try:
            r = conn.execute(sql).fetchone()
            return r[0] if r and r[0] is not None else d
        except sqlite3.OperationalError:
            return d

    firmas = q1("SELECT COUNT(*) FROM view_firmas")
    consol = q1("SELECT COUNT(*) FROM view_firmas WHERE estado='consolidada'")
    pesos = conn.execute(
        "SELECT bot_name, ROUND(peso,3) FROM view_pesos_bots "
        "ORDER BY bot_name").fetchall() if q1(
        "SELECT COUNT(*) FROM view_pesos_bots") else []
    # Desde el 2026-10-08 se leen tambien `falsa_alarma` y `ganancia`. Sin
    # ellas el reporte mostraba «causal 0,95» como si fuera un logro, cuando la
    # falsa alarma era 0,945 y la ganancia +0,005: reconocer todo emparejando
    # todo. El operador lee ESTE archivo, asi que el numero que decide tiene
    # que estar aqui.
    _cols_sesgo = {r[1] for r in conn.execute(
        "PRAGMA table_info(tbl_sesgo_aprendizaje)")}
    _tiene_ganancia = {"falsa_alarma", "ganancia"} <= _cols_sesgo
    if q1("SELECT COUNT(*) FROM view_sesgo_aprendizaje") and _tiene_ganancia:
        sesgo = conn.execute(
            "SELECT bot, ROUND(recon_insample,3), ROUND(recon_causal,3), "
            "ROUND(sesgo,3), ROUND(falsa_alarma,3), ROUND(ganancia,3), "
            "castigos FROM view_sesgo_aprendizaje ORDER BY bot").fetchall()
    elif q1("SELECT COUNT(*) FROM view_sesgo_aprendizaje"):
        sesgo = [(b, i, c, s, None, None, None) for b, i, c, s in conn.execute(
            "SELECT bot, ROUND(recon_insample,3), ROUND(recon_causal,3), "
            "ROUND(sesgo,3) FROM view_sesgo_aprendizaje ORDER BY bot")]
    else:
        sesgo = []
    # Cuanta memoria quedo EXIGIBLE, que es lo que el sistema puede exigir.
    if "exigible" in {r[1] for r in conn.execute("PRAGMA table_info(TBL_FIRMAS)")}:
        exig = conn.execute(
            "SELECT bot_name, "
            " SUM(CASE WHEN estado='consolidada' THEN 1 ELSE 0 END), "
            " SUM(CASE WHEN estado='consolidada' AND COALESCE(exigible,1)=1 "
            "          THEN 1 ELSE 0 END) "
            "FROM view_firmas GROUP BY bot_name ORDER BY 2 DESC").fetchall()
    else:
        exig = []
    cim = q1("SELECT COUNT(*) FROM tbl_cimatica_patrones")
    glob = q1("SELECT COUNT(*) FROM tbl_secuencia_veredictos WHERE alcance='GLOBAL'")
    loc = q1("SELECT COUNT(*) FROM tbl_secuencia_veredictos WHERE alcance='LOCAL'")
    viva = dict(conn.execute(
        "SELECT resultado, COUNT(*) FROM viva_real GROUP BY resultado"
    ).fetchall()) if True else {}
    tam_mb = round(Path(DB).stat().st_size / 1e6, 1)
    conn.close()

    L = [
        "# 🔧 Rebuild completo — reporte final",
        f"*Generado {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC*",
        "",
        "## Pasos ejecutados",
        "",
        "| Paso | Estado | Tiempo |",
        "|---|---|---:|",
    ]
    for p in resumen["pasos"]:
        estado = "✅" if p["ok"] else f"❌ {p.get('error','')[:60]}"
        L.append(f"| {p['paso']} | {estado} | {p['seg']}s |")
    dur = ((resumen["fin"] or 0) - (resumen["inicio"] or 0)) / 60
    L += [
        "",
        f"**Duración total:** {dur:.0f} min · **Tamaño DB:** {tam_mb} MB",
        "",
        "## Memoria reconstruida",
        f"- Firmas: **{firmas:,}** ({consol:,} consolidadas)",
        f"- Patrones cimáticos: **{cim:,}**",
        f"- Rutas de propagación: **{glob}** globales · **{loc}** locales",
        "",
        "## Pesos por bot",
        "",
    ]
    if pesos:
        L += ["| Bot | Peso |", "|---|---:|"]
        L += [f"| {b} | {p} |" for b, p in pesos]
    else:
        L.append("*(pesos aún no calculados)*")
    L += ["", "## Sesgo de aprendizaje — y la GANANCIA, que es lo que decide", ""]
    if sesgo:
        L += ["> `causal` es cuántos eventos reconoce; `f.alarma`, cuánta CALMA",
              "> empareja igual. La **ganancia** es la resta, y es el número que",
              "> importa: reconocer el 95 % emparejando el 94,5 % es ganancia",
              "> 0,005, o sea alarmismo, no aprendizaje.", ""]
        L += ["| Bot | In-sample | Causal | f.alarma | **Ganancia** | Castigos |",
              "|---|---:|---:|---:|---:|---:|"]
        for fila in sesgo:
            b, i, c, s, fa, g, ca = fila
            marca = ""
            if g is not None:
                marca = " ⚠" if g <= 0.02 else ""
            L.append(f"| {b} | {i} | {c} | {fa if fa is not None else '—'} | "
                     f"**{g if g is not None else '—'}**{marca} | "
                     f"{ca if ca is not None else '—'} |")
    else:
        L.append("*(sesgo aún no calculado)*")

    L += ["", "## Memoria EXIGIBLE (consolidada y que discrimina)", ""]
    if exig:
        L += ["> `consolidada` es recurrencia; `exigible` es que la firma",
              "> empareje eventos MÁS que calma. Son dos cosas distintas desde",
              "> el 2026-10-07: la promoción va por recurrencia, así que un",
              "> patrón que reaparece en calma se consolidaba igual.", ""]
        L += ["| Bot | Consolidadas | Exigibles | % |", "|---|---:|---:|---:|"]
        tc = te = 0
        for b, c, e in exig:
            c, e = c or 0, e or 0
            tc += c; te += e
            pct = f"{100.0 * e / c:.1f} %" if c else "—"
            L.append(f"| {b} | {c:,} | {e:,} | {pct} |")
        pct = f"{100.0 * te / tc:.1f} %" if tc else "—"
        L.append(f"| **total** | **{tc:,}** | **{te:,}** | **{pct}** |")
    else:
        L.append("*(discriminación aún no medida)*")
    L += [
        "", "## Asertividad viva (append-only, no se tocó)",
        f"- {viva}", "",
        "*Reporte autogenerado por deploy/rebuild_completo.py*",
    ]
    REPORTE_OUT.parent.mkdir(parents=True, exist_ok=True)
    REPORTE_OUT.write_text("\n".join(L), encoding="utf-8")
    return str(REPORTE_OUT)


def empujar_reporte(rama: str):
    """Best-effort: commitea y empuja los reportes para que la corrida
    autónoma deje el resultado en el repo aunque nadie esté mirando."""
    import subprocess

    def _run(*a):
        return subprocess.run(a, cwd=str(RAIZ), check=False,
                              capture_output=True, text=True)
    _run("git", "add", "estado/")
    r = _run("git", "diff", "--cached", "--quiet")
    if r.returncode == 0:
        return "sin cambios que empujar"
    _run("git", "-c", "user.name=roy-rebuild",
         "-c", "user.email=actions@users.noreply.github.com",
         "commit", "-m",
         f"Reporte de rebuild {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC")
    _run("git", "pull", "--rebase", "origin", rama)
    push = _run("git", "push", "origin", rama)
    return "empujado" if push.returncode == 0 else f"push falló: {push.stderr[:80]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-wipe", action="store_true",
                    help="no vaciar la memoria aprendida")
    ap.add_argument("--no-vacuum", action="store_true",
                    help="saltar VACUUM final (si el disco está justo)")
    ap.add_argument("--push", metavar="RAMA",
                    help="commitear+empujar el reporte al terminar")
    args = ap.parse_args()

    resumen["inicio"] = time.time()
    logger.info("=== REBUILD COMPLETO — inicio ===")

    _paso("Parar launcher", parar_launcher)
    # O-ITEM5-6 (2026-11-27): si "Parar launcher" falla, el rebuild NO corre.
    # _paso captura la excepción, loguea [X] FALLO y pone ok=False, pero
    # main() seguía al wipe aunque el launcher no se hubiera parado — con
    # Restart=always + watchdog, el launcher revive en medio del wipe.
    # Mismo patrón que respaldo_o_abortar (C-M15): revisar ok y abortar.
    if not resumen["pasos"][-1]["ok"]:
        logger.error(
            "Parar launcher FALLÓ: el rebuild NO corre (con Restart=always + "
            "watchdog, el launcher reviviría en medio del wipe)")
        raise SystemExit(1)
    if not args.no_wipe:
        respaldo_o_abortar()
        _paso("Vaciar memoria aprendida", vaciar_memoria)
        if not resumen["pasos"][-1]["ok"]:
            logger.error("El borrado FALLÓ (revertido): no se entrena encima "
                         "de la memoria anterior")
            raise SystemExit(1)
    _paso("init_database (migración + índices + vistas)", inicializar)
    _paso("Tuning previo (ANALYZE + optimize)", lambda: tuning(vacuum=False))
    _paso("Entrenamiento completo", lambda: entrenar(continuar=args.no_wipe))
    if not resumen["pasos"][-1]["ok"]:
        logger.error("El entrenamiento FALLÓ: no se disciplina ni se reporta "
                     "sobre memoria a medias")
        raise SystemExit(1)
    _paso("Bandas por lugar (víspera/calma)", bandas_por_lugar)
    _paso("Hijos y Padre aprenden de sus errores", aprender_de_errores)
    _paso("Disciplina + barrido (cruces)", disciplina_y_barrido)
    _paso("Tuning final (VACUUM + ANALYZE)",
          lambda: tuning(vacuum=not args.no_vacuum))
    _paso("Generar reportes", generar_reportes)

    resumen["fin"] = time.time()
    _paso("Escribir reporte del rebuild", escribir_reporte_rebuild)
    if args.push:
        _paso("Empujar reporte al repo", lambda: empujar_reporte(args.push))
    logger.info(f"=== REBUILD COMPLETO — fin ({REPORTE_OUT}) ===")


if __name__ == "__main__":
    main()
