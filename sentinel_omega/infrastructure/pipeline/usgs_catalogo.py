"""Catalogo USGS en una sola tabla, una fila por id.

La peticion es format=geojson. Si el conteo pasa de 20000, USGS responde
400: se parte la ventana en el tiempo, nunca por profundidad. La profundidad
va en la tercera coordenada. Vacio queda NULL. Un 0 se queda 0.
"""
from __future__ import annotations

import bisect
import json
import math
from datetime import datetime, timedelta, timezone

from sentinel_omega.core.sismicidad import _haversine_km

LIMITE_USGS = 20000
# Mismo corte que precursor_types.detect_tsunami_potential (depth_km < 70).
CORTE_PROFUNDIDAD_KM = 70.0

COLUMNAS_NUEVAS = (
    ("depth_km", "REAL"),
    ("mag_type", "TEXT"),
    ("event_type", "TEXT"),
    ("place", "TEXT"),
    ("status", "TEXT"),
    ("tsunami", "INTEGER"),
    ("alert", "TEXT"),
    ("mmi", "REAL"),
    ("cdi", "REAL"),
    ("felt", "INTEGER"),
    ("sig", "INTEGER"),
    ("segmento", "TEXT"),
)


def segmento_de(depth_km):
    if depth_km is None:
        return None
    if depth_km < CORTE_PROFUNDIDAD_KM:
        return "corteza"
    return "profundo"


def _texto(valor):
    if valor is None:
        return None
    if isinstance(valor, str) and valor.strip() == "":
        return None
    return str(valor)


def _numero(valor, entero=False):
    if valor is None or valor == "":
        return None
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numero):
        return None
    if entero:
        return int(numero)
    return numero


def _time_utc(ms):
    ms = int(ms)
    segundos, resto = divmod(ms, 1000)
    momento = datetime.fromtimestamp(segundos, tz=timezone.utc).replace(
        microsecond=resto * 1000
    )
    return momento.strftime("%Y-%m-%d %H:%M:%S.%f")


def fila_de_feature(feature):
    """Una fila, o None si falta id, coordenada o magnitud."""
    if not isinstance(feature, dict):
        return None
    usgs_id = feature.get("id")
    if not usgs_id:
        return None
    props = feature.get("properties") or {}
    geometry = feature.get("geometry") or {}
    coords = geometry.get("coordinates")
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None
    lon = _numero(coords[0])
    lat = _numero(coords[1])
    mag = _numero(props.get("mag"))
    cuando = props.get("time")
    if lon is None or lat is None or mag is None or cuando is None:
        return None
    if len(coords) >= 3:
        depth_km = _numero(coords[2])
    else:
        depth_km = None
    return {
        "usgs_id": str(usgs_id),
        "time_utc": _time_utc(cuando),
        "lat": lat,
        "lon": lon,
        "mag": mag,
        "depth_km": depth_km,
        "mag_type": _texto(props.get("magType")),
        "event_type": _texto(props.get("type")),
        "place": _texto(props.get("place")),
        "status": _texto(props.get("status")),
        "tsunami": _numero(props.get("tsunami"), entero=True),
        "alert": _texto(props.get("alert")),
        "mmi": _numero(props.get("mmi")),
        "cdi": _numero(props.get("cdi")),
        "felt": _numero(props.get("felt"), entero=True),
        "sig": _numero(props.get("sig"), entero=True),
        "segmento": segmento_de(depth_km),
    }


def fila_de_csv(fila):
    """Una fila del catálogo desde una fila del CSV de FDSN (el del backcast),
    o None si falta id, coordenada, magnitud o tiempo. Lo que el CSV no trae
    (tsunami, alert, mmi, cdi, felt, sig) queda NULL: no se inventa."""
    def _de(clave):
        valor = fila.get(clave) if hasattr(fila, "get") else None
        if valor is None or (isinstance(valor, float) and math.isnan(valor)):
            return None
        return valor

    usgs_id = _texto(_de("id"))
    lat, lon, mag = _numero(_de("latitude")), _numero(_de("longitude")), _numero(_de("mag"))
    cuando = _de("time")
    if not usgs_id or lat is None or lon is None or mag is None or cuando is None:
        return None
    if isinstance(cuando, str):
        cuando = datetime.fromisoformat(cuando.replace("Z", "+00:00"))
    if getattr(cuando, "tzinfo", None) is not None:
        cuando = cuando.astimezone(timezone.utc).replace(tzinfo=None)
    depth_km = _numero(_de("depth"))
    return {
        "usgs_id": usgs_id,
        "time_utc": cuando.strftime("%Y-%m-%d %H:%M:%S.%f"),
        "lat": lat, "lon": lon, "mag": mag, "depth_km": depth_km,
        "mag_type": _texto(_de("magType")),
        "event_type": _texto(_de("type")),
        "place": _texto(_de("place")),
        "status": _texto(_de("status")),
        "tsunami": None, "alert": None, "mmi": None, "cdi": None,
        "felt": None, "sig": None,
        "segmento": segmento_de(depth_km),
    }


