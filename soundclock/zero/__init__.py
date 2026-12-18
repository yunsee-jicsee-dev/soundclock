"""라즈베리파이 제로 2W 연결 (4단계): 찾기·짝 맺기·인증·핀·상태. 3.3부터 제로 여러 대 (ZeroFleet).

제로에서는 zero/soundclock_zero.py(에이전트)가 돈다.
"""
from .backend import (MAX_ZEROS, ZERO_LOCKED, ZERO_PREFIX, RoutingBackend, ZeroBackend, ZeroDevice, is_zero,
                      short_name, zero_prefix, zero_slot)
from .fleet import ZeroFleet, clamp_count, event_name, slot_path
from .link import Job, ZeroLink
from .names import josa, slotify, zero_name
from .store import PairStore, default_zero_path

__all__ = ["MAX_ZEROS", "ZERO_LOCKED", "ZERO_PREFIX", "RoutingBackend", "ZeroBackend", "ZeroDevice", "is_zero",
           "short_name", "zero_prefix", "zero_slot", "ZeroFleet", "clamp_count", "event_name", "slot_path", "Job",
           "ZeroLink", "josa", "slotify", "zero_name", "PairStore", "default_zero_path"]
