"""M4-M09: beta2 no debe tronar cuando la ingesta trae ``None`` explícito
(``data.get(k, [])`` devuelve None si la clave existe con None)."""
from sentinel_omega.layers.geodynamic.beta2.agent import Beta2Agent


def test_ingest_y_analyze_con_none_explicito():
    a = Beta2Agent()
    a.ingest({"atmospheric_readings": None, "global_node_scan": None})
    a.analyze()  # no debe lanzar


def test_lectura_none_dentro_de_la_lista():
    a = Beta2Agent()
    a.ingest({"atmospheric_readings": [None, {"visibility_m": 100}], "global_node_scan": []})
    a.analyze()


def test_nodo_none_en_el_barrido():
    a = Beta2Agent()
    a.ingest({"global_node_scan": [None, {"tipo": "VOLCAN", "node": "x", "so2": 1.0}]})
    a.analyze()
