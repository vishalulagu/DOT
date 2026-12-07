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
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO messages(timestamp,role,author,content) VALUES(?,?,?,?)",
                (int(time.time()), role, author, content),
            )

    def recent_messages(self, limit: int = 40) -> list[dict[str, str]]:
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT role,author,content FROM messages ORDER BY id DESC LIMIT ?",
                (max(1, min(200, limit)),),
            ).fetchall()
        return [
            {"role": r[0], "author": r[1], "content": r[2]}
            for r in reversed(rows)
        ]

    def clear_messages(self) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM messages")
