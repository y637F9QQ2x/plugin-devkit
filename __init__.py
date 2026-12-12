"""Binary Ninja entry point for Author Devkit.

Binary Ninja imports this folder as a package under a name it chooses, so every
import below is relative.
"""

try:
    from .plugin_devkit.plugin import register as _r

    _r()
except ImportError as _exc:
    if __package__ and (_exc.name or "").partition(".")[0] != "binaryninja":
        raise
