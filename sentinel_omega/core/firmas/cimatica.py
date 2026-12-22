"""
Cimática — snapshot de patrones de telemetría con conteo de frecuencia.

Idea (de Elán): cada ciclo se toma un snapshot del sistema y sus parámetros.
Primero se compara contra los patrones ya vistos:
  - Si es NUEVO → se guarda la telemetría COMPLETA (con el tiempo aparecerán
    los patrones).
  - Si YA EXISTE → solo se suma +1 a la frecuencia del patrón (contar, no
    anotar — igual que las correlaciones del Padre).

Así se va distinguiendo la cimática dentro de la telemetría, por nodo o
general, cuando resulta consistente para algún tipo de evento. Cualquier
alta o incremento dispara la revisión del Padre (trigger en Python); si el
patrón es consistente y está asociado a un tipo de evento, se envía una
alerta por Telegram (vía Consenso Vigilante).

La huella (clave) se construye con bandas logarítmicas con signo: es libre
de escala, agrupa estados parecidos bajo la misma clave y no necesita
configuración por variable.
"""

import hashlib
import json
import logging
import math
import sqlite3
from typing import Any, Dict, Optional, Tuple
from sentinel_omega.infrastructure.database.schema import ESPERA_CANDADO_S

logger = logging.getLogger(__name__)

# Frecuencia a partir de la cual un patrón se considera CONSISTENTE
# (cimática establecida, ya no coincidencia).
FRECUENCIA_CONSISTENTE = 3


def banda(v: float) -> int:
    """Banda logarítmica con signo: 0 para |v|<0.5, crece con la magnitud.

    Ej.: 0.3→0, 3→3, 8→4, 30→6, 300→10, -8→-4. Estados con magnitudes
    parecidas caen en la misma banda; el signo se conserva (Bz negativo
    NO es lo mismo que positivo).
    """
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return 0
    av = abs(v)
    if av < 0.5:
        return 0
    b = int(round(4 * math.log10(1 + av)))
    return b if v > 0 else -b


def clave_patron(features: Dict[str, Any]) -> str:
    """Huella discretizada y determinista de la telemetría."""
    partes = []
    for k in sorted(features):
        v = features[k]
        if isinstance(v, (int, float)):
            partes.append(f"{k}:{banda(float(v))}")
    return "|".join(partes)


def clave_hash(clave: str) -> int:
    """Número de 64 bits (con signo, cabe en INTEGER de SQLite) de la clave.

    La clave mide ~911 caracteres y el índice único la guardaba entera: 1.8 GB
    de índice sobre 2.7 GB de tabla, y otro 1.0 GB en la biblioteca (medido
    2026-12-17). Los índices van sobre este número. Las búsquedas de patrones
    comparan ADEMÁS la clave completa: una colisión nunca suma al patrón ajeno,
    y su alta la rechaza el índice único a la vista. El upsert de la biblioteca no puede (lo
    decide el índice), así que dos claves distintas con el mismo número y la
    misma clase se sumarían: probabilidad ~4e-9 con 380 mil figuras."""
    return int.from_bytes(
        hashlib.blake2b(clave.encode("utf-8"), digest_size=8).digest(),
        "big", signed=True)


def _columnas(conn: sqlite3.Connection, tabla: str) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({tabla})")}


