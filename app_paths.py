"""Portable data stays beside the executable; bundled resources are read-only."""
from pathlib import Path
import sys

APP_NAME = '卫戍协议倒转小工具'
APP_VERSION = '0.2.5'


def data_dir():
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent


def resource_path(relative):
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / relative


def init_frozen_runtime():
    """Initialize Tcl's executable/encoding state in the embedded interpreter."""
    if not getattr(sys, 'frozen', False):
        return
    import ctypes
    dll = resource_path('tcl86t.dll')
    if dll.exists():
        library = ctypes.CDLL(str(dll))
        library.Tcl_FindExecutable.argtypes = [ctypes.c_char_p]
        library.Tcl_FindExecutable.restype = None
        library.Tcl_FindExecutable(str(Path(sys.executable)).encode('utf-8'))
