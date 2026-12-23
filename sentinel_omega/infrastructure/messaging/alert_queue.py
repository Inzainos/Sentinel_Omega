"""
Alert Queue System — Centralized Telegram via Consensus Bot.

Sentinel Omega writes alerts to a shared JSON queue file.
Consensus Bot polls the queue and sends via its Telegram connection.

Architecture:
- Sentinel Omega (launcher/orchestrator) → writes to alert_queue.json
- Consensus Bot (telegram_bot.py) → reads queue, sends to Telegram
- Single bot token, single chat_id, centralized messaging
"""

from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from dataclasses import dataclass, asdict, field, fields
from enum import Enum
import threading

try:
    import fcntl
except ImportError:  # pragma: no cover - fcntl es POSIX; aqui siempre esta
    fcntl = None

logger = logging.getLogger(__name__)


# Tope de reintentos por aviso. Un aviso que Telegram rechaza siempre (HTML
# invalido, mensaje demasiado largo, un chat que bloqueo al bot) se reinsertaba
# al frente de la cola cada 5 s para siempre, y la cola es FIFO: tapaba todo lo
# que venia detras hasta que alguien reiniciaba el proceso.
MAX_INTENTOS = 5

# Cuanto se espera el candado de archivo antes de seguir sin el. Las operaciones
# duran ~1 ms y el nucleo suelta el candado si el proceso muere, asi que agotar
# esto significa que algo esta parado de verdad.
ESPERA_CANDADO_S = 5.0


