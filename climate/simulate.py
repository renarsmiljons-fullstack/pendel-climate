"""Simulated room, sensors and humidifier, for development, tests and demos without hardware.

The room dries toward 31 % and the humidifier pushes it toward 52 %. Sensor 2 sits a little drier.
"""
from __future__ import annotations

import math

from .humidifier import Status
from .sensors import Reading


class Room:
    def __init__(self, clock, humidity: float = 33.0):
        self.clock, self.humidity, self.at = clock, humidity, clock()
        self.power, self.target, self.reachable, self.sensors_on, self.water_empty = False, 60, True, True, False

    def advance(self) -> None:
        now = self.clock()
        hours = max(0.0, (now - self.at) / 3600)
        goal, rate = (52.0, 1.2) if self.power and self.humidity < self.target else (31.0, 0.35)
        self.humidity = goal + (self.humidity - goal) * math.exp(-rate * hours)
        self.at = now


class SimulatedSensors:
    def __init__(self, room: Room, offsets=((1, 0.0), (2, -2.0))):
        self.room, self.offsets = room, offsets

    async def read(self) -> list[Reading]:
        self.room.advance()
        if not self.room.sensors_on:
            return []
        t = self.room.clock()
        wobble = math.sin(t / 1700) * 0.4
        return [Reading(i, t, round(self.room.humidity + off + wobble), round(20.4 + 0.5 * (i - 1) + math.sin(t / 9000) * 0.6, 1),
                        96 - 5 * (i - 1), round(self.room.humidity + off + wobble)) for i, off in self.offsets]


class SimulatedHumidifier:
    def __init__(self, room: Room):
        self.room = room

    async def status(self) -> Status | None:
        self.room.advance()
        if not self.room.reachable:
            return None
        return Status(self.room.power, self.room.target, round(self.room.humidity + 3), self.room.water_empty)

    async def set(self, power: bool | None = None, target: int | None = None) -> bool:
        if not self.room.reachable:
            return False
        self.room.advance()
        if power is not None:
            self.room.power = power
        if target is not None:
            self.room.target = target
        return True
