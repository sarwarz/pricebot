"""
Professional colorful logging setup using Rich.
"""
import logging
import sys

from rich.console import Console
from rich.logging import RichHandler
from rich.theme import Theme

# Custom theme: colors for log levels and highlights
CUSTOM_THEME = Theme(
    {
        "logging.level.debug": "dim cyan",
        "logging.level.info": "bold green",
        "logging.level.warning": "bold yellow",
        "logging.level.error": "bold red",
        "logging.level.critical": "bold white on red",
    }
)

# Rich handler with colorful output
_handler = RichHandler(
    console=Console(theme=CUSTOM_THEME, stderr=True),
    show_time=True,
    show_path=False,
    show_level=True,
    rich_tracebacks=True,
    markup=True,
)

_handler.setFormatter(logging.Formatter("%(message)s"))


def setup_logger(
    name: str = "pythonbot",
    level: int | str = logging.INFO,
) -> logging.Logger:
    """
    Configure and return a logger with colorful Rich output.

    Args:
        name: Logger name (use __name__ for module-specific loggers).
        level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL).

    Returns:
        Configured Logger instance.
    """
    log = logging.getLogger(name)
    log.setLevel(level)

    if not log.handlers:
        log.addHandler(_handler)

    return log


# Root app logger
log = setup_logger("pythonbot")


def get_logger(name: str) -> logging.Logger:
    """Get a child logger (e.g. for module-specific logging)."""
    return setup_logger(name)
