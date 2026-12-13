"""라즈베리파이 제로 2W 연결 (4단계): 찾기·짝 맺기·인증·핀·상태.

제로에서는 zero/soundclock_zero.py(에이전트)가 돈다.
"""
from .backend import ZERO_LOCKED, ZERO_PREFIX, RoutingBackend, ZeroBackend, ZeroDevice, is_zero, short_name
from .link import Job, ZeroLink
from .store import PairStore, default_zero_path

__all__ = ["ZERO_LOCKED", "ZERO_PREFIX", "RoutingBackend", "ZeroBackend", "ZeroDevice", "is_zero", "short_name",
           "Job", "ZeroLink", "PairStore", "default_zero_path"]