def _iso(momento):
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _partir(inicio, fin):
    if fin - inicio <= timedelta(milliseconds=1):
        raise RuntimeError("la ventana USGS no se puede partir mas")
    medio = inicio + (fin - inicio) / 2
    derecha = medio + timedelta(milliseconds=1)
    if derecha > fin:
        raise RuntimeError("la ventana USGS no se puede partir mas")
    return medio, derecha


def _params(inicio, fin, minmagnitude):
    return {
        "starttime": _iso(inicio),
        "endtime": _iso(fin),
        "minmagnitude": str(minmagnitude),
    }


def descargar_rango(inicio, fin, minmagnitude, pedir, limite=LIMITE_USGS):
    """Pide el conteo. Solo parte el tiempo si el conteo pasa de 20000.

    Un 429, un 500 o cualquier status distinto de 200 detiene la bajada.
    No se reintenta partiendo la ventana.
    """
    if fin <= inicio:
        raise ValueError("ventana vacia")
    base = _params(inicio, fin, minmagnitude)
    status, body = pedir("count", dict(base))
    if status != 200:
        raise RuntimeError(f"USGS count respondio {status}")
    total = int(str(body).strip() or "0")
    if total <= 0:
        return []
    if total > limite:
        medio, derecha = _partir(inicio, fin)
        return _unir(
            descargar_rango(inicio, medio, minmagnitude, pedir, limite)
            + descargar_rango(derecha, fin, minmagnitude, pedir, limite)
        )
    consulta = dict(base)
    consulta["format"] = "geojson"
    consulta["limit"] = str(limite)
    consulta["orderby"] = "time-asc"
    status, body = pedir("query", consulta)
    if status == 204 or not str(body).strip():
        return []
    if status != 200:
        raise RuntimeError(f"USGS query respondio {status}")
    features = json.loads(body).get("features") or []
    filas = []
    for feature in features:
        fila = fila_de_feature(feature)
        if fila is not None:
            filas.append(fila)
    return _unir(filas)


