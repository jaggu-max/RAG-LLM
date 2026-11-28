"""SQLite database manager for storing conversations and chat history."""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)


def _get_db_path() -> str:
    db_path = settings.CONVERSATIONS_DB_PATH
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    return db_path


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(_get_db_path())
    conn.row_factory = sqlite3.Row
    return conn


def init_conversation_db() -> None:
    """Initialize conversations and messages SQLite tables."""
    db_path = _get_db_path()
    log.info("Initializing conversation SQLite database at %s", db_path)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                model TEXT,
                answer_type TEXT,
                confidence REAL,
                sources TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversation_attachments (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                content_type TEXT NOT NULL,
                file_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
            );
        """)
        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN sources TEXT;")
        except Exception:
            pass
        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]';")
        except sqlite3.OperationalError:
            pass
        try:
            cursor.execute("ALTER TABLE messages ADD COLUMN semantic_indexed INTEGER NOT NULL DEFAULT 0;")
        except sqlite3.OperationalError:
            pass
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_conv_id ON messages (conversation_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_messages_role_created ON messages (role, created_at);")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_attachments_conv_id ON conversation_attachments (conversation_id);"
        )
        cursor.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS conversation_messages_fts USING fts5(
                message_id UNINDEXED,
                conversation_id UNINDEXED,
                role UNINDEXED,
                content,
                tokenize='porter unicode61'
            );
        """)
        cursor.executescript("""
            CREATE TRIGGER IF NOT EXISTS messages_fts_insert AFTER INSERT ON messages BEGIN
                INSERT INTO conversation_messages_fts (message_id, conversation_id, role, content)
                VALUES (new.id, new.conversation_id, new.role, new.content);
            END;
            CREATE TRIGGER IF NOT EXISTS messages_fts_delete AFTER DELETE ON messages BEGIN
                DELETE FROM conversation_messages_fts WHERE message_id = old.id;
            END;
            CREATE TRIGGER IF NOT EXISTS messages_fts_update AFTER UPDATE OF conversation_id, role, content ON messages BEGIN
                DELETE FROM conversation_messages_fts WHERE message_id = old.id;
                INSERT INTO conversation_messages_fts (message_id, conversation_id, role, content)
                VALUES (new.id, new.conversation_id, new.role, new.content);
            END;
        """)
        cursor.execute("""
            INSERT INTO conversation_messages_fts (message_id, conversation_id, role, content)
            SELECT m.id, m.conversation_id, m.role, m.content
            FROM messages AS m
            WHERE NOT EXISTS (
                SELECT 1
                FROM conversation_messages_fts AS f
                WHERE f.message_id = m.id
            );
        """)
        conn.commit()


def create_conversation(title: str = "New Conversation", conversation_id: Optional[str] = None) -> Dict[str, Any]:
    """Create a new conversation entry."""
    cid = conversation_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (cid, title, now, now)
        )
        conn.commit()
    return {"id": cid, "title": title, "created_at": now, "updated_at": now, "messages": []}


def conversation_exists(conversation_id: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        return row is not None


def update_conversation_title_if_default(conversation_id: str, title: str) -> bool:
    """Keep chat recency current and name an untouched chat from its first image prompt."""
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT title FROM conversations WHERE id = ?",
            (conversation_id,),
        )
        row = cursor.fetchone()
        if not row:
            return False
        if row["title"] == "New Conversation":
            cursor.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title, now, conversation_id),
            )
        else:
            cursor.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        conn.commit()
        return True


