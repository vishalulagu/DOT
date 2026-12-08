import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import uuid4


class Journal:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as db, db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY, timestamp INTEGER, tool TEXT, args TEXT, result TEXT);
            CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, body TEXT NOT NULL, due INTEGER, notified INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, timestamp INTEGER, role TEXT NOT NULL, author TEXT NOT NULL, content TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
            if "turn_id" not in columns:
                db.execute("ALTER TABLE messages ADD COLUMN turn_id TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS messages_turn ON messages(turn_id)")

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=1)

    def begin(self, name: str, args: dict[str, Any]) -> str:
        ident = uuid4().hex
        # Store field names and safe numeric controls. Paths and document contents stay out of logs.
        summary = {
            k: v
            if type(v) is int and k in {"hwnd", "x", "y", "seconds"}
            else "[redacted]"
            for k, v in args.items()
        }
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO actions VALUES(?,?,?,?,?)",
                (ident, int(time.time()), name, json.dumps(summary), "requested"),
            )
        return ident

    def finish(self, ident: str, result: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute("UPDATE actions SET result=? WHERE id=?", (result, ident))

    def recent(self, offset: int = 0) -> list[tuple[Any, ...]]:
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT timestamp,tool,args,result FROM actions ORDER BY rowid DESC LIMIT 100 OFFSET ?",
                (max(0, offset),),
            ).fetchall()

    def add(self, body: str, seconds: int | None = None) -> None:
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO entries(body,due) VALUES(?,?)",
                (body, int(time.time()) + seconds if seconds else None),
            )

    def notes(self) -> list[str]:
        with closing(self.connect()) as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT body FROM entries WHERE due IS NULL ORDER BY id DESC LIMIT 30"
                )
            ]

    def timers(self) -> list[tuple[str, int]]:
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT body,due FROM entries WHERE due IS NOT NULL AND notified=0 ORDER BY due LIMIT 50"
            ).fetchall()

    def due(self) -> list[str]:
        with closing(self.connect()) as db, db:
            return [
                row[0]
                for row in db.execute(
                    "UPDATE entries SET notified=1 WHERE notified=0 AND due<=? RETURNING body",
                    (int(time.time()),),
                )
            ]

    def add_message(self, role: str, author: str, content: str) -> None:
        self.add_messages([(role, author, content)])

    def add_messages(self, messages: list[tuple[str, str, str]]) -> None:
        timestamp = int(time.time())
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO messages(timestamp,role,author,content) VALUES(?,?,?,?)",
                [(timestamp, *message) for message in messages],
            )

    def recent_messages(self, limit: int = 40) -> list[dict[str, str]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT role,author,content FROM messages ORDER BY id DESC LIMIT ?",
                (max(1, min(200, limit)),),
            ).fetchall()
        return [{"role": r[0], "author": r[1], "content": r[2]} for r in reversed(rows)]

    def conversation_history(self) -> list[dict[str, str]]:
        """Restore complete exchanges, including desktop-only turns from older versions."""
        # Project out local-only output in SQL, before reading any content into memory.
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT id, turn_id, role, CASE WHEN role IN ('user', 'assistant') THEN content END
                FROM messages ORDER BY id DESC LIMIT 200
            """).fetchall()

        exchanges: dict[int | str, str] = {}
        replies: dict[int | str, str] = {}
        legacy_user = 0
        for row_id, turn_id, role, content in reversed(rows):
            if role == "user":
                if turn_id is None:
                    legacy_user = row_id
                exchanges[turn_id or row_id] = content
            elif role == "assistant" and content:
                replies[turn_id or legacy_user] = content
            elif role == "desktop":
                replies.setdefault(
                    turn_id or legacy_user, "Desktop output was displayed locally."
                )
        completed = [key for key in exchanges if key in replies]
        return [
            {"role": role, "content": text}
            for key in completed[-10:]
            for role, text in (("user", exchanges[key]), ("assistant", replies[key]))
        ]

    def save_reply(
        self,
        user: str,
        author: str,
        reply: str,
        *,
        receipt: str | None = None,
        local_output: str | None = None,
    ) -> str:
        """Atomically save an exchange or replace its provisional action receipt."""
        now = int(time.time())
        turn_id = receipt or uuid4().hex
        insert = "INSERT INTO messages(turn_id,timestamp,role,author,content) VALUES(?,?,?,?,?)"
        with closing(self.connect()) as db, db:
            if receipt is None:
                db.execute(insert, (turn_id, now, "user", "YOU", user))
            elif not db.execute(
                "DELETE FROM messages WHERE turn_id=? AND role='assistant'", (turn_id,)
            ).rowcount:
                raise sqlite3.IntegrityError("Conversation was cleared.")
            if local_output is not None:
                db.execute(
                    insert, (turn_id, now, "desktop", "DOT · Desktop", local_output)
                )
            db.execute(insert, (turn_id, now, "assistant", author, reply))
            return turn_id

    def clear_messages(self) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM messages")
