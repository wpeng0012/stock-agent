from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from api.stock_api import router


app = FastAPI(
    title="A股短线投资Agent"
)

app.include_router(router)
DESK_FILE = Path(__file__).resolve().parent / "desk.html"
VALIDATION_FILE = Path(__file__).resolve().parent / "validation.html"
DETAIL_FILE = Path(__file__).resolve().parent / "detail.html"
OVERVIEW_FILE = Path(__file__).resolve().parent / "overview.html"
WATCH_FILE = Path(__file__).resolve().parent / "watch.html"
REPORT_FILE = Path(__file__).resolve().parent / "report.html"
COVERAGE_FILE = Path(__file__).resolve().parent / "coverage.html"
SECTORS_FILE = Path(__file__).resolve().parent / "sectors.html"
STRATEGY_FILE = Path(__file__).resolve().parent / "strategy.html"
PAPER_FILE = Path(__file__).resolve().parent / "paper.html"
NOTES_FILE = Path(__file__).resolve().parent / "notes.html"
STATUS_FILE = Path(__file__).resolve().parent / "status.html"


@app.get("/", response_class=HTMLResponse)
def home():
    return DESK_FILE.read_text(encoding="utf-8")


@app.get("/validation", response_class=HTMLResponse)
def validation_page():
    return VALIDATION_FILE.read_text(encoding="utf-8")


@app.get("/detail", response_class=HTMLResponse)
def detail_page():
    return DETAIL_FILE.read_text(encoding="utf-8")


@app.get("/overview", response_class=HTMLResponse)
def overview_page():
    return OVERVIEW_FILE.read_text(encoding="utf-8")


@app.get("/watch", response_class=HTMLResponse)
def watch_page():
    return WATCH_FILE.read_text(encoding="utf-8")


@app.get("/report", response_class=HTMLResponse)
def report_page():
    return REPORT_FILE.read_text(encoding="utf-8")


@app.get("/coverage", response_class=HTMLResponse)
def coverage_page():
    return COVERAGE_FILE.read_text(encoding="utf-8")


@app.get("/sectors", response_class=HTMLResponse)
def sectors_page():
    return SECTORS_FILE.read_text(encoding="utf-8")


@app.get("/strategy", response_class=HTMLResponse)
def strategy_page():
    return STRATEGY_FILE.read_text(encoding="utf-8")


@app.get("/paper", response_class=HTMLResponse)
def paper_page():
    return PAPER_FILE.read_text(encoding="utf-8")


@app.get("/notes", response_class=HTMLResponse)
def notes_page():
    return NOTES_FILE.read_text(encoding="utf-8")


@app.get("/status", response_class=HTMLResponse)
def status_page():
    return STATUS_FILE.read_text(encoding="utf-8")