"""Container entry point: migrate, then serve, in one process (starting Python twice is slow on free hosting)."""
import os

import uvicorn
from alembic import command
from alembic.config import Config

from app.config import ROOT, get_settings


def main() -> None:
    if not get_settings().database_url.startswith("sqlite"):
        config = Config()  # not alembic.ini: its logging setup would replace the app's
        config.set_main_option("script_location", str(ROOT / "backend" / "migrations"))
        command.upgrade(config, "head")
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
