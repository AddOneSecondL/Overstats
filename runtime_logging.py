"""Console summaries and rotating diagnostics for the standalone server."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import sys
import threading


class ConsoleFormatter(logging.Formatter):
    def format(self, record):
        message = record.getMessage().splitlines() or [""]
        detail = ""
        if record.exc_info and record.exc_info[0]:
            detail = " | " + record.exc_info[0].__name__
        stamp = self.formatTime(record, "%H:%M:%S")
        return f"{stamp}  {record.levelname:7}  {message[0][:150]}{detail}"


class ErrorFormatter(logging.Formatter):
    def format(self, record):
        text = super().format(record)
        text = re.sub(r"(https?://[^\s?]+)\?[^\s]+", r"\1?[redacted]", text)
        return re.sub(
            r"""(?i)(\b(?:\w*token|password|cookie|authorization|api[_-]?key)\b['"]?\s*[:=]\s*)[^\r\n]+""",
            r"\1[redacted]", text,
        )


def configure_logging(path=Path(__file__).resolve().with_name("error.txt")):
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(ConsoleFormatter())
    console.addFilter(lambda record: not getattr(record, "file_only", False))
    handlers = [console]
    try:
        errors = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    except OSError as exc:
        print(f"Cannot open {path}: {exc}", file=sys.stderr)
        handlers = [logging.StreamHandler()]
    else:
        errors.setLevel(logging.ERROR)
        errors.setFormatter(ErrorFormatter("%(asctime)s %(levelname)s [%(threadName)s] %(module)s:%(lineno)d %(message)s"))
        handlers.append(errors)
    logging.basicConfig(level=logging.WARNING, handlers=handlers, force=True)
    logger = logging.getLogger("overstats")
    logger.setLevel(logging.INFO)

    fatal = "Unhandled exception | see error.txt" if len(handlers) == 2 else "Unhandled exception"

    def uncaught(kind, value, tb):
        if issubclass(kind, KeyboardInterrupt):
            return sys.__excepthook__(kind, value, tb)
        logger.critical(fatal, exc_info=(kind, value, tb))

    sys.excepthook = uncaught
    threading.excepthook = lambda args: uncaught(args.exc_type, args.exc_value, args.exc_traceback)