def list_conversations() -> List[Dict[str, Any]]:
    """List all conversations ordered by updated_at descending."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC")
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def get_conversation(conversation_id: str) -> Optional[Dict[str, Any]]:
    """Get a conversation by ID along with its full message history."""
    import json
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?", (conversation_id,))
        conv_row = cursor.fetchone()
        if not conv_row:
            return None

        conv = dict(conv_row)
        cursor.execute("""
            SELECT id, conversation_id, role, content, model, answer_type, confidence, sources, attachments, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY created_at ASC, rowid ASC
        """, (conversation_id,))
        msg_rows = cursor.fetchall()
        messages = []
        for r in msg_rows:
            d = dict(r)
            if d.get("sources"):
                try:
                    d["sources"] = json.loads(d["sources"]) if isinstance(d["sources"], str) else d["sources"]
                except Exception:
                    d["sources"] = []
            else:
                d["sources"] = []
            messages.append(d)
        conv["messages"] = messages
        attachment_rows = conn.execute(
            """
            SELECT id, conversation_id, filename, content_type, created_at
            FROM conversation_attachments
            WHERE conversation_id = ?
            ORDER BY created_at ASC
            """,
            (conversation_id,),
        ).fetchall()
        attachments = [_format_attachment(dict(row)) for row in attachment_rows]
        public_attachments = [
            {key: value for key, value in attachment.items() if key != "file_path"}
            for attachment in attachments
        ]
        attachment_by_id = {attachment["id"]: attachment for attachment in public_attachments}
        for message in messages:
            try:
                attachment_ids = json.loads(message.get("attachments") or "[]")
            except (TypeError, json.JSONDecodeError):
                attachment_ids = []
            message["attachments"] = [
                attachment_by_id[attachment_id]
                for attachment_id in attachment_ids
                if attachment_id in attachment_by_id
            ]
        conv["attachments"] = public_attachments
        return conv


def _format_attachment(attachment: Dict[str, Any]) -> Dict[str, Any]:
    attachment["file_url"] = f"/api/chat/attachments/{attachment['id']}/file"
    return attachment


def add_conversation_attachment(
    conversation_id: str,
    filename: str,
    content_type: str,
    file_path: str,
) -> Dict[str, Any]:
    attachment_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO conversation_attachments
                (id, conversation_id, filename, content_type, file_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (attachment_id, conversation_id, filename, content_type, file_path, now),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (now, conversation_id),
        )
        conn.commit()
    return _format_attachment({
        "id": attachment_id,
        "conversation_id": conversation_id,
        "filename": filename,
        "content_type": content_type,
        "created_at": now,
    })


def get_conversation_attachments(
    conversation_id: str,
    attachment_ids: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        if attachment_ids is None:
            rows = conn.execute(
                """
                SELECT id, conversation_id, filename, content_type, file_path, created_at
                FROM conversation_attachments
                WHERE conversation_id = ?
                ORDER BY created_at ASC
                """,
                (conversation_id,),
            ).fetchall()
        elif not attachment_ids:
            return []
        else:
            placeholders = ",".join("?" for _ in attachment_ids)
            rows = conn.execute(
                f"""
                SELECT id, conversation_id, filename, content_type, file_path, created_at
                FROM conversation_attachments
                WHERE conversation_id = ? AND id IN ({placeholders})
                """,
                (conversation_id, *attachment_ids),
            ).fetchall()
        return [_format_attachment(dict(row)) for row in rows]


def get_conversation_attachment(attachment_id: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, conversation_id, filename, content_type, file_path, created_at
            FROM conversation_attachments
            WHERE id = ?
            """,
            (attachment_id,),
        ).fetchone()
        return _format_attachment(dict(row)) if row else None


def delete_conversation_attachment(attachment_id: str) -> Optional[str]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT file_path FROM conversation_attachments WHERE id = ?",
            (attachment_id,),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "DELETE FROM conversation_attachments WHERE id = ?",
            (attachment_id,),
        )
        conn.commit()
        return str(row["file_path"])


def delete_conversation_attachments(conversation_id: str) -> List[str]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT file_path FROM conversation_attachments WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchall()
        conn.execute(
            "DELETE FROM conversation_attachments WHERE conversation_id = ?",
            (conversation_id,),
        )
        conn.commit()
        return [str(row["file_path"]) for row in rows]


