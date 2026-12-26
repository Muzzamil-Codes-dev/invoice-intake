"""Serves the built page next to the API."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

BUILT_PAGE = Path(__file__).parents[2] / "frontend" / "dist"


def add_page(app: FastAPI, folder: Path) -> None:
    """Add this last: it answers every address the API does not."""
    folder = folder.resolve()

    @app.get("/{path:path}")
    def page(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404)
        file = (folder / path.replace("\0", "")).resolve()
        if file.is_file() and file.is_relative_to(folder):
            return FileResponse(file)
        return FileResponse(folder / "index.html")  # the page itself knows /documents/9
