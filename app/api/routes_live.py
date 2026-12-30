# app/api/routes_live.py
"""Live-Status-Endpoints: health, status, live, session/live"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from app.models.db_manager import DbManager
from app.service.dishwasher_analytics import DishwasherAnalytics
from app.service.sensor_reader import SensorReader
from app.api.dependencies import get_db, get_analytics, get_sensors, get_state
from app.service.alexa_start import get_start_status, is_start_active, request_start

router = APIRouter()


class PowerCommand(BaseModel):
    on: bool


@router.get("/power")
def api_power_status(sensors: Optional[SensorReader] = Depends(get_sensors)):
    if not sensors or not sensors.power_url:
        return {"configured": False, "on": None}
    return {"configured": True, "on": sensors.get_power_state()}


@router.post("/power")
def api_power_command(command: PowerCommand, sensors: Optional[SensorReader] = Depends(get_sensors)):
    if not sensors or not sensors.power_url:
        raise HTTPException(status_code=503, detail="Sonoff Power-URL ist nicht konfiguriert")
    if not command.on:
        if is_start_active():
            raise HTTPException(status_code=409, detail="Ein Startvorgang läuft; Sonoff bleibt eingeschaltet")
        from app.device.data2mqtt import is_bosch_connected
        if is_bosch_connected() and str(get_state().get("state", "")).lower() == "run":
            raise HTTPException(status_code=409, detail="Geschirrspüler läuft; Strom wird nicht abgeschaltet")
    try:
        state = sensors.set_power(command.on)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Sonoff-Schaltung fehlgeschlagen: {exc}") from exc
    return {"configured": True, "on": state}


@router.post("/alexa/start", status_code=202)
def api_alexa_start(sensors: Optional[SensorReader] = Depends(get_sensors)):
    try:
        return request_start(sensors)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/alexa/start")
def api_alexa_start_status():
    return get_start_status()


@router.get("/health")
def api_health(db: DbManager = Depends(get_db), state: dict = Depends(get_state)):
    stats = db.get_stats()
    return {
        "status": "ok",
        "device_connected": bool(state.get("state")),
        "total_sessions": stats["total_sessions"],
        "last_update": state.get("lastupdate", ""),
    }


@router.get("/status")
def api_status(state: dict = Depends(get_state)):
    if not state:
        raise HTTPException(status_code=404, detail="No data yet")
    return state


@router.get("/session/live")
def api_session_live(
    db: DbManager = Depends(get_db),
    analytics: DishwasherAnalytics = Depends(get_analytics)
):
    session_id = db.get_current_session_id()
    active = session_id is not None
    session_data = db.get_last_session() if not session_id else None

    if not session_id and session_data:
        session_id = session_data.get("id")
    if not session_id:
        return {"active": False, "readings": []}

    readings = db.get_session_readings(session_id)
    processed_readings = analytics.process_live_session_readings(readings, session_data, active)
    return {
        "active": active,
        "session_id": session_id,
        "session": session_data,
        "readings": processed_readings,
    }


@router.get("/live")
def api_live(
    db: DbManager = Depends(get_db),
    analytics: DishwasherAnalytics = Depends(get_analytics),
    sensors: Optional[SensorReader] = Depends(get_sensors),
    state: dict = Depends(get_state)
):
    result = {"state": state}
    if sensors and sensors.power_url:
        result["power_switch"] = {"configured": True, "on": sensors.get_power_state()}
    from app.device.data2mqtt import is_bosch_connected
    result["bosch_connected"] = is_bosch_connected()
    result["alexa_start"] = get_start_status()
    if state.get("state") in ("Run", "DelayedStart", "Pause") and sensors and sensors.has_energy_sensor:
        result["current_power_w"] = sensors.read_energy_power_w()

    result["today"] = db.get_today_stats()
    result["last_session"] = analytics.enrich_single_session(db.get_last_session())
    return result
