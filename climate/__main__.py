"""Starts the service.

  python -m climate               on the Pi: real sensors and humidifier, from the config file
  python -m climate --simulate    anywhere: a simulated bedroom with a day of history
  python -m climate --discover    lists the SwitchBot meters in range, to fill in the config file
  python -m climate --check-humidifier HOST    asks the humidifier for its status. It only reads.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import signal
import time

from . import api, config, simulate
from .humidifier import PhilipsHumidifier, patient_status
from .sensors import BluetoothSensors, discover, reset_radio
from .service import Service
from .store import Store

STOP_SECONDS = 75    # how long stopping may take: systemd allows 90


async def simulated_service(port: int, db: str = ":memory:") -> Service:
    """A service on simulated devices, with the last 24 hours already lived through."""
    t = [time.time() - 24 * 3600]
    room = simulate.Room(lambda: t[0])
    cfg = config.Config(sensors=(config.Sensor(1, "SIM-1"), config.Sensor(2, "SIM-2")), humidifier_host="simulated")
    service = Service(cfg, Store(db), simulate.SimulatedSensors(room), simulate.SimulatedHumidifier(room), clock=lambda: t[0])
    service.set_mode("off")                     # a dry start first, then switched to automatic
    end = time.time()
    while t[0] < end:
        if end - t[0] < 20 * 3600:
            service.set_mode("auto")
        await service.step()
        t[0] += config.SAMPLE_SECONDS
    room.clock = service.clock = time.time
    return service


async def run_until_stopped(service: Service) -> None:
    """Runs the service. When systemd stops it, Auto first stops the mist: nobody would stop it later."""
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except NotImplementedError:             # Windows: Ctrl+C simply ends the simulator
            pass
    running, stopped = asyncio.ensure_future(service.run()), asyncio.ensure_future(stop.wait())
    await asyncio.wait({running, stopped}, return_when=asyncio.FIRST_COMPLETED)
    running.cancel()
    stopped.cancel()
    try:
        async with asyncio.timeout(STOP_SECONDS):
            await service.leave_idle()
    except Exception:
        pass
    if running.done() and not running.cancelled() and running.exception():
        raise running.exception()               # a crash: let systemd see it and start the service again


async def main() -> None:
    parser = argparse.ArgumentParser(prog="climate")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--discover", action="store_true")
    parser.add_argument("--check-humidifier", metavar="HOST")
    parser.add_argument("--port", type=int, default=config.API_PORT)
    args = parser.parse_args()
    if args.discover:
        print(json.dumps(await discover(), indent=2))
        return
    if args.check_humidifier:
        print(await patient_status(PhilipsHumidifier(args.check_humidifier))
              or f"No answer from the humidifier in {config.SILENT_SECONDS} seconds.")
        return
    if args.simulate:
        service = await simulated_service(args.port)
    else:
        cfg = config.load()
        service = Service(cfg, Store(cfg.db), BluetoothSensors(cfg.sensors) if cfg.sensors else None,
                          PhilipsHumidifier(cfg.humidifier_host) if cfg.humidifier_host else None,
                          reset_radio=reset_radio)
    api.serve(service, port=args.port)
    print(f"Climate API on http://{config.API_HOST}:{args.port}/climate", flush=True)
    await run_until_stopped(service)


if __name__ == "__main__":
    asyncio.run(main())
