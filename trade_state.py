import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path


class TradeState:
    """
    Idempotency layer using SQLite to prevent duplicate trade execution.
    Ensures that a specific signal (symbol, timeframe, candle_timestamp)
    is only processed once.

    BUG-FIX-01: Added WAL journal mode and connection timeout to prevent
    "database is locked" errors under concurrent access (TD-01 / multiple
    execution_server instances sharing the same DB file).

    BUG-FIX-02: All datetime stamps are now stored in UTC (timezone-aware).
    Previously used datetime.now() which returns naive local time on Windows.
    """

    _CONNECT_TIMEOUT = 10  # seconds to wait for a lock before raising

    def __init__(self, db_path="trade_state.db"):
        if db_path == "trade_state.db":
            base_dir = Path(__file__).parent
            self.db_path = str(base_dir / "trade_state.db")
        else:
            self.db_path = db_path
        self._init_db()
        self.lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        """Open a connection with WAL mode and a generous lock timeout."""
        conn = sqlite3.connect(self.db_path, timeout=self._CONNECT_TIMEOUT)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL; faster than FULL
        return conn

    def _now_utc(self) -> str:
        """Return current time as UTC ISO-8601 string (always UTC, never local)."""
        return datetime.now(timezone.utc).isoformat()

    def _init_db(self):
        conn = self._connect()
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS processed_signals (
                    signal_id TEXT PRIMARY KEY,
                    symbol TEXT,
                    timeframe TEXT,
                    timestamp REAL,
                    status TEXT,
                    processed_at DATETIME
                )
            """)
            cursor = conn.execute("PRAGMA table_info(processed_signals)")
            columns = [col[1] for col in cursor.fetchall()]
            cursor.close()
            if "order_comment" not in columns:
                conn.execute("ALTER TABLE processed_signals ADD COLUMN order_comment TEXT")
            conn.commit()
        finally:
            conn.close()

    def try_lock_signal(self, signal_id: str, symbol: str, timeframe: str, timestamp: float) -> bool:
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO processed_signals "
                    "(signal_id, symbol, timeframe, timestamp, status, processed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (signal_id, symbol, timeframe, timestamp, "processed", self._now_utc())
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
            finally:
                conn.close()

    def mark_pending(self, signal_id: str, symbol: str, timeframe: str, timestamp: float) -> bool:
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO processed_signals "
                    "(signal_id, symbol, timeframe, timestamp, status, processed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (signal_id, symbol, timeframe, timestamp, "pending", self._now_utc())
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
            finally:
                conn.close()

    def mark_processed(self, signal_id: str, order_comment: str = None):
        with self.lock:
            conn = self._connect()
            try:
                if order_comment:
                    conn.execute(
                        "UPDATE processed_signals SET status = 'processed', order_comment = ? "
                        "WHERE signal_id = ?",
                        (order_comment, signal_id)
                    )
                else:
                    conn.execute(
                        "UPDATE processed_signals SET status = 'processed' WHERE signal_id = ?",
                        (signal_id,)
                    )
                conn.commit()
            finally:
                conn.close()

    def get_signal_comment(self, signal_id: str) -> str:
        with self.lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "SELECT order_comment FROM processed_signals WHERE signal_id = ?",
                    (signal_id,)
                )
                row = cursor.fetchone()
                cursor.close()
                return row[0] if row else None
            finally:
                conn.close()

    def check_comment_collision(self, comment: str, signal_id: str) -> bool:
        with self.lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "SELECT signal_id FROM processed_signals "
                    "WHERE order_comment = ? AND signal_id != ?",
                    (comment, signal_id)
                )
                row = cursor.fetchone()
                cursor.close()
                return row is not None
            except sqlite3.OperationalError:
                return False
            finally:
                conn.close()

    def reconcile_pending_signals(self, broker_callback):
        with self.lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "SELECT signal_id FROM processed_signals WHERE status = 'pending'"
                )
                pending = [row[0] for row in cursor.fetchall()]
                cursor.close()

                for sid in pending:
                    try:
                        result = broker_callback(sid)
                        if result is True:
                            conn.execute(
                                "UPDATE processed_signals SET status = 'processed' "
                                "WHERE signal_id = ?",
                                (sid,)
                            )
                        elif result is False:
                            conn.execute(
                                "DELETE FROM processed_signals WHERE signal_id = ?",
                                (sid,)
                            )
                    except Exception:
                        continue
                conn.commit()
            finally:
                conn.close()
