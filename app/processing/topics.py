RACE_CONTROL_MESSAGE = "raceControlMessage"
TEAM_RADIO = "teamRadio"
TRACK_STATUS = "trackStatus"
DRIVER_LAPS_PREFIX = "driverLaps:"
TELEMETRY_LAP_PREFIX = "telemetryLap:"


def driver_laps(num) -> str:
    return f"{DRIVER_LAPS_PREFIX}{num}"


def telemetry_lap(driver, lap) -> str:
    return f"{TELEMETRY_LAP_PREFIX}{driver}:{lap}"

