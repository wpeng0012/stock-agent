"""本机研究库。每个请求独立连接，写入用短事务。"""
import sqlite3
from pathlib import Path
from typing import Iterator


BASE_DIR = Path(__file__).resolve().parents[1]
DB_FILE = BASE_DIR / "data" / "research.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS market_batch (
    batch_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    status TEXT NOT NULL,
    expected_count INTEGER,
    received_count INTEGER,
    eligible_count INTEGER,
    scored_count INTEGER,
    qualified_90_count INTEGER,
    stale_count INTEGER,
    price_source TEXT,
    factor_source TEXT,
    source_fingerprint TEXT,
    coverage_json TEXT,
    created_at TEXT,
    published_at TEXT,
    validation_summary TEXT
);

CREATE TABLE IF NOT EXISTS score_snapshot (
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    name TEXT,
    eligible INTEGER NOT NULL,
    exclusion_reason TEXT,
    score INTEGER,
    score_amount INTEGER,
    score_turnover INTEGER,
    score_trend INTEGER,
    close REAL,
    amount_ratio_1d REAL,
    turnover_ma5 REAL,
    ma10 REAL,
    ma20 REAL,
    quote_date TEXT,
    created_at TEXT,
    PRIMARY KEY (trade_date, code, rule_version, batch_id)
);

CREATE TABLE IF NOT EXISTS snapshot_current (
    trade_date TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    PRIMARY KEY (trade_date, rule_version)
);

CREATE INDEX IF NOT EXISTS idx_score_snapshot_rank
    ON score_snapshot (trade_date, rule_version, score, code);
CREATE INDEX IF NOT EXISTS idx_score_snapshot_code
    ON score_snapshot (code, trade_date, rule_version);
CREATE INDEX IF NOT EXISTS idx_market_batch_date
    ON market_batch (trade_date, rule_version, status);