class AlertPriority(Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    HEARTBEAT = "heartbeat"
    SYSTEM = "system"


@dataclass
class Alert:
    id: str
    timestamp: float
    priority: str
    title: str
    message: str
    parse_mode: str = "HTML"
    source: str = "sentinel"
    metadata: Dict[str, Any] = field(default_factory=dict)
    # Campos nuevos con default: los avisos ya escritos en la cola se leen
    # igual (migracion hacia delante, nada que convertir).
    attempts: int = 0
    # Chats que faltan por entregar. None = todos los configurados. Se llena
    # cuando una entrega sale a medias, para no repetirle el aviso a quien ya
    # lo recibio.
    pending_chats: Optional[List[str]] = None

    def __post_init__(self):
        if self.metadata is None:
            self.metadata = {}


def _a_dict(alert: Alert) -> Dict[str, Any]:
    """asdict() omitiendo los campos nuevos cuando no dicen nada.

    El bot y el Sentinel comparten este archivo pero son procesos distintos y
    cargan el modulo AL ARRANCAR. Mientras un bot viejo siga en memoria, un
    aviso encolado por un Sentinel recien arrancado con claves que ese bot no
    conoce reventaba su `Alert(**data)` --- y revienta DESPUES de haberlo
    sacado de la cola, o sea que el aviso se pierde. Un aviso recien encolado
    se escribe con el esquema de siempre; las claves nuevas solo aparecen en
    los reintentos, que unicamente escribe el codigo nuevo.
    """
    data = asdict(alert)
    if not data.get("attempts"):
        data.pop("attempts", None)
    if data.get("pending_chats") is None:
        data.pop("pending_chats", None)
    return data


class AlertQueue:
    """Cola de avisos en un archivo JSON, compartida por el bot y el Sentinel.

    Los dos son procesos distintos: el Sentinel importa este modulo por ruta
    absoluta y encola; el bot saca y envia. Cada operacion es leer el archivo,
    cambiarlo y escribirlo, asi que el `RLock` de hilos no basta --- entre
    procesos no significa nada. Por eso toda operacion pasa por `_exclusivo()`,
    que ademas toma un `flock` del archivo `.lock`: sin el, un `push()` cruzado
    con un `pop_batch()` podia duplicar o perder un aviso (medido: ~0,05 % por
    encolado al ritmo de uno cada 15 min, o sea uno cada ~3 semanas).

    Las escrituras siguen siendo temp+replace, asi que ningun lector ve un
    archivo a medias aunque el candado no se pueda tomar.
    """

    def __init__(self, queue_path: Optional[str] = None):
        if queue_path is None:
            # La MISMA que lee el despachador (sentinel_omega/data). Hasta el
            # 2026-12-15 el default era messaging/data/, que nadie lee: lo que
            # encolaban las rutinas y el watchdog, cuyas unidades no definen
            # SENTINEL_DATA_DIR, se perdía dándose por enviado.
            base = Path(__file__).resolve().parents[2]
            queue_path = str(base / "data" / "alert_queue.json")
        self.queue_path = Path(queue_path)
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        self.stats_path = self.queue_path.with_name("alert_queue_stats.json")
        # Lo sacado de la cola y todavia sin confirmar vive aqui, no solo en
        # memoria del proceso que lo envia. Ver pop_batch().
        self.inflight_path = self.queue_path.with_name("alert_queue_inflight.json")
        # Lo que agoto MAX_INTENTOS: se guarda en vez de borrarse.
        self.dead_path = self.queue_path.with_name("alert_queue_dead.json")
        self.lock_path = self.queue_path.with_name(self.queue_path.name + ".lock")
        self._lock = threading.RLock()
        # Un unico descriptor por instancia: con `flock`, dos descriptores del
        # mismo proceso se bloquean entre si, y eso convertiria una llamada
        # anidada en un cuelgue.
        self._candado_fd = self._abrir_candado()
        self._profundidad = 0
        self._ensure_queue_exists()
        self._stats = self._load_stats()

    def _abrir_candado(self) -> Optional[int]:
        if fcntl is None:
            logger.warning(
                "Cola: sin fcntl en esta plataforma; no hay exclusión entre procesos"
            )
            return None
        try:
            return os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as exc:
            logger.warning(
                "Cola: no se pudo abrir %s (%s); no hay exclusión entre procesos",
                self.lock_path.name,
                type(exc).__name__,
            )
            return None

    def _tomar_candado(self) -> bool:
        """Toma el flock esperando como mucho ESPERA_CANDADO_S. False si no pudo."""
        limite = time.monotonic() + ESPERA_CANDADO_S
        while True:
            try:
                fcntl.flock(self._candado_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.monotonic() >= limite:
                    # Seguir sin candado es volver al comportamiento de antes,
                    # que funcionaba; callarlo seria el problema. El nucleo
                    # suelta el candado solo si el proceso muere, asi que llegar
                    # aqui significa que otro proceso esta parado de verdad.
                    logger.error(
                        "Cola: el candado %s sigue tomado tras %.0f s; sigo SIN "
                        "exclusión (un aviso podría duplicarse o perderse)",
                        self.lock_path.name,
                        ESPERA_CANDADO_S,
                    )
                    return False
                time.sleep(0.01)

    @contextmanager
    def _exclusivo(self) -> Iterator[None]:
        """Exclusión entre hilos (RLock) y entre procesos (flock), reentrante.

        Reentrante a proposito: `requeue()` llama a `_quitar_de_vuelo()` y a
        `_sumar_stat()`, que tambien lo usan. Solo el nivel exterior toma y
        suelta el flock.
        """
        with self._lock:
            tomado = False
            if self._profundidad == 0 and self._candado_fd is not None:
                tomado = self._tomar_candado()
            self._profundidad += 1
            try:
                yield
            finally:
                self._profundidad -= 1
                if tomado:
                    try:
                        fcntl.flock(self._candado_fd, fcntl.LOCK_UN)
                    except OSError:  # pragma: no cover - el fd sigue siendo valido
                        pass

    def _ensure_queue_exists(self):
        if not self.queue_path.exists():
            self._atomic_write(self.queue_path, "[]")

    def _default_stats(self) -> Dict[str, Any]:
        return {
            "total_enqueued": 0,
            "total_sent": 0,
            "total_failed": 0,
            "total_dead": 0,
            "last_alert": None,
        }

    def _load_stats(self) -> Dict[str, Any]:
        with self._lock:
            if not self.stats_path.exists():
                return self._default_stats()
            try:
                data = json.loads(self.stats_path.read_text(encoding="utf-8") or "{}")
                stats = self._default_stats()
                stats.update({k: data.get(k, stats[k]) for k in stats})
                return stats
            except Exception as exc:
                logger.warning("Cola: contadores ilegibles (%s); empiezan en cero",
                               type(exc).__name__)
                return self._default_stats()

    def _save_stats(self):
        with self._lock:
            self._atomic_write(
                self.stats_path,
                json.dumps(self._stats, ensure_ascii=False, indent=2),
            )

    @staticmethod
    def _atomic_write(path: Path, content: str):
        # El temporal lleva el PID: con un nombre fijo, dos procesos escribiendo
        # el mismo archivo usan el MISMO temporal, el segundo se lo lleva con su
        # os.replace y el primero muere con FileNotFoundError. El candado lo
        # evita; esto deja que, si el candado no se pudo tomar, lo peor sea un
        # incremento perdido y no una excepcion en la ruta del Sentinel.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(content, encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def _read_json(self, path: Path) -> List[Dict]:
        with self._lock:
            # Un error de lectura se propaga: devolver [] haría que el siguiente
            # push() reescribiera el archivo y borrara los avisos en espera.
            try:
                content = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return []
            except UnicodeDecodeError as exc:
                return self._apartar_ilegible(path, exc)
            if not content.strip():
                return []
            try:
                datos = json.loads(content)
            except ValueError as exc:
                return self._apartar_ilegible(path, exc)
            if not isinstance(datos, list):
                return self._apartar_ilegible(path, TypeError("no es una lista"))
            return datos

    def _apartar_ilegible(self, path: Path, exc: Exception) -> List[Dict]:
        """Guarda aparte un archivo ilegible para no perder lo que traía."""
        aparte = path.with_name(f"{path.name}.ilegible-{time.time_ns()}")
        os.replace(path, aparte)
        logger.error(
            "Cola: %s ilegible (%s); se guardó como %s y se sigue con la lista "
            "vacía. Puede traer avisos sin enviar.",
            path.name, type(exc).__name__, aparte.name,
        )
        return []

    def _write_json(self, path: Path, alerts: List[Dict]):
        with self._lock:
            self._atomic_write(path, json.dumps(alerts, ensure_ascii=False, indent=2))

    def _read_all(self) -> List[Dict]:
        return self._read_json(self.queue_path)

    def _write_all(self, alerts: List[Dict]):
        self._write_json(self.queue_path, alerts)

    @staticmethod
    def _hidratar(data: Dict) -> Alert:
        """Dict -> Alert ignorando claves que Alert no conoce.

        Un campo de mas en el archivo tiraba `Alert(**data)` con TypeError, y
        con el la vuelta entera del poller.
        """
        conocidos = {f.name for f in fields(Alert)}
        limpio = {k: v for k, v in data.items() if k in conocidos}
        if limpio.get("metadata") is None:
            limpio["metadata"] = {}
        return Alert(**limpio)

    def _quitar_de_vuelo(self, alert_id: str) -> None:
        with self._exclusivo():
            en_vuelo = self._read_json(self.inflight_path)
            quedan = [a for a in en_vuelo if a.get("id") != alert_id]
            if len(quedan) != len(en_vuelo):
                self._write_json(self.inflight_path, quedan)

    def _resumen(self, alert: Alert) -> Dict[str, Any]:
        return {
            "type": alert.source,
            "priority": alert.priority,
            "timestamp": alert.timestamp,
            "title": alert.title,
            "id": alert.id,
        }

    def _sumar_stat(self, clave: str, last_alert: Optional[Dict] = None) -> None:
        """Suma 1 a un contador RELEYENDO el archivo dentro del lock.

        El bot y el Sentinel son procesos distintos, cada uno con su copia de
        `_stats` en memoria, y `_save_stats()` escribe el dict completo: cada
        escritura de uno revertia los contadores que habia sumado el otro. Por
        eso el archivo marcaba 2163 enviados contra 92 encolados (y no era que
        `total_enqueued` se hubiera añadido despues: las dos claves nacieron en
        el mismo commit, f4abb65).

        Releer antes de sumar no es exclusion entre procesos --- dos
        incrementos simultaneos siguen pudiendo quedar en uno --- pero quita el
        retroceso sistematico, que es lo que hacia los numeros inservibles.
        """
        with self._exclusivo():
            self._stats = self._load_stats()
            self._stats[clave] = int(self._stats.get(clave, 0)) + 1
            if last_alert is not None:
                self._stats["last_alert"] = last_alert
            self._save_stats()

    def push(self, alert: Alert) -> str:
        """Add alert to queue. Returns alert ID."""
        with self._exclusivo():
            alerts = self._read_all()
            alerts.append(_a_dict(alert))
            self._write_all(alerts)
            self._sumar_stat("total_enqueued", self._resumen(alert))
        return alert.id

    def pop_batch(self, max_count: int = 10) -> List[Alert]:
        """Saca hasta max_count avisos (FIFO) y los deja marcados EN VUELO.

        El aviso sale del archivo de la cola antes de que el envio ocurra. Sin
        la marca de en vuelo, entre ese borrado y el envio el aviso no existia
        en ningun archivo: si el proceso moria ahi --- y aqui los reinicios de
        Windows cortan procesos a mitad, paso el 25-sep 13:16 con una tarea del
        concilio --- se perdia sin dejar rastro.

        Quien reciba los avisos debe cerrar cada uno con mark_sent() o
        devolverlo con requeue(). Lo que quede en vuelo lo recupera
        recover_inflight() en el siguiente arranque.
        """
        with self._exclusivo():
            alerts = self._read_all()
            if not alerts:
                return []
            to_send = alerts[:max_count]
            self._write_all(alerts[max_count:])
            en_vuelo = self._read_json(self.inflight_path)
            en_vuelo.extend(to_send)
            self._write_json(self.inflight_path, en_vuelo)
            return [self._hidratar(a) for a in to_send]

    def recover_inflight(self) -> List[Alert]:
        """Devuelve a la cabeza de la cola lo que quedo en vuelo sin confirmar.

        Se llama al arrancar: un aviso en vuelo que siga ahi murio con el
        proceso anterior, porque una entrega confirmada lo habria borrado.
        Asume un solo proceso consumidor (lo que garantiza systemd con estas
        units); con dos a la vez, uno le quitaria al otro lo que esta enviando.
        """
        with self._exclusivo():
            en_vuelo = self._read_json(self.inflight_path)
            if not en_vuelo:
                return []
            self._write_all(en_vuelo + self._read_all())
            self._write_json(self.inflight_path, [])
            return [self._hidratar(a) for a in en_vuelo]

    def requeue(self, alert: Alert, contar_intento: bool = True, error: str = "") -> bool:
        """Devuelve el aviso al frente de la cola. False si ya agoto sus intentos.

        Al agotarlos el aviso pasa a `alert_queue_dead.json` en vez de volver a
        la cola: de otro modo tapa indefinidamente todo lo que viene detras.

        `contar_intento=False` para fallos que no son del aviso (p. ej. no hay
        TELEGRAM_CHAT_ID configurado): si contaran, una configuracion a medias
        descartaria la cola entera en cinco vueltas.

        `error` queda en `metadata.ultimo_error` del aviso muerto: medido el
        19-oct, los avisos del 14-oct y del 19-oct murieron SIN motivo en el
        archivo y no se pudo distinguir red caida de chat bloqueado.
        """
        with self._exclusivo():
            self._quitar_de_vuelo(alert.id)
            if contar_intento:
                alert.attempts = int(alert.attempts or 0) + 1
                if alert.attempts >= MAX_INTENTOS:
                    if error:
                        alert.metadata = dict(alert.metadata or {})
                        alert.metadata["ultimo_error"] = str(error)[:200]
                    muertos = self._read_json(self.dead_path)
                    muertos.append(_a_dict(alert))
                    self._write_json(self.dead_path, muertos)
                    self._sumar_stat("total_dead")
                    return False
            alerts = self._read_all()
            alerts.insert(0, _a_dict(alert))
            self._write_all(alerts)
            return True

    def mark_sent(self, alert: Optional[Alert] = None) -> None:
        with self._exclusivo():
            if alert is not None:
                self._quitar_de_vuelo(alert.id)
            self._sumar_stat(
                "total_sent", self._resumen(alert) if alert is not None else None
            )

    def mark_failed(self, alert: Optional[Alert] = None) -> None:
        self._sumar_stat("total_failed")

    def peek(self, max_count: int = 10) -> List[Alert]:
        """View alerts without removing."""
        return [self._hidratar(a) for a in self._read_all()[:max_count]]

    def clear(self):
        """Vacia la cola y lo que hubiera en vuelo (si no, volveria al arrancar)."""
        with self._exclusivo():
            self._write_all([])
            self._write_json(self.inflight_path, [])

    def size(self) -> int:
        return len(self._read_all())

    def get_stats(self) -> Dict[str, Any]:
        """Stats expected by telegram_bot /queue command."""
        with self._exclusivo():
            self._stats = self._load_stats()
            return {
                "size": len(self._read_all()),
                "en_vuelo": len(self._read_json(self.inflight_path)),
                "descartados": len(self._read_json(self.dead_path)),
                "total_enqueued": int(self._stats.get("total_enqueued", 0)),
                "total_sent": int(self._stats.get("total_sent", 0)),
                "total_failed": int(self._stats.get("total_failed", 0)),
                "total_dead": int(self._stats.get("total_dead", 0)),
                "file_path": str(self.queue_path),
                "last_alert": self._stats.get("last_alert"),
            }


# Global instance for easy import
# Usa ruta canónica vía variable de entorno ALERT_QUEUE_PATH o SENTINEL_DATA_DIR
# para que launcher y despachador usen el mismo archivo.
_queue_path = os.environ.get("ALERT_QUEUE_PATH") or os.environ.get("SENTINEL_DATA_DIR")
if _queue_path:
    _queue_path = str(Path(_queue_path) / "alert_queue.json")
alert_queue = AlertQueue(queue_path=_queue_path) if _queue_path else AlertQueue()


def queue_alert(
    title: str,
    message: str,
    priority: AlertPriority = AlertPriority.MEDIUM,
    parse_mode: str = "HTML",
    metadata: Dict = None,
    source: str = "sentinel",
) -> str:
    """Queue an alert for the Consensus Bot to send.

    `source` identifica QUIEN encola. El default es "sentinel" porque hoy es
    el unico que encola (verificado en todo el repo), pero no es un hecho
    permanente: cuando el Concilio encole lo suyo debe poder decirlo, y un
    aviso del Concilio firmado "sentinel" seria un dato falso en el archivo.
    """
    alert = Alert(
        id=f"{int(time.time()*1000)}-{os.urandom(4).hex()}",
        timestamp=time.time(),
        priority=priority.value,
        title=title,
        message=message,
        parse_mode=parse_mode,
        source=source,
        metadata=metadata or {},
    )
    return alert_queue.push(alert)


def queue_critical(title: str, message: str, metadata: Dict = None) -> str:
    return queue_alert(title, message, AlertPriority.CRITICAL, metadata=metadata)


def queue_warning(title: str, message: str, metadata: Dict = None) -> str:
    return queue_alert(title, message, AlertPriority.HIGH, metadata=metadata)


def queue_info(title: str, message: str, metadata: Dict = None) -> str:
    return queue_alert(title, message, AlertPriority.MEDIUM, metadata=metadata)


def queue_heartbeat(message: str, metadata: Dict = None) -> str:
    return queue_alert("Heartbeat", message, AlertPriority.HEARTBEAT, metadata=metadata)


def queue_system(title: str, message: str, metadata: Dict = None) -> str:
    return queue_alert(title, message, AlertPriority.SYSTEM, metadata=metadata)


def format_precursor_alert(
    precursor_type: str,
    display_name: str,
    value: float,
    details: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    lugar: Optional[str] = None,
    lag_horas: Optional[float] = None,
) -> str:
    from datetime import datetime, timedelta, timezone
    ahora = datetime.now(timezone.utc)
    location = ""
    if lugar:
        location = f"\n<b>Zona:</b> {lugar}"
    if lat is not None and lon is not None:
        location += f"\n<b>Coords:</b> {lat:.2f}, {lon:.2f}"

    if lag_horas and lag_horas > 0:
        h = int(lag_horas)
        ventanas = (
            f"\n<b>Ventana tipica firma:</b> ~{h}h "
            f"-> {(ahora + timedelta(hours=h)).strftime('%d/%m %H:%M')} UTC\n"
        )
    else:
        ventanas = (
            f"\n<b>Ventanas:</b>\n"
            f"  72h -> {(ahora + timedelta(hours=72)).strftime('%d/%m %H:%M')} UTC\n"
            f"  48h -> {(ahora + timedelta(hours=48)).strftime('%d/%m %H:%M')} UTC\n"
            f"  24h -> {(ahora + timedelta(hours=24)).strftime('%d/%m %H:%M')} UTC\n"
        )

    return (
        f"<b>SENTINEL OMEGA — PRECURSOR</b>\n\n"
        f"<b>Tipo:</b> {display_name}\n"
        f"<b>Conf:</b> <code>{value:.0%}</code>"
        f"{location}{ventanas}\n"
        f"{details}\n\n"
        f"<i>{ahora.strftime('%Y-%m-%d %H:%M:%S')} UTC</i>"
    )


def format_centinela_threat(
    risk: float,
    bz: float,
    wind: float,
    schumann: Optional[float] = None,
    schumann_act: Optional[float] = None,
) -> Optional[tuple]:
    r = float(risk)
    if r > 1.5:
        r = r / 10.0
    bz = float(bz)
    wind = float(wind)

    TH_RISK_CRIT = 0.75
    TH_RISK_WARN = 0.60
    TH_BZ_CRACK = -5.0
    TH_WIND_STORM = 600

    # La actividad WPC es lo único medido en vivo desde el retiro del Hz
    # (2026-10-09): el parte CRÍTICO la reporta con la frecuencia declarada
    # SIN MEDIR. Sin `schumann_act` (lectura no fresca) no se inventa línea.
    act_linea = ""
    if schumann_act is not None:
        try:
            act_linea = (f"\nSchumann: actividad {float(schumann_act):.1f} %"
                         " (frecuencia sin medir)")
        except (TypeError, ValueError):
            act_linea = ""

    if r >= TH_RISK_CRIT:
        return (
            "CRITICO",
            f"ALERTA CRITICA\n\n"
            f"Fantasma: <b>{r:.2f}</b>\n"
            f"Bz: {bz:.1f} nT\n"
            f"Viento: {wind:.0f} km/s"
            + (f"\nSchumann: {schumann:.2f} Hz" if schumann else "")
            + act_linea,
        )
    if bz <= TH_BZ_CRACK:
        return (
            "GRIETA",
            f"FALLO DE ESCUDO (GRIETA)\n\n"
            f"Bz colapsado: <b>{bz:.1f} nT</b>\n"
            f"Posible entrada de energia solar.",
        )
    if wind >= TH_WIND_STORM:
        return (
            "TORMENTA",
            f"TORMENTA SOLAR\n\n"
            f"Viento: <b>{wind:.0f} km/s</b>\n"
            f"Presion sobre magnetosfera.",
        )
    if r >= TH_RISK_WARN:
        return (
            "ADVERTENCIA",
            f"ACTIVIDAD ELEVADA\n\n"
            f"Fantasma: {r:.2f}\n"
            f"Bz: {bz:.1f} | Viento: {wind:.0f}",
        )
    return None


if __name__ == "__main__":
    q = AlertQueue()
    q.clear()
    queue_critical("Test", "Alerta critica de prueba")
    queue_warning("Test", "Advertencia de prueba")
    queue_heartbeat("Sistema funcionando")
    print(f"Queue size: {q.size()}")
    print("Stats:", q.get_stats())
    for a in q.peek():
        print(f"  [{a.priority}] {a.title}: {a.message[:50]}...")
