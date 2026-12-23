"""Tests de la tarjeta-imagen D-7 del digesto (GO Capitán 2026-12-05 ~13:25).

Opción (a) EXTENDER (`_load_snapshot` con las 4 paredes + ciclo) y enganche
en `flush_digest` (foto DESPUÉS del texto, solo si el texto salió, nunca
dry_run; el fallo de la foto nunca cambia `rec.sent` ni dispara reintento).
Sin red: `send_photo` y `build_tarjeta` se sustituyen por dobles; los PNG
van a `tmp_path` vía `SENTINEL_TARJETA_DIR`, nunca al repo.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sentinel_omega.infrastructure.messaging.consenso_vigilante import (
    ConsensoVigilante,
    DispatchRecord,
    reset_vigilante,
)

SNAP = {
    "fantasma": 13.268,
    "nivel": "MODERATE",
    "muro_n": 2,
    "muro_breach": False,
    "loop_alive": True,
    "telemetry": {"bz_nT": 1.5, "kp": 3.0, "schumann_activity": 0.5},
    "precursores": [],
    "ciclo_age_min": 42.0,
}


@pytest.fixture(autouse=True)
def _aislado(monkeypatch, tmp_path):
    monkeypatch.setenv("TG_DIGEST_STATE", str(tmp_path / "estado_digesto.json"))
    monkeypatch.setenv("SENTINEL_TARJETA_DIR", str(tmp_path / "tarjetas"))
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.delenv("TELEGRAM_WEBAPP_URL", raising=False)
    reset_vigilante()
    yield
    reset_vigilante()


def _db_con_muro(tmp_path, paredes, ciclo_ids, nombre="vivo.db"):
    """DB de pruebas con TBL_MURO_EVENTOS (4 paredes) + TBL_CICLOS."""
    db = tmp_path / nombre
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE TBL_MURO_EVENTOS (timestamp REAL, walls_active INTEGER,"
        " muro_breach INTEGER, risk_label TEXT, wall_geofisico INTEGER,"
        " wall_solar INTEGER, wall_oceanico INTEGER, wall_atmosferico INTEGER)"
    )
    conn.execute(
        "INSERT INTO TBL_MURO_EVENTOS VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (1796499600.0, 2, 0, "MODERATE", *paredes),
    )
    conn.execute("CREATE TABLE TBL_CICLOS (id INTEGER, timestamp REAL)")
    for i in ciclo_ids:
        conn.execute("INSERT INTO TBL_CICLOS VALUES (?, ?)", (i, 1796499600.0))
    from sentinel_omega.infrastructure.etl import muro   # capa ETL (2026-12-22)
    muro.asegurar(conn)
    conn.commit()
    conn.close()
    return db


def _rec(ts, sent=True):
    return DispatchRecord(
        kind="digest",
        alert_type="DIGESTO_HORARIO",
        html="",
        subject="[SENTINEL] REPORTE HORARIO",
        ts=ts,
        dry_run=False,
        sent=sent,
    )


# ─── _load_snapshot: paredes + ciclo ─────────────────────────────────────────

def test_load_snapshot_trae_paredes_y_ciclo(tmp_path):
    db = _db_con_muro(tmp_path, (1, 0, 1, 0), [30190, 30201, 30202])
    v = ConsensoVigilante(dry_run=True, db_path=str(db))
    snap = v._load_snapshot()
    assert snap["muro_paredes"] == {
        "Geofísico": True,
        "Solar": False,
        "Oceánico": True,
        "Atmosférico": False,
    }
    assert snap["ciclo"] == 30202
    assert snap["muro_n"] == 2
    assert snap["muro_breach"] is False


def test_load_snapshot_sin_tabla_muro_da_sin_dato(tmp_path):
    """Fallback a TBL_CICLOS (sin columnas por pared): muro_paredes es None,
    no un dict de falsos; el ciclo sí se lee."""
    db = tmp_path / "viejo.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE TBL_CICLOS (id INTEGER, timestamp REAL,"
        " muro_walls_active INTEGER, muro_breach INTEGER)"
    )
    conn.execute("INSERT INTO TBL_CICLOS VALUES (30202, 1796499600.0, 2, 0)")
    conn.commit()
    conn.close()
    v = ConsensoVigilante(dry_run=True, db_path=str(db))
    snap = v._load_snapshot()
    assert snap["muro_paredes"] is None
    assert snap["muro_n"] == 2
    assert snap["ciclo"] == 30202


def test_load_snapshot_pared_null_es_sin_dato_no_inactivo(tmp_path):
    """NULL por pared = sin dato (regla 7: faltante = NULL, nunca un 0
    plausible). Solo esa pared queda en None; las demás se leen."""
    db = _db_con_muro(tmp_path, (1, None, 0, 1), [30202])
    v = ConsensoVigilante(dry_run=True, db_path=str(db))
    snap = v._load_snapshot()
    assert snap["muro_paredes"] == {
        "Geofísico": True,
        "Solar": None,
        "Oceánico": False,
        "Atmosférico": True,
    }


def test_load_snapshot_sin_ciclos_da_ciclo_none(tmp_path):
    db = _db_con_muro(tmp_path, (1, 1, 1, 1), [])
    v = ConsensoVigilante(dry_run=True, db_path=str(db))
    snap = v._load_snapshot()
    assert snap["ciclo"] is None
    assert snap["muro_paredes"]["Geofísico"] is True


# ─── _build_digest: el significado llega a la tarjeta ───────────────────────

def test_build_digest_expone_significado_corto():
    v = ConsensoVigilante(dry_run=True)
    snap = dict(SNAP)
    v._build_digest(snap, [], tormenta=None)
    assert snap["significado"] == "actividad elevada"
    assert "vigilar" not in snap["significado"]  # forma corta, no la larga


def test_build_digest_significado_sigue_al_nivel():
    v = ConsensoVigilante(dry_run=True)
    snap = dict(SNAP, fantasma=95.0, nivel="HIGH")
    v._build_digest(snap, [], tormenta=None)
    assert snap["significado"] == "estrés alto"
    snap = dict(SNAP, fantasma=1.5, nivel="LOW")
    v._build_digest(snap, [], tormenta=None)
    assert snap["significado"] == "calma relativa"


def test_build_digest_sin_fantasma_significado_none():
    v = ConsensoVigilante(dry_run=True)
    snap = dict(SNAP, fantasma=None)
    v._build_digest(snap, [], tormenta=None)
    assert snap["significado"] is None


# ─── el enganche: foto tras el texto ─────────────────────────────────────────

def _dobles(monkeypatch, tmp_path):
    """build_tarjeta y send_photo sustituidos; devuelven lo que vieron."""
    visto = {}

    def fake_build(snap, out_path):
        visto["snap"] = dict(snap)
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(b"PNG_FAKE")
        visto["png"] = out_path
        return out_path

    def fake_send(path, caption=""):
        visto["send_path"] = path
        visto["caption"] = caption
        return True

    monkeypatch.setattr(
        "sentinel_omega.infrastructure.messaging.construir_tarjeta_digesto_viva.build_tarjeta",
        fake_build,
    )
    monkeypatch.setattr(
        "sentinel_omega.infrastructure.api.telegram.send_photo", fake_send
    )
    return visto


def test_enganche_genera_png_y_envia_con_caption_corto(monkeypatch, tmp_path):
    v = ConsensoVigilante(dry_run=False)
    visto = _dobles(monkeypatch, tmp_path)
    ts = datetime(2026, 12, 5, 19, 46, tzinfo=timezone.utc).timestamp()
    snap = dict(SNAP, ciclo=30202, significado="actividad elevada")
    rec = _rec(ts, sent=True)
    assert v._enviar_tarjeta_digesto(snap, rec, tormenta=None) is True
    assert visto["png"].endswith("tarjeta-digesto-2026-12-05-13-46.png")
    assert Path(visto["png"]).exists()
    assert visto["send_path"] == visto["png"]
    assert visto["caption"] == (
        "SENTINEL OMEGA — REPORTE HORARIO · 2026-12-05 13:46 CST · ciclo 30202"
    )
    assert len(visto["caption"]) < 1000
    # la tarjeta recibió el mismo snapshot + contexto (cero acceso a la DB)
    assert visto["snap"]["significado"] == "actividad elevada"
    assert visto["snap"]["muro_n"] == 2
    assert visto["snap"]["fecha_hora"] == "2026-12-05 13:46 CST"
    assert visto["snap"]["ciclo"] == 30202
    assert visto["snap"]["tormenta"] is False


def test_enganche_con_tormenta_y_sin_ciclo(monkeypatch, tmp_path):
    v = ConsensoVigilante(dry_run=False)
    visto = _dobles(monkeypatch, tmp_path)
    ts = datetime(2026, 12, 5, 19, 46, tzinfo=timezone.utc).timestamp()
    snap = dict(SNAP, ciclo=None, significado="estrés alto")
    rec = _rec(ts, sent=True)
    assert v._enviar_tarjeta_digesto(
        snap, rec, tormenta={"activa": True, "kp_max": 6.2}
    ) is True
    assert visto["caption"].endswith("· TORMENTA")
    assert "ciclo" not in visto["caption"]
    assert visto["snap"]["tormenta"] is True


def test_enganche_fallo_generacion_no_toca_rec_sent(monkeypatch, tmp_path):
    v = ConsensoVigilante(dry_run=False)
    monkeypatch.setattr(
        "sentinel_omega.infrastructure.messaging.construir_tarjeta_digesto_viva.build_tarjeta",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("matplotlib roto")),
    )
    rec = _rec(1796499600.0, sent=True)
    assert v._enviar_tarjeta_digesto(dict(SNAP), rec, tormenta=None) is False
    assert rec.sent is True  # el fallo de la foto nunca cambia rec.sent


def test_enganche_fallo_envio_no_toca_rec_sent(monkeypatch, tmp_path):
    v = ConsensoVigilante(dry_run=False)
    visto = _dobles(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "sentinel_omega.infrastructure.api.telegram.send_photo",
        lambda *a, **k: False,
    )
    rec = _rec(1796499600.0, sent=True)
    assert v._enviar_tarjeta_digesto(dict(SNAP), rec, tormenta=None) is False
    assert rec.sent is True
    assert "send_path" not in visto or visto.get("send_path") is None


# ─── cableado en flush_digest ───────────────────────────────────────────────

def test_flush_digest_dry_run_no_llama_al_enganche(monkeypatch):
    v = ConsensoVigilante(dry_run=True)
    llamadas = []
    monkeypatch.setattr(
        ConsensoVigilante,
        "_enviar_tarjeta_digesto",
        lambda *a, **k: llamadas.append(1) or True,
    )
    rec = v.flush_digest(force=True, snapshot=dict(SNAP))
    assert rec.sent is True
    assert llamadas == []


def test_la_tarjeta_no_sale_si_no_se_pide(monkeypatch):
    """Repetía el texto y doblaba las notificaciones (2026-12-15)."""
    v = ConsensoVigilante(dry_run=False)
    llamadas = []
    monkeypatch.setattr(ConsensoVigilante, "_send", lambda *a, **k: True)
    monkeypatch.setattr(ConsensoVigilante, "_enviar_tarjeta_digesto",
                        lambda *a, **k: llamadas.append(1) or True)
    assert v.flush_digest(force=True, snapshot=dict(SNAP)).sent is True
    assert llamadas == []


def test_flush_digest_no_dry_run_si_llama_al_enganche(monkeypatch):
    monkeypatch.setenv("TG_TARJETA_HORARIA", "1")
    v = ConsensoVigilante(dry_run=False)
    llamadas = []
    monkeypatch.setattr(ConsensoVigilante, "_send", lambda *a, **k: True)
    monkeypatch.setattr(
        ConsensoVigilante,
        "_enviar_tarjeta_digesto",
        lambda *a, **k: llamadas.append(1) or True,
    )
    rec = v.flush_digest(force=True, snapshot=dict(SNAP))
    assert rec.sent is True
    assert len(llamadas) == 1


def test_flush_digest_texto_fallido_no_llama_al_enganche(monkeypatch):
    v = ConsensoVigilante(dry_run=False)
    llamadas = []
    monkeypatch.setattr(ConsensoVigilante, "_send", lambda *a, **k: False)
    monkeypatch.setattr(
        ConsensoVigilante,
        "_enviar_tarjeta_digesto",
        lambda *a, **k: llamadas.append(1) or True,
    )
    rec = v.flush_digest(force=True, snapshot=dict(SNAP))
    assert rec.sent is False
    assert llamadas == []
"""Tests de regresión F-DIG-5 (se añaden a test_tarjeta_digesto.py).