def _ensure_tabla(conn: sqlite3.Connection) -> None:
    """Crea tbl_cimatica_patrones si no existe —
    para conexiones que no pasaron por init_database (scripts, DB viejas).

    Una tabla del formato viejo (sin `clave_h`) NO se migra aquí: son 2.7 GB
    y no deben reconstruirse a mitad de un ciclo. Falla a la vista y dice qué
    correr (`deploy/migrar_cimatica_clave_h.py`)."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tbl_cimatica_patrones ("
        "patron_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "clave TEXT NOT NULL, "
        "ambito TEXT NOT NULL DEFAULT 'general' "
        "CHECK(ambito IN ('general','nodo')), "
        "id_nodo INTEGER, event_class TEXT, "
        "telemetria_json TEXT NOT NULL DEFAULT '{}', "
        "frecuencia INTEGER NOT NULL DEFAULT 1, "
        "primera_vez TEXT DEFAULT (datetime('now')), "
        "ultima_vez TEXT DEFAULT (datetime('now')), "
        "frec_entrenada INTEGER, "
        "clave_h INTEGER NOT NULL)"
    )
    if "clave_h" not in _columnas(conn, "tbl_cimatica_patrones"):
        raise RuntimeError(
            "tbl_cimatica_patrones tiene el formato viejo (sin clave_h): "
            "correr deploy/migrar_cimatica_clave_h.py")
    # Único por (clave_h, ámbito, nodo): reemplaza al UNIQUE(clave, ...) que
    # copiaba la clave entera en el índice. Igual que antes, id_nodo NULL no
    # choca en un índice único de SQLite; la unicidad la da el SELECT previo.
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_cimatica_clave_h "
        "ON tbl_cimatica_patrones(clave_h, ambito, id_nodo)"
    )
    # Víspera de cada evento (retroetiquetar, biblioteca). Sin este índice cada
    # sismo leía la tabla entera: 2,266 MB x ~30 sismos = 66 GB por
    # verificación, que llenaban la RAM y trababan Kali (medido 2026-12-15).
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cimatica_clase_ultima "
        "ON tbl_cimatica_patrones(event_class, ultima_vez)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cimatica_ultima "
        "ON tbl_cimatica_patrones(ultima_vez)"
    )


def migrar_clave_h(conn: sqlite3.Connection) -> int:
    """Pasa tbl_cimatica_patrones del formato viejo al de `clave_h`.

    Reconstruye la tabla (SQLite no quita un UNIQUE de tabla sin hacerlo):
    tabla nueva con las MISMAS columnas más `clave_h`, copia de todas las filas
    con sus patron_id, verificación de conteo, y solo entonces se cambia el
    nombre. Todo en una transacción: si algo falla, queda la tabla vieja.
    Idempotente: con `clave_h` ya presente no hace nada. Devuelve filas
    copiadas (0 si no había nada que migrar)."""
    tablas = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if "tbl_cimatica_patrones" not in tablas:
        _ensure_tabla(conn)
        return 0
    cols = _columnas(conn, "tbl_cimatica_patrones")
    if "clave_h" in cols:
        return 0
    conn.create_function("clave_hash", 1, clave_hash, deterministic=True)
    viejas = ["patron_id", "clave", "ambito", "id_nodo", "event_class",
              "telemetria_json", "frecuencia", "primera_vez", "ultima_vez"]
    # `frec_entrenada` llega por ALTER en el primer reentrenamiento: una base
    # que nunca reentrenó no la tiene, y en la nueva queda NULL (no se rellena).
    if "frec_entrenada" in cols:
        viejas.append("frec_entrenada")
    faltan = [c for c in viejas if c not in cols]
    extra = sorted(cols - set(viejas))
    if faltan or extra:
        raise RuntimeError(f"tbl_cimatica_patrones inesperada: faltan {faltan}, sobran {extra}")
    n_antes = conn.execute("SELECT COUNT(*) FROM tbl_cimatica_patrones").fetchone()[0]
    # El contador del AUTOINCREMENT: sin conservarlo, la tabla nueva volvería a
    # repartir los patron_id de patrones ya podados, y un id viejo en una
    # alerta o en el log apuntaría a otro patrón.
    fila_seq = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name='tbl_cimatica_patrones'").fetchone()
    seq_antes = int(fila_seq[0]) if fila_seq else 0
    lista = ", ".join(viejas)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE tbl_cimatica_patrones RENAME TO tbl_cimatica_patrones__viejo")
        for idx in ("idx_cimatica_clase_ultima", "idx_cimatica_ultima", "idx_cimatica_frecuencia"):
            conn.execute(f"DROP INDEX IF EXISTS {idx}")
        conn.execute(
            "CREATE TABLE tbl_cimatica_patrones ("
            "patron_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "clave TEXT NOT NULL, "
            "ambito TEXT NOT NULL DEFAULT 'general' "
            "CHECK(ambito IN ('general','nodo')), "
            "id_nodo INTEGER, event_class TEXT, "
            "telemetria_json TEXT NOT NULL DEFAULT '{}', "
            "frecuencia INTEGER NOT NULL DEFAULT 1, "
            "primera_vez TEXT DEFAULT (datetime('now')), "
            "ultima_vez TEXT DEFAULT (datetime('now')), "
            "frec_entrenada INTEGER, "
            "clave_h INTEGER NOT NULL)")
        conn.execute(
            f"INSERT INTO tbl_cimatica_patrones ({lista}, clave_h) "
            f"SELECT {lista}, clave_hash(clave) FROM tbl_cimatica_patrones__viejo "
            "ORDER BY patron_id")
        n_despues = conn.execute("SELECT COUNT(*) FROM tbl_cimatica_patrones").fetchone()[0]
        if n_despues != n_antes:
            raise RuntimeError(f"copia incompleta: {n_despues} de {n_antes}")
        conn.execute("DROP TABLE tbl_cimatica_patrones__viejo")
        conn.execute(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) "
            "WHERE name = 'tbl_cimatica_patrones'", (seq_antes,))
        _ensure_tabla(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cimatica_frecuencia "
                     "ON tbl_cimatica_patrones(frecuencia DESC)")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    logger.info("CIMÁTICA: tabla migrada a clave_h (%d filas)", n_despues)
    return n_despues


def _preparar_reentrenamiento(conn: sqlite3.Connection) -> int:
    """Descuenta lo que contó el entrenamiento ANTERIOR, para no sumarlo dos veces.

    Medido el 2026-12-15: reentrenar sin vaciar la tabla (A5 tras A2) daba «0
    patrones nuevos, 338.000 incrementos» a los 169.000 eventos: cada víspera histórica contaba dos
    veces y los patrones cruzaban solos FRECUENCIA_CONSISTENTE, que es lo que
    alerta y lo que Beta-2 compara.

    `frec_entrenada` guarda la parte de `frecuencia` que puso el entrenamiento;
    el resto es de ciclos vivos y no se toca. Sobrevive a una corrida cortada:
    lo que alcanzó a sumar está en `frec_entrenada` y la siguiente lo descuenta.
    Devuelve cuántas filas descontó."""
    _ensure_tabla(conn)
    if "frec_entrenada" not in {f[1] for f in conn.execute(
            "PRAGMA table_info(tbl_cimatica_patrones)")}:
        conn.execute("ALTER TABLE tbl_cimatica_patrones ADD COLUMN frec_entrenada INTEGER")
    n = conn.execute(
        "UPDATE tbl_cimatica_patrones SET frecuencia = frecuencia - frec_entrenada, "
        "frec_entrenada = 0 WHERE frec_entrenada > 0").rowcount
    conn.commit()
    return n


def registrar_snapshot(
    conn: sqlite3.Connection,
    features: Dict[str, Any],
    id_nodo: Optional[int] = None,
    event_class: Optional[str] = None,
    commit: bool = True,
    silencioso: bool = False,
    entrenamiento: bool = False,
    cuando: Optional[str] = None,
) -> Tuple[int, bool, int]:
    """Registra el snapshot: alta con telemetría completa si es nuevo,
    frecuencia+1 si ya existe. Devuelve (patron_id, es_nuevo, frecuencia).

    commit=False y silencioso=True para barridos masivos (entrenamiento
    histórico): el llamador controla el commit y no se inunda el log.
    entrenamiento=True anota además el conteo en `frec_entrenada`
    (exige `_preparar_reentrenamiento` antes).
    cuando = fecha UTC de lo observado; None = ahora (ruta viva). La historia
    tiene que traer la SUYA: con la fecha del entrenamiento, los 352 mil
    patrones caían en la «víspera» del siguiente sismo real.
    """
    clave = clave_patron(features)
    if not clave:
        return (0, False, 0)
    _ensure_tabla(conn)
    ambito = "nodo" if id_nodo is not None else "general"

    fila = conn.execute(
        "SELECT patron_id, frecuencia, event_class FROM tbl_cimatica_patrones "
        "WHERE clave_h = ? AND ambito = ? AND id_nodo IS ? AND clave = ?",
        (clave_hash(clave), ambito, id_nodo, clave),
    ).fetchone()

    if fila is None:
        cur = conn.execute(
            "INSERT INTO tbl_cimatica_patrones "
            "(clave, clave_h, ambito, id_nodo, event_class, telemetria_json, "
            " primera_vez, ultima_vez) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime(COALESCE(?, 'now')), "
            " datetime(COALESCE(?, 'now')))",
            (clave, clave_hash(clave), ambito, id_nodo, event_class,
             json.dumps(features, default=float), cuando, cuando),
        )
        if entrenamiento:
            conn.execute("UPDATE tbl_cimatica_patrones SET frec_entrenada = 1 "
                         "WHERE patron_id = ?", (cur.lastrowid,))
        if commit:
            conn.commit()
        if not silencioso:
            logger.info(
                f"CIMÁTICA: patrón NUEVO ({ambito}"
                f"{f', nodo {id_nodo}' if id_nodo else ''}) — telemetría "
                f"completa guardada"
            )
            try:
                from sentinel_omega.infrastructure.messaging.alert_service import AlertService, AlertTemplates
                pid = int(cur.lastrowid or 0)
                msg = AlertTemplates.cimatica_nuevo(pid, clave or "", ambito, id_nodo, event_class)
                AlertService().dispatch(
                    msg,
                    channels=["telegram", "log"],
                    conn=conn,
                    # Contada en el reporte horario, no como aviso suelto.
                    extra={"unprecedented": False, "es_nuevo": True, "frecuencia": 1,
                           "patron_id": pid, "clave": clave},
                )
            except Exception as _e:
                logger.debug("cimatica NUEVO ingest failed: %s", _e)
        return (cur.lastrowid, True, 1)

    patron_id, frecuencia, ec_previa = fila
    # La etiqueta es la del evento de MAYOR prioridad que precedió (2026-12-17).
    # Antes ganaba el primero: con 280 mil sismos chicos llegando antes, 17 mil
    # de los 23 mil patrones consistentes quedaron como «víspera de un M2».
    from sentinel_omega.infrastructure.pipeline.entrenamiento import rango_clase
    nueva_ec = (event_class if rango_clase(event_class) > rango_clase(ec_previa)
                else ec_previa)
    conn.execute(
        "UPDATE tbl_cimatica_patrones SET frecuencia = frecuencia + 1, "
        "event_class = ?, "
        # Los barridos no van en orden (sísmicos y luego no sísmicos).
        "primera_vez = MIN(primera_vez, datetime(COALESCE(?, 'now'))), "
        "ultima_vez = MAX(ultima_vez, datetime(COALESCE(?, 'now'))) "
        "WHERE patron_id = ?",
        (nueva_ec, cuando, cuando, patron_id),
    )
    if entrenamiento:
        conn.execute("UPDATE tbl_cimatica_patrones SET frec_entrenada = "
                     "COALESCE(frec_entrenada, 0) + 1 WHERE patron_id = ?", (patron_id,))
    if commit:
        conn.commit()
    frecuencia += 1
    if frecuencia == FRECUENCIA_CONSISTENTE and not silencioso:
        logger.warning(
            f"CIMÁTICA CONSISTENTE: patrón {patron_id} ({ambito}) alcanzó "
            f"frecuencia {frecuencia}" + (f" — asociado a {nueva_ec}" if nueva_ec else "")
        )
        try:
            from sentinel_omega.infrastructure.messaging.alert_service import AlertService, AlertTemplates
            # clave ya calculada arriba
            _clave = clave if 'clave' in locals() else ""
            msg = AlertTemplates.cimatica_consistente(patron_id, _clave or str(clave), frecuencia, nueva_ec, ambito, id_nodo)
            AlertService().dispatch(
                msg,
                channels=["telegram", "log"],
                conn=conn,
                extra={"es_nuevo": False, "frecuencia": frecuencia, "patron_id": patron_id, "clave": _clave},
            )
            # Foto por incremento consistente: ruido. El digest horario cubre el concentrado.
        except Exception as _e:
            logger.debug(f"cimatica telegram fail: {_e}")
    return (patron_id, False, frecuencia)


def entrenar_cimatica(
    db_path: str,
    max_eventos: Optional[int] = None,
) -> Dict[str, int]:
    """Entrenamiento cimático: graba en tbl_cimatica_patrones la telemetría
    de la víspera de CADA evento histórico (sísmico y no sísmico), con las
    frecuencias ya contadas — para no esperar meses de ciclos vivos.

    Usa exactamente la misma extracción de features de la Fase 1
    (extraer_features_ventana): la cimática histórica y la viva hablan el
    mismo idioma y caen en las mismas claves.
    """
    import sqlite3 as _sq
    from sentinel_omega.core.firmas.signature_engine import (
        extraer_features_ventana,
    )
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        MIN_MAGNITUD_OBSERVAR, _event_class,
    )

    conn = _sq.connect(db_path, timeout=ESPERA_CANDADO_S)
    descontados = _preparar_reentrenamiento(conn)
    eventos = conn.execute(
        "SELECT timestamp_blk, id_nodo, sismo_max_mag "
        "FROM mat_sismicidad_hora_nodo WHERE sismo_max_mag >= ? "
        "ORDER BY timestamp_blk", (MIN_MAGNITUD_OBSERVAR,),
    ).fetchall()
    no_sismicos = []
    try:
        no_sismicos = conn.execute(
            "SELECT timestamp_blk, id_nodo, event_class "
            "FROM tbl_eventos_no_sismicos ORDER BY timestamp_blk"
        ).fetchall()
    except _sq.OperationalError:
        pass
    if max_eventos:
        eventos = eventos[:max_eventos]

    stats = {"eventos": 0, "patrones_nuevos": 0, "incrementos": 0,
             "sin_datos": 0}
    logger.info(
        f"=== ENTRENAMIENTO CIMÁTICO: {len(eventos)} eventos sísmicos + "
        f"{len(no_sismicos)} no sísmicos ==="
    )

    if descontados:
        logger.info("  Cimática: descontado el entrenamiento anterior en %d patrones", descontados)

    def _procesar(ts, id_nodo, clase):
        features = extraer_features_ventana(conn, ts, id_nodo)
        if features is None:
            stats["sin_datos"] += 1
            return
        stats["eventos"] += 1
        for nodo_reg in (None, id_nodo):     # general + por nodo
            _, es_nuevo, _ = registrar_snapshot(
                conn, features, id_nodo=nodo_reg, event_class=clase,
                commit=False, silencioso=True, entrenamiento=True,
                cuando=ts,
            )
            stats["patrones_nuevos" if es_nuevo else "incrementos"] += 1
        if stats["eventos"] % 1000 == 0:
            conn.commit()
            logger.info(
                f"  Cimática: {stats['eventos']} eventos — "
                f"{stats['patrones_nuevos']} patrones nuevos, "
                f"{stats['incrementos']} incrementos"
            )

    for ts, id_nodo, mag in eventos:
        _procesar(ts, id_nodo, _event_class(mag))
    for ts, id_nodo, clase in no_sismicos:
        _procesar(ts, id_nodo, clase)

    # Patrones que solo existían por un entrenamiento anterior (cambió la
    # extracción o el nodo): nadie los vio ni en la historia ni en vivo.
    stats["retirados"] = conn.execute(
        "DELETE FROM tbl_cimatica_patrones WHERE frecuencia <= 0").rowcount
    conn.commit()
    # La biblioteca de figuras es DERIVADA de los mismos eventos: se
    # reconstruye al final de cada entrenamiento para no divergir de
    # tbl_cimatica_patrones (misma extracción, mismas claves).
    try:
        from sentinel_omega.core.firmas.biblioteca_cimatica import (
            construir_biblioteca,
        )
        bib = construir_biblioteca(conn)
        logger.info(f"  Biblioteca de figuras tras entrenamiento: {bib}")
    except Exception as e:  # noqa: BLE001 — el entrenamiento ya está hecho
        logger.warning("Biblioteca de figuras no construida: %s", e)
    # Los centroides del tono (capa espectral) también son derivados de los
    # mismos eventos: se construyeron UNA vez el 2026-10-21 y ningún rebuild
    # los volvía a hacer (auditoría 2026-12-22). Tardan ~12 s.
    try:
        from sentinel_omega.core.firmas.cimatica_espectral import (
            construir_centroides,
        )
        cent = construir_centroides(conn)
        stats["centroides_tono"] = (
            None if cent is None else
            {k: v["n"] for k, v in cent.items() if isinstance(v, dict)})
        logger.info("  Centroides del tono tras entrenamiento: %s",
                    stats["centroides_tono"])
    except Exception as e:  # noqa: BLE001 — el entrenamiento ya está hecho
        logger.warning("Centroides del tono no construidos: %s", e)
    logger.info(f"Entrenamiento cimático completo: {stats}")
    conn.close()
    return stats


def patrones_consistentes(
    conn: sqlite3.Connection,
    min_frecuencia: int = FRECUENCIA_CONSISTENTE,
    limite: int = 20,
) -> list:
    """Patrones que RESALTAN: primero los asociados a un evento (lo que
    importa es qué desatan), luego por frecuencia."""
    return conn.execute(
        "SELECT patron_id, ambito, id_nodo, event_class, frecuencia, "
        "primera_vez, ultima_vez FROM tbl_cimatica_patrones "
        "WHERE frecuencia >= ? "
        "ORDER BY (event_class IS NOT NULL) DESC, frecuencia DESC LIMIT ?",
        (min_frecuencia, limite),
    ).fetchall()


# Ventana de víspera para retro-etiquetar (h) y gracia antes de podar (días)
VISPERA_H = 72
DIAS_GRACIA_PODA = 30


def retroetiquetar_patrones(
    conn: sqlite3.Connection,
    eventos: list,
    ventana_h: int = VISPERA_H,
) -> int:
    """Cuando ocurre un evento REAL, etiqueta los patrones sin evento cuya
    última aparición cayó en su víspera de 72 h.

    En vivo el snapshot se graba ANTES de saber qué desata; el evento llega
    después. Esto cierra el lazo: lo que importa no es la telemetría, es el
    evento — y esta función le dice a cada patrón qué desató.

    eventos: [{"epoch": s, "magnitude": ..}, ...] (los del Juez).
    """
    from datetime import datetime, timezone

    # D2 (2026-11-12): el piso de evento es MIN_MAGNITUD_FIRMA (5.5) y la
    # clase es la de _event_class — el int(mag) colisionaba M5.2 (SISMO_M5_low)
    # con el SISMO_M5 exigible (5.5+). Import local: mismo patron que
    # entrenar_cimatica (evita el ciclo con el pipeline).
    from sentinel_omega.infrastructure.pipeline.entrenamiento import (
        MIN_MAGNITUD_FIRMA,
        _event_class,
    )

    etiquetados = 0
    for ev in eventos:
        epoch = ev.get("epoch")
        mag = ev.get("magnitude") or 0.0
        if epoch is None or mag < MIN_MAGNITUD_FIRMA:
            continue
        clase = _event_class(mag)
        ini = datetime.fromtimestamp(
            epoch - ventana_h * 3600, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M:%S")
        fin = datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S")
        etiquetados += conn.execute(
            "UPDATE tbl_cimatica_patrones SET event_class = ? "
            "WHERE event_class IS NULL AND ultima_vez BETWEEN ? AND ?",
            (clase, ini, fin),
        ).rowcount
    if etiquetados:
        conn.commit()
        logger.info(
            f"CIMÁTICA: {etiquetados} patrones retro-etiquetados con el "
            f"evento que desataron"
        )
    return etiquetados


def poda_cimatica(
    conn: sqlite3.Connection,
    dias_gracia: int = DIAS_GRACIA_PODA,
) -> int:
    """Poda del ruido, con base en los eventos.

    La línea base es TODA la telemetría, pero el patrón que tras su periodo
    de gracia nunca se asoció a un evento es ruido: no desata nada y se
    elimina. Lo que resalta (asociado a eventos) se queda para siempre.
    """
    podados = conn.execute(
        "DELETE FROM tbl_cimatica_patrones WHERE event_class IS NULL "
        "AND primera_vez < datetime('now', ?)",
        (f"-{dias_gracia} days",),
    ).rowcount
    if podados:
        conn.commit()
        logger.info(
            f"CIMÁTICA: poda de ruido — {podados} patrones sin evento "
            f"asociado tras {dias_gracia} días de gracia eliminados"
        )
    return podados
