from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from api.stock_api import router


app = FastAPI(
    title="A股短线投资Agent"
)

app.include_router(router)
DESK_FILE = Path(__file__).resolve().parent / "desk.html"


@app.get("/", response_class=HTMLResponse)
def home():
    return DESK_FILE.read_text(encoding="utf-8")