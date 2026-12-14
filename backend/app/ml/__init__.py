"""Machine-learning package for AGROCONNECT forecasting.

Modules
-------
``features``  database-derived daily series + time/season/lag feature rows
``train``     seeded scikit-learn fitting with a time-ordered holdout, plus the
              documented ``baseline_rule`` fallback
``registry``  versioned ``model_registry`` rows and JSON model artifacts
``predict``   forecast generation, persistence and payload serialisation
"""
from __future__ import annotations

from app.ml import features, predict, registry, train  # noqa: F401

__all__ = ["features", "predict", "registry", "train"]
