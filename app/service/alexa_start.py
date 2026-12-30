"""Koordiniert einen Alexa-Start mit Sonoff und Bosch-Verbindung."""

import threading
import time
import uuid
from datetime import datetime
from typing import Optional

from app.service.sensor_reader import SensorReader

_lock = threading.Lock()
_job: dict = {"status": "idle", "message": "Kein Start angefordert"}
_ACTIVE_STATES = {"powering_on", "waiting_for_bosch", "waiting_for_ready", "start_queued", "start_requested"}


def get_start_status() -> dict:
    with _lock:
        return dict(_job)


def is_start_active() -> bool:
    return get_start_status().get("status") in _ACTIVE_STATES


def _set_status(job_id: str, status: str, message: str) -> None:
    global _job
    with _lock:
        if _job.get("id") == job_id:
            _job = {**_job, "status": status, "message": message,
                    "updated_at": datetime.now().isoformat(timespec="seconds")}


def request_start(sensors: Optional[SensorReader]) -> dict:
    """Nimmt einen Start an und führt die Wartezeit außerhalb des Alexa-Requests aus."""
    global _job
    if not sensors or not sensors.power_url:
        raise RuntimeError("Sonoff Power-URL ist nicht konfiguriert")

    with _lock:
        if _job.get("status") in _ACTIVE_STATES:
            raise RuntimeError("Ein Geschirrspüler-Start läuft bereits")
        job_id = uuid.uuid4().hex[:12]
        _job = {"id": job_id, "status": "powering_on", "program": "Auto 45–65°",
                "message": "Sonoff wird eingeschaltet", "created_at": datetime.now().isoformat(timespec="seconds")}

    threading.Thread(target=_run_start, args=(job_id, sensors),
                     name="alexa-dishwasher-start", daemon=True).start()
    return get_start_status()


def _run_start(job_id: str, sensors: SensorReader) -> None:
    from app.device import data2mqtt

    try:
        if not sensors.set_power(True):
            raise RuntimeError("Sonoff hat das Einschalten nicht bestätigt")

        _set_status(job_id, "waiting_for_bosch", "Warte auf Bosch-WLAN-Verbindung")
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            if data2mqtt.is_bosch_connected():
                break
            time.sleep(2)
        else:
            raise RuntimeError("Bosch nach sechs Minuten noch nicht verbunden")

        _set_status(job_id, "waiting_for_ready", "Prüfe Bosch-Fernstart und Bereitschaft")
        deadline = time.monotonic() + 60
        state = {}
        while time.monotonic() < deadline:
            state = data2mqtt.get_current_state()
            if data2mqtt.get_current_state_age() <= 60 and state.get("state"):
                break
            time.sleep(2)
        _validate_ready_state(state)

        _set_status(job_id, "start_queued", "Auto 45–65° wird an Bosch gesendet")
        data2mqtt.queue_program_start(job_id, 8195)

        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = data2mqtt.get_current_state()
            if str(state.get("state", "")).lower() == "run":
                _set_status(job_id, "completed", "Auto 45–65° läuft")
                return
            time.sleep(2)
        raise RuntimeError("Bosch hat den Programmstart nicht als laufend bestätigt")
    except Exception as exc:
        _set_status(job_id, "failed", str(exc))


def _validate_ready_state(state: dict) -> None:
    if str(state.get("state", "")).lower() != "ready":
        raise RuntimeError(f"Geschirrspüler ist nicht bereit (Status: {state.get('state', 'unbekannt')})")
    if not _is_enabled(state.get("remote_control_active")):
        raise RuntimeError("Bosch-Fernsteuerung ist am Gerät nicht aktiviert")
    if not _is_enabled(state.get("remote_start_allowed")):
        raise RuntimeError("Bosch-Fernstart ist am Gerät nicht freigegeben")
    if _is_enabled(state.get("local_control_active")):
        raise RuntimeError("Bosch wird gerade am Gerät bedient")


def _is_enabled(value) -> bool:
    return str(value).strip().lower() in {"true", "1", "on", "yes"}
