import sys
from loguru import logger
from src.docmind.config.settings import settings, PROJECT_ROOT


def setup_logger():
    logger.remove()

    # stderr, not stdout: the MCP server's stdio transport sends its protocol
    # messages over stdout, so a log line there would break the connection.
    logger.add(
        sys.stderr,
        level=settings.log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level}</level> | <cyan>{name}</cyan> - <white>{message}</white>",
        colorize=True,
    )

    logger.add(
        PROJECT_ROOT / "logs" / "docmind.log",
        level="INFO",
        format="{time:YYYY-MM-DD HH:mm:ss} | {level} | {name} - {message}",
        rotation="10 MB",
        retention="7 days",
    )

    return logger


logger = setup_logger()
