import sqlite3
import sys
from datetime import datetime


DB_PATH = "data/dishwasher.db"


def parse_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Ungültiger Zeitstempel: {value}") from exc


def duplicate_session(source_start: str, target_start: str) -> tuple[int, int]:
    source_dt = parse_timestamp(source_start)
    target_dt = parse_timestamp(target_start)
    target_day = target_dt.date().isoformat()

    with sqlite3.connect(DB_PATH, timeout=15) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")

        source = conn.execute(
            "SELECT * FROM sessions WHERE start_time = ? ORDER BY id DESC LIMIT 1",
            (source_start,),
        ).fetchone()
        if source is None:
            raise RuntimeError(f"Quell-Spülgang nicht gefunden: {source_start}")

        existing = conn.execute(
            "SELECT id FROM sessions WHERE start_time = ? LIMIT 1",
            (target_start,),
        ).fetchone()
        if existing:
            raise RuntimeError(f"Ziel-Spülgang existiert bereits: {target_start}")

        readings = conn.execute(
            """
            SELECT timestamp, power_w, energy_kwh, water_m3, phase
            FROM session_readings
            WHERE session_id = ?
            ORDER BY timestamp
            """,
            (source["id"],),
        ).fetchall()

        values = dict(source)
        values.pop("id", None)
        values["start_time"] = target_dt.isoformat(timespec="seconds")
        if source["end_time"]:
            source_end = parse_timestamp(source["end_time"])
            values["end_time"] = (target_dt + (source_end - source_dt)).isoformat(timespec="seconds")

        columns = list(values)
        quoted_columns = ", ".join(f'"{column}"' for column in columns)
        placeholders = ", ".join("?" for _ in columns)
        cursor = conn.execute(
            f"INSERT INTO sessions ({quoted_columns}) VALUES ({placeholders})",
            [values[column] for column in columns],
        )
        new_id = cursor.lastrowid

        for reading in readings:
            reading_time = parse_timestamp(reading["timestamp"])
            shifted_time = (target_dt + (reading_time - source_dt)).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO session_readings
                    (session_id, timestamp, power_w, energy_kwh, water_m3, phase)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    shifted_time,
                    reading["power_w"],
                    reading["energy_kwh"],
                    reading["water_m3"],
                    reading["phase"],
                ),
            )

        conn.execute(
            """
            INSERT OR REPLACE INTO daily_summary
                (date, sessions_count, total_duration_min, avg_energy_forecast,
                 avg_water_forecast, total_energy_kwh, total_water_liters)
            SELECT ?, COUNT(*), COALESCE(SUM(duration_min), 0),
                   COALESCE(AVG(energy_forecast), 0), COALESCE(AVG(water_forecast), 0),
                   COALESCE(SUM(energy_kwh), 0), COALESCE(SUM(water_liters), 0)
            FROM sessions
            WHERE date(start_time) = ? AND result != 'running'
            """,
            (target_day, target_day),
        )
        return new_id, len(readings)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Aufruf: duplicate_session.py SOURCE_START TARGET_START")
    new_id, reading_count = duplicate_session(sys.argv[1], sys.argv[2])
    print(f"Spülgang dupliziert; Session-ID: {new_id}, Messpunkte: {reading_count}")