def delete_conversation(conversation_id: str) -> bool:
    """Delete a conversation and all its messages."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        cursor.execute(
            "DELETE FROM conversation_attachments WHERE conversation_id = ?",
            (conversation_id,),
        )
        cursor.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        conn.commit()
        return cursor.rowcount > 0


def add_message(
    conversation_id: str,
    role: str,
    content: str,
    model: str = "",
    answer_type: str = "",
    confidence: float = 0.0,
    sources: Optional[Any] = None,
    attachments: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Add a message to a conversation and update the conversation timestamp and title if needed."""
    import json
    msg_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    sources_json = json.dumps(sources) if sources is not None and not isinstance(sources, str) else (sources or "")
    with get_connection() as conn:
        cursor = conn.cursor()
        # Ensure conversation exists
        cursor.execute("SELECT title FROM conversations WHERE id = ?", (conversation_id,))
        row = cursor.fetchone()
        if not row:
            title = content[:35] + "..." if len(content) > 35 else (content or "New Conversation")
            cursor.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (conversation_id, title, now, now)
            )
        else:
            # Update title if it's default
            current_title = row["title"]
            if current_title == "New Conversation" and role == "user" and content:
                new_title = content[:35] + "..." if len(content) > 35 else content
                cursor.execute(
                    "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                    (new_title, now, conversation_id)
                )
            else:
                cursor.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))

        cursor.execute("""
            INSERT INTO messages
                (id, conversation_id, role, content, model, answer_type, confidence, sources, attachments, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            msg_id, conversation_id, role, content, model, answer_type, confidence,
            sources_json, json.dumps(attachments or []), now,
        ))
        conn.commit()

    return {
        "id": msg_id,
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "model": model,
        "answer_type": answer_type,
        "confidence": confidence,
        "created_at": now,
    }


def get_history_page(
    page: int = 1,
    page_size: int = 50,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    conversation_id: Optional[str] = None,
    role: Optional[str] = None,
) -> Dict[str, Any]:
    """Return one chronological page from the local conversation archive."""
    clauses = []
    params: List[Any] = []
    if start_at:
        clauses.append("m.created_at >= ?")
        params.append(start_at)
    if end_at:
        clauses.append("m.created_at < ?")
        params.append(end_at)
    if conversation_id:
        clauses.append("m.conversation_id = ?")
        params.append(conversation_id)
    if role:
        clauses.append("m.role = ?")
        params.append(role)
    where_clause = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    offset = (page - 1) * page_size

    with get_connection() as conn:
        total = conn.execute(
            f"""
            SELECT COUNT(*)
            FROM messages AS m
            {where_clause}
            """,
            params,
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT m.id, m.conversation_id, c.title, m.role, m.content, m.created_at
            FROM messages AS m
            JOIN conversations AS c ON c.id = m.conversation_id
            {where_clause}
            ORDER BY m.created_at ASC, m.rowid ASC
            LIMIT ? OFFSET ?
            """,
            (*params, page_size, offset),
        ).fetchall()
    return {"messages": [dict(row) for row in rows], "total": total}