def descargar_anio(year, minmagnitude, pedir, limite=LIMITE_USGS):
    inicio = datetime(year, 1, 1, tzinfo=timezone.utc)
    fin = datetime(year, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    return descargar_rango(inicio, fin, minmagnitude, pedir, limite)


def _unir(filas):
    por_id = {}
    for fila in filas:
        por_id[fila["usgs_id"]] = fila
    return list(por_id.values())


def pedir_http(metodo, params, timeout=90):
    import requests

    url = f"https://earthquake.usgs.gov/fdsnws/event/1/{metodo}"
    respuesta = requests.get(url, params=params, timeout=timeout)
    return respuesta.status_code, respuesta.text


def asegurar_columnas(conn):
    tienen = {fila[1] for fila in conn.execute("PRAGMA table_info(tbl_eventos_sismicos_fuente)")}
    for nombre, tipo in COLUMNAS_NUEVAS:
        if nombre not in tienen:
            conn.execute(
                f"ALTER TABLE tbl_eventos_sismicos_fuente ADD COLUMN {nombre} {tipo}"
            )


def upsert_fila(conn, fila, id_nodo, topologia_version):
    conn.execute(
        """INSERT INTO tbl_eventos_sismicos_fuente
           (usgs_id, time_utc, lat, lon, mag, id_nodo, topologia_version,
            depth_km, mag_type, event_type, place, status, tsunami, alert,
            mmi, cdi, felt, sig, segmento)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(usgs_id) DO UPDATE SET
               time_utc=excluded.time_utc,
               lat=excluded.lat, lon=excluded.lon, mag=excluded.mag,
               id_nodo=excluded.id_nodo,
               topologia_version=excluded.topologia_version,
               depth_km=excluded.depth_km,
               mag_type=excluded.mag_type,
               event_type=excluded.event_type,
               place=excluded.place,
               status=excluded.status,
               tsunami=excluded.tsunami,
               alert=excluded.alert,
               mmi=excluded.mmi,
               cdi=excluded.cdi,
               felt=excluded.felt,
               sig=excluded.sig,
               segmento=excluded.segmento,
               updated_at=datetime('now')""",
        (
            fila["usgs_id"], fila["time_utc"], fila["lat"], fila["lon"], fila["mag"],
            id_nodo, topologia_version, fila["depth_km"], fila["mag_type"],
            fila["event_type"], fila["place"], fila["status"], fila["tsunami"],
            fila["alert"], fila["mmi"], fila["cdi"], fila["felt"], fila["sig"],
            fila["segmento"],
        ),
    )


# Para decidir que un id que USGS ya no publica fue sustituido por otro.
CERCA_PRELIMINAR = (60.0, 300.0, 1.5)   # segundos, km, magnitud
CERCA_SSN = (30.0, 200.0, 1.0)
GRACIA_HORAS = 24          # lo más nuevo puede seguir en revisión
TOLERANCIA_CONTEO = 0.01   # entre `count` y `query` puede entrar algún sismo


def _epoch(time_utc):
    return datetime.fromisoformat(str(time_utc)).replace(
        tzinfo=timezone.utc).timestamp()


def _oficial_cercano(t, lat, lon, mag, oficiales, tiempos, limites):
    """Id oficial más parecido dentro de los límites, o None."""
    seg, km, dmag = limites
    mejor = None
    for k in range(bisect.bisect_left(tiempos, t - seg),
                   bisect.bisect_right(tiempos, t + seg)):
        to, fila = oficiales[k]
        dist = _haversine_km(lat, lon, fila["lat"], fila["lon"])
        if dist >= km or (mag is not None and abs(mag - fila["mag"]) > dmag):
            continue
        parecido = abs(to - t) / seg + dist / km
        if mejor is None or parecido < mejor[0]:
            mejor = (parecido, fila["usgs_id"])
    return mejor[1] if mejor else None


def reconciliar_catalogo(db_path, dias=45, pedir=pedir_http, ahora=None):
    """Deja los últimos `dias` días como los publica hoy el USGS.

    El ciclo vivo guarda la primera versión de cada sismo. USGS la revisa
    después: cambia magnitudes, sustituye ids preliminares y retira avisos
    falsos (un «M7.0» del centro de tsunamis traía la fecha de otro día). Aquí
    se corrigen la fuente y `TBL_HISTORICO_SISMICO`, sin borrar filas: lo que ya
    no vale se marca en `duplicado_de` con el id oficial, o 'RETIRADO_USGS'.

    Baja primero y escribe después, en una sola transacción. Si la bajada falla
    o no cuadra con el conteo del servicio, lanza RuntimeError y no cambia nada.
    """
    from sentinel_omega.core import sismicidad
    from sentinel_omega.core.shared.geometria_uvg import nodo_mas_cercano
    from sentinel_omega.infrastructure.database.schema import conexion_de_lote
    from sentinel_omega.infrastructure.pipeline.topologia_cascada import (
        calcular_version_topologia,
    )

    fin = ahora or datetime.now(timezone.utc)
    inicio = fin - timedelta(days=dias)
    minmag = sismicidad.MAG_CHICO_MIN
    status, cuerpo = pedir("count", _params(inicio, fin, minmag))
    if status != 200:
        raise RuntimeError(f"USGS count respondio {status}")
    esperados = int(str(cuerpo).strip() or "0")
    filas = descargar_rango(inicio, fin, minmag, pedir)
    if not filas or abs(len(filas) - esperados) > max(
            2, esperados * TOLERANCIA_CONTEO):
        raise RuntimeError(
            f"USGS anuncia {esperados} sismos y bajaron {len(filas)}: "
            "no se cambia nada")

    publicados = {f["usgs_id"]: f for f in filas}
    oficiales = sorted(
        ((_epoch(f["time_utc"]), f) for f in filas
         if f["event_type"] in (None, "earthquake")), key=lambda x: x[0])
    tiempos = [t for t, _ in oficiales]
    t_ini = inicio.timestamp()
    t_corte = (fin - timedelta(hours=GRACIA_HORAS)).timestamp()
    stats = {"publicados": len(filas), "insertados": 0, "actualizados": 0,
             "viva_actualizados": 0, "marcados": 0, "retirados": 0,
             "desmarcados": 0, "bloques_refrescados": 0}
    bloques = set()

    def marca_de(usgs_id, t, lat, lon, mag):
        """(tocar, valor nuevo de duplicado_de) para un id no publicado."""
        ssn = sismicidad.red_de(usgs_id) == "ssnmx"
        if not t_ini <= t <= t_corte:
            return False, None
        oficial = _oficial_cercano(t, lat, lon, mag, oficiales, tiempos,
                                   CERCA_SSN if ssn else CERCA_PRELIMINAR)
        if oficial:
            return True, oficial
        # Un sismo del SSN sin pareja es un sismo que USGS no registra.
        return (False, None) if ssn else (True, "RETIRADO_USGS")

    conn = conexion_de_lote(db_path)
    try:
        asegurar_columnas(conn)
        sismicidad.asegurar_columnas(conn)
        conn.commit()
        version = calcular_version_topologia()
        # Con holgura: la hora de un sismo revisado pudo salirse del periodo.
        desde = (inicio - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        locales = {r[0]: r[1:] for r in conn.execute(
            "SELECT usgs_id, time_utc, lat, lon, mag, id_nodo, duplicado_de, "
            "depth_km, mag_type, event_type, place, status, sig "
            "FROM tbl_eventos_sismicos_fuente WHERE time_utc >= ?", (desde,))}

        for uid, f in publicados.items():
            local = locales.get(uid)
            if local is None and (f["event_type"] not in (None, "earthquake")
                                  or f["mag"] < minmag):
                continue
            nodo = int(nodo_mas_cercano(f["lat"], f["lon"])["id"])
            if local is not None:
                if local[5] is not None:
                    conn.execute("UPDATE tbl_eventos_sismicos_fuente SET "
                                 "duplicado_de = NULL WHERE usgs_id = ?", (uid,))
                    stats["desmarcados"] += 1
                elif local[:5] + local[6:] == (
                        f["time_utc"], f["lat"], f["lon"], f["mag"], nodo,
                        f["depth_km"], f["mag_type"], f["event_type"],
                        f["place"], f["status"], f["sig"]):
                    continue
                bloques.add((local[0][:13] + ":00", local[4]))
            upsert_fila(conn, f, nodo, version)
            stats["actualizados" if local is not None else "insertados"] += 1
            bloques.add((f["time_utc"][:13] + ":00", nodo))

        for uid, (cuando, lat, lon, mag, nodo, marca, *_r) in locales.items():
            if uid in publicados or marca is not None:
                continue
            tocar, valor = marca_de(uid, _epoch(cuando), lat, lon, mag)
            if tocar:
                conn.execute("UPDATE tbl_eventos_sismicos_fuente SET "
                             "duplicado_de = ? WHERE usgs_id = ?", (valor, uid))
                stats["retirados" if valor == "RETIRADO_USGS" else "marcados"] += 1
                bloques.add((cuando[:13] + ":00", nodo))

        for uid, t, lat, lon, mag, marca in conn.execute(
                "SELECT event_id, timestamp, lat, lon, magnitude, duplicado_de "
                "FROM TBL_HISTORICO_SISMICO WHERE timestamp >= ?",
                (t_ini - 86400,)).fetchall():
            f = publicados.get(uid)
            if f is not None:
                stats["viva_actualizados"] += conn.execute(
                    "UPDATE TBL_HISTORICO_SISMICO SET timestamp=?1, lat=?2, "
                    "lon=?3, magnitude=?4, depth_km=COALESCE(?5, depth_km), "
                    "mag_type=COALESCE(?6, mag_type), "
                    "region=COALESCE(?7, region), duplicado_de=NULL "
                    "WHERE event_id=?8 AND (ABS(timestamp-?1)>0.01 OR lat<>?2 "
                    "OR lon<>?3 OR magnitude<>?4 "
                    "OR depth_km IS NOT COALESCE(?5, depth_km) "
                    "OR mag_type IS NOT COALESCE(?6, mag_type) "
                    "OR region IS NOT COALESCE(?7, region) "
                    "OR duplicado_de IS NOT NULL)",
                    (_epoch(f["time_utc"]), f["lat"], f["lon"], f["mag"],
                     f["depth_km"], f["mag_type"], f["place"], uid)).rowcount
            elif marca is None:
                tocar, valor = marca_de(uid, float(t), lat, lon, mag)
                if tocar:
                    conn.execute("UPDATE TBL_HISTORICO_SISMICO SET "
                                 "duplicado_de = ? WHERE event_id = ?",
                                 (valor, uid))

        for blk, nodo in sorted(bloques):
            sismicidad.refrescar_bloque(conn, blk, nodo)
        stats["bloques_refrescados"] = len(bloques)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats


def main(argv=None):
    import argparse

    ap = argparse.ArgumentParser(description="Catálogo del USGS")
    ap.add_argument("--reconciliar", action="store_true", required=True,
                    help="corrige los últimos días con lo que publica hoy USGS")
    ap.add_argument("--dias", type=int, default=45)
    ap.add_argument("--db", required=True)
    args = ap.parse_args(argv)
    print(json.dumps(reconciliar_catalogo(args.db, dias=args.dias),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
