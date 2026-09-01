"""
tibi-ai — turn Tibia gameplay footage into a structured combat log.

The package is split by responsibility:

    tibiai.core      reusable engines (OCR, message templates, stats DB, wiki)
    tibiai.pipeline  the ordered CLI stages that process one video
    tibiai.tools     standalone diagnostics and dataset-building utilities
    tibiai.webui     FastAPI backend serving the browser UI
    tibiai.paths     every filesystem location the project touches
"""

__version__ = "0.1.0"
