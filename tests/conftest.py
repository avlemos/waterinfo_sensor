"""Test setup: import the integration's Home Assistant-free modules directly.

``custom_components/waterinfo_sensor/__init__.py`` imports Home Assistant, so
the package cannot be imported in a plain pytest run. Registering a stub
package whose ``__path__`` points at the component directory makes the
dependency-free modules (``const``, ``statistics``, ``waterinfo``) importable
as ``waterinfo_sensor.<module>`` without executing the real ``__init__.py``.
"""

import sys
import types
from pathlib import Path

COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "waterinfo_sensor"
)

if "waterinfo_sensor" not in sys.modules:
    _package = types.ModuleType("waterinfo_sensor")
    _package.__path__ = [str(COMPONENT_DIR)]  # type: ignore[attr-defined]
    sys.modules["waterinfo_sensor"] = _package