CREATE TABLE IF NOT EXISTS signal_build (
    build_id TEXT PRIMARY KEY,
    rule_version TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    price_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS signal_day (
    trade_date TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    pool_count INTEGER,
    eligible_count INTEGER,
    qualified_90_count INTEGER,
    scored_count INTEGER,
    previous_batch_id TEXT,
    comparable INTEGER,
    PRIMARY KEY (trade_date, rule_version, batch_id)
);

CREATE TABLE IF NOT EXISTS signal_event (
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    group_name TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    name TEXT,
    score INTEGER,
    PRIMARY KEY (trade_date, code, group_name, rule_version, batch_id)
);

CREATE TABLE IF NOT EXISTS signal_return (
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    group_name TEXT NOT NULL,
    horizon INTEGER NOT NULL,
    rule_version TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    start_date TEXT,
    end_date TEXT,
    start_open REAL,
    end_close REAL,
    interval_return REAL,
    status TEXT NOT NULL,
    exclusion_reason TEXT,
    corporate_action INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (trade_date, code, group_name, horizon, rule_version, batch_id)
);

CREATE INDEX IF NOT EXISTS idx_signal_event_group
    ON signal_event (group_name, trade_date, rule_version);
CREATE INDEX IF NOT EXISTS idx_signal_return_group
    ON signal_return (group_name, horizon, trade_date);

CREATE TABLE IF NOT EXISTS filing_disclosure (
    code TEXT NOT NULL,
    report_period TEXT NOT NULL,
    report_type TEXT NOT NULL,
    version_kind TEXT NOT NULL,
    title TEXT NOT NULL,
    published_at TEXT NOT NULL,
    source_name TEXT,
    source_url TEXT NOT NULL,
    revenue REAL,
    net_profit REAL,
    origin TEXT NOT NULL,
    checked_at TEXT,
    note TEXT,
    PRIMARY KEY (code, report_period, source_url)
);

CREATE INDEX IF NOT EXISTS idx_filing_disclosure_code
    ON filing_disclosure (code, report_period, published_at);

CREATE TABLE IF NOT EXISTS filing_figure (
    code TEXT NOT NULL,
    report_period TEXT NOT NULL,
    source_url TEXT NOT NULL,
    metric TEXT NOT NULL,
    column_name TEXT NOT NULL,
    indicator_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    raw_value TEXT NOT NULL,
    yuan_value REAL,
    pdf_page INTEGER,
    pdf_url TEXT,
    version_kind TEXT,
    title TEXT,
    published_at TEXT,
    extracted_at TEXT,
    PRIMARY KEY (code, report_period, source_url, metric, column_name)
);

CREATE TABLE IF NOT EXISTS filing_read_attempt (
    code TEXT NOT NULL,
    report_period TEXT NOT NULL,
    source_url TEXT NOT NULL,
    title TEXT,
    published_at TEXT,
    version_kind TEXT,
    pdf_url TEXT,
    status TEXT NOT NULL,
    failure_reason TEXT,
    pages INTEGER,
    bytes INTEGER,
    confirmed_count INTEGER,
    attempted_at TEXT,
    PRIMARY KEY (code, report_period, source_url)
);

CREATE TABLE IF NOT EXISTS close_report (
    trade_date TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    markdown TEXT NOT NULL,
    PRIMARY KEY (trade_date, batch_id, rule_version)
);

CREATE TABLE IF NOT EXISTS watch_item (
    code TEXT PRIMARY KEY,
    name TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watch_alert (
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT,
    score INTEGER,
    previous_score INTEGER,
    exclusion_reason TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (trade_date, code, batch_id, rule_version)
);

CREATE TABLE IF NOT EXISTS announcement_event (
    code TEXT NOT NULL,
    source_url TEXT NOT NULL,
    title TEXT NOT NULL,
    published_at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    stage TEXT NOT NULL,
    amount_text TEXT,
    quantity_text TEXT,
    event_date TEXT,
    source_name TEXT,
    collected_at TEXT NOT NULL,
    PRIMARY KEY (code, source_url)
);

CREATE TABLE IF NOT EXISTS sector_snapshot (
    trade_date TEXT NOT NULL,
    sector_name TEXT NOT NULL,
    source TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    change_pct REAL,
    sample_count INTEGER,
    high_score_count INTEGER,
    note TEXT,
    PRIMARY KEY (trade_date, sector_name, source)
);

CREATE TABLE IF NOT EXISTS sector_member (
    trade_date TEXT NOT NULL,
    sector_name TEXT NOT NULL,
    source TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    collected_at TEXT NOT NULL,
    PRIMARY KEY (trade_date, sector_name, source, code)
);

CREATE TABLE IF NOT EXISTS watch_notice (
    notice_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT,
    snapshot_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_version (
    version_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rule_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_run (
    version_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (version_id, trade_date, batch_id)
);

CREATE TABLE IF NOT EXISTS paper_account (
    account_id TEXT PRIMARY KEY,
    cash REAL NOT NULL,
    params_json TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_fill (
    fill_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    code TEXT NOT NULL,
    side TEXT NOT NULL,
    shares INTEGER NOT NULL,
    price REAL NOT NULL,
    fee REAL NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_valuation (
    account_id TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    cash REAL NOT NULL,
    market_value REAL NOT NULL,
    equity REAL NOT NULL,
    drawdown REAL,
    positions_json TEXT NOT NULL,
    PRIMARY KEY (account_id, trade_date)
);

CREATE TABLE IF NOT EXISTS research_note (
    note_id TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    batch_id TEXT,
    strategy_version TEXT,
    reason TEXT,
    risk TEXT,
    review_date TEXT,
    created_at TEXT NOT NULL
);
"""


def connect(db_file: Path = DB_FILE) -> sqlite3.Connection:
    db_file.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_file), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=30000")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA synchronous=NORMAL")
    return connection


def initialize(db_file: Path = DB_FILE) -> None:
    connection = connect(db_file)
    try:
        connection.executescript(SCHEMA)
        _ensure_figure_columns(connection)
        connection.commit()
    finally:
        connection.close()


def _ensure_figure_columns(connection: sqlite3.Connection) -> None:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(filing_figure)")}
    if columns and "evidence_pages" not in columns:
        connection.execute("ALTER TABLE filing_figure ADD COLUMN evidence_pages TEXT")


def rows(connection: sqlite3.Connection, sql: str, params=()) -> list:
    return [dict(row) for row in connection.execute(sql, params).fetchall()]
