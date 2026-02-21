"""
DSS Model Plugins
=================

Importing this package auto-registers all available models.
Add new models by creating a module that calls registry.register()
at module level, then importing it here.
"""

from . import bistable_rd   # Core: reaction-diffusion on Kreis graph
from . import zener          # Per-Kreis viscoelastic dynamics
from . import sir_civic      # System-level compartmental model
from . import elasticity     # Economics elasticity indicators