def search_messages_fts(
    match_query: str,
    limit: int = 50,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    exclude_current: Optional[tuple[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Search stored messages using the conversation archive's FTS index."""
    clauses = ["conversation_messages_fts MATCH ?", "m.role = 'user'"]
    params: List[Any] = [match_query]
    if start_at:
        clauses.append("m.created_at >= ?")
        params.append(start_at)
    if end_at:
        clauses.append("m.created_at < ?")
        params.append(end_at)
    if exclude_current:
        clauses.append("""
            NOT (
                m.conversation_id = ?
                AND m.id = COALESCE((
                    SELECT current_message.id
                    FROM messages AS current_message
                    WHERE current_message.conversation_id = ?
                      AND current_message.role = 'user'
                      AND current_message.content = ?
                    ORDER BY current_message.rowid DESC
                    LIMIT 1
                ), '')
            )
        """)
        params.extend((exclude_current[0], exclude_current[0], exclude_current[1]))

    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT m.id, m.conversation_id, c.title, m.role, m.content, m.created_at,
                   bm25(conversation_messages_fts) AS relevance
            FROM conversation_messages_fts
            JOIN messages AS m ON m.id = conversation_messages_fts.message_id
            JOIN conversations AS c ON c.id = m.conversation_id
            WHERE {' AND '.join(clauses)}
            ORDER BY relevance ASC, m.created_at DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_latest_user_messages(
    limit: int = 10,
    start_at: Optional[str] = None,
    end_at: Optional[str] = None,
    exclude_current: Optional[tuple[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Retrieve original user questions in reverse chronological order."""
    clauses = ["m.role = 'user'"]
    params: List[Any] = []
    if start_at:
        clauses.append("m.created_at >= ?")
        params.append(start_at)
    if end_at:
        clauses.append("m.created_at < ?")
        params.append(end_at)
    if exclude_current:
        clauses.append("""
            NOT (
                m.conversation_id = ?
                AND m.id = COALESCE((
                    SELECT current_message.id
                    FROM messages AS current_message
                    WHERE current_message.conversation_id = ?
                      AND current_message.role = 'user'
                      AND current_message.content = ?
                    ORDER BY current_message.rowid DESC
                    LIMIT 1
                ), '')
            )
        """)
        params.extend((exclude_current[0], exclude_current[0], exclude_current[1]))

    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT m.id, m.conversation_id, c.title, m.content, m.created_at
            FROM messages AS m
            JOIN conversations AS c ON c.id = m.conversation_id
            WHERE {' AND '.join(clauses)}
            ORDER BY m.created_at DESC, m.rowid DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_history_messages_by_ids(message_ids: List[str]) -> List[Dict[str, Any]]:
    """Load archive excerpts and the assistant response following each user message."""
    if not message_ids:
        return []
    placeholders = ",".join("?" for _ in message_ids)
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT m.id, m.conversation_id, c.title, m.role, m.content, m.created_at,
                   assistant.content AS assistant_response,
                   assistant.created_at AS assistant_created_at
            FROM messages AS m
            JOIN conversations AS c ON c.id = m.conversation_id
            LEFT JOIN messages AS assistant ON assistant.rowid = (
                SELECT next_message.rowid
                FROM messages AS next_message
                WHERE next_message.conversation_id = m.conversation_id
                  AND next_message.role = 'assistant'
                  AND next_message.rowid > m.rowid
                  AND NOT EXISTS (
                      SELECT 1
                      FROM messages AS intervening_user
                      WHERE intervening_user.conversation_id = m.conversation_id
                        AND intervening_user.role = 'user'
                        AND intervening_user.rowid > m.rowid
                        AND intervening_user.rowid < next_message.rowid
                  )
                ORDER BY next_message.rowid ASC
                LIMIT 1
            )
            WHERE m.id IN ({placeholders}) AND m.role = 'user'
            """,
            message_ids,
        ).fetchall()
    by_id = {row["id"]: dict(row) for row in rows}
    return [by_id[message_id] for message_id in message_ids if message_id in by_id]


def get_current_user_message_id(conversation_id: str, content: str) -> Optional[str]:
    """Find the newest stored copy of the active request so it is not recalled as history."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id FROM messages
            WHERE conversation_id = ? AND role = 'user' AND content = ?
            ORDER BY rowid DESC
            LIMIT 1
            """,
            (conversation_id, content),
        ).fetchone()
    return str(row["id"]) if row else None


def get_pending_history_messages(limit: int = 64) -> List[Dict[str, Any]]:
    """Load unindexed user messages for the secondary semantic search index."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, conversation_id, content, created_at
            FROM messages
            WHERE role = 'user' AND semantic_indexed = 0
            ORDER BY rowid ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_history_messages_indexed(message_ids: List[str]) -> None:
    if not message_ids:
        return
    placeholders = ",".join("?" for _ in message_ids)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE messages SET semantic_indexed = 1 WHERE id IN ({placeholders})",
            message_ids,
        )
        conn.commit()


def get_recent_messages(conversation_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Retrieve the most recent N messages for conversation context."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT role, content
            FROM (
                SELECT role, content, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY created_at DESC
                LIMIT ?
            )
            ORDER BY created_at ASC
        """, (conversation_id, limit))
        rows = cursor.fetchall()
        return [dict(r) for r in rows]
