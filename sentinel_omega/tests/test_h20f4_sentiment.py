"""H20-F4 — el launcher pasa sentiment_coupling en insert_delta_cross.

Defecto: launcher.py:1015-1027 pasa 11 kwargs sin sentiment_coupling, así que
el repo aplica el default 0.0. El otro escritor (data_pipeline.py:997) lo
escribe como |FGI-50|/50 (0.74-0.78 en vivo). D-ITEM5-1: 25 filas 0.0 vs 36
filas 0.74-0.78, alternando por hora (INSERT OR REPLACE).

El test llama a _log_cycle_summary con un runner falso cuyo delta_cache trae
cross_coupling + fear_greed, y un repo falso que captura los kwargs de
insert_delta_cross. Sin risk y sin datos alfa2, los demás bloques se saltan.
"""

from sentinel_omega import launcher


class FakeRepo:
    def __init__(self):
        self.delta_cross_kwargs = None

    def insert_delta_cross(self, **kwargs):
        self.delta_cross_kwargs = kwargs


class FakePipeline:
    def __init__(self, delta):
        self._cache = {"delta": delta}


class FakeRunner:
    def __init__(self, delta):
        self.pipeline = FakePipeline(delta)
        self._last_alfa2_data = None


class FakeStatus:
    last_precursor_risk = None


def _run(fear_greed):
    delta = {
        "cross_coupling": 0.2278,
        "geo_coupling": 0.1,
        "schumann_coupling": 0.2,
        "delta_composite_score": 0.5,
        "delta_regime_label": "NEUTRAL",
        "delta_confidence": 0.9,
        "delta_data_completeness": 1.0,
        "fear_greed": fear_greed,
    }
    repo = FakeRepo()
    launcher._log_cycle_summary(FakeStatus(), {}, repo, None, FakeRunner(delta))
    return repo.delta_cross_kwargs


def test_h20f4_sentiment_fgi_11():
    # FGI=11 -> |11-50|/50 = 0.78, el valor que escribe el otro escritor.
    kwargs = _run(11)
    assert kwargs is not None, "insert_delta_cross no se llamó"
    assert kwargs.get("sentiment_coupling") == 0.78


def test_h20f4_sentiment_fgi_50():
    # FGI=50 -> 0.0 (frontera: miedo neutro).
    kwargs = _run(50)
    assert kwargs is not None
    assert kwargs.get("sentiment_coupling") == 0.0


def test_h20f4_sentiment_sin_fgi():
    # Sin FGI -> NULL (no 0.0 inventado): el kwarg va presente y en None.
    kwargs = _run(None)
    assert kwargs is not None
    assert "sentiment_coupling" in kwargs
    assert kwargs["sentiment_coupling"] is None