F-DIG-5: _tormenta_activa() devuelve un DICT {"activa": bool, ...}; el enganche
y el generador usaban la verdad del dict (un dict no vacío siempre es True),
así que la tarjeta del digesto 13:51 salió con "· TORMENTA" sin tormenta
(Kp máx 2.0 < 5). La corrección lee .get("activa") en los tres sitios.
"""


def test_enganche_tormenta_dict_inactiva_sin_etiqueta(monkeypatch, tmp_path):
    """F-DIG-5 (enganche): dict {"activa": False} -> sin "· TORMENTA"."""
    from datetime import datetime, timezone

    v = ConsensoVigilante(dry_run=False)
    visto = _dobles(monkeypatch, tmp_path)
    ts = datetime(2026, 12, 5, 19, 51, tzinfo=timezone.utc).timestamp()
    snap = dict(SNAP, ciclo=30210, significado="actividad elevada")
    rec = _rec(ts, sent=True)
    # El caso exacto de las 13:51: Kp máx 2.0 en la ventana 3h, umbral 5.0.
    assert v._enviar_tarjeta_digesto(
        snap, rec, tormenta={"activa": False, "kp_max": 2.0, "kp_min_umbral": 5.0}
    ) is True
    assert visto["snap"]["tormenta"] is False
    assert "TORMENTA" not in visto["caption"]
    assert visto["caption"].endswith("ciclo 30210")


def test_generador_tormenta_dict_inactiva_sin_etiqueta(monkeypatch, tmp_path):
    """F-DIG-5 (generador): dict {"activa": False} -> el subtítulo no lleva TORMENTA."""
    import matplotlib.figure

    from sentinel_omega.infrastructure.messaging.construir_tarjeta_digesto_viva import (
        build_tarjeta,
    )

    figuras = []
    monkeypatch.setattr(
        matplotlib.figure.Figure, "savefig",
        lambda self, *a, **k: figuras.append(self),
    )
    snap = dict(
        SNAP, ciclo=30210, significado="actividad elevada",
        fecha_hora="2026-12-05 13:51 CST",
        tormenta={"activa": False, "kp_max": 2.0, "kp_min_umbral": 5.0},
    )
    out = build_tarjeta(snap, str(tmp_path / "t.png"))
    assert len(figuras) == 1
    textos = [t.get_text() for t in figuras[0].axes[0].texts]
    assert not any("TORMENTA" in t for t in textos), textos
    assert any(t.startswith("REPORTE HORARIO") for t in textos)


def test_generador_tormenta_dict_activa_con_etiqueta(monkeypatch, tmp_path):
    """F-DIG-5 (generador, control positivo): dict {"activa": True} -> sí lleva TORMENTA."""
    import matplotlib.figure

    from sentinel_omega.infrastructure.messaging.construir_tarjeta_digesto_viva import (
        build_tarjeta,
    )

    figuras = []
    monkeypatch.setattr(
        matplotlib.figure.Figure, "savefig",
        lambda self, *a, **k: figuras.append(self),
    )
    snap = dict(
        SNAP, ciclo=30210, significado="estrés alto",
        fecha_hora="2026-12-05 13:51 CST",
        tormenta={"activa": True, "kp_max": 6.2, "kp_min_umbral": 5.0},
    )
    build_tarjeta(snap, str(tmp_path / "t.png"))
    assert len(figuras) == 1
    textos = [t.get_text() for t in figuras[0].axes[0].texts]
    assert any("TORMENTA" in t for t in textos), textos
