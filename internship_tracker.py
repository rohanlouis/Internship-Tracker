from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import streamlit as st

try:
    from openai import OpenAI
except Exception:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment]


st.set_page_config(page_title="Internship Tracker", page_icon="💼", layout="wide")

APP_TITLE = "Internship Tracker"
DB_PATH = Path(__file__).with_name("internships.db")
STATUS_OPTIONS = [
    "Wishlist",
    "Applied",
    "Assessment",
    "Interview",
    "Final Round",
    "Rejected",
    "Offer",
    "Accepted",
]
QUESTION_TYPES = ["Behavioral", "Technical", "PM"]
REMINDER_TYPES = ["Deadline", "Follow-up", "Interview", "New internship alert"]


# -----------------------------
# Data models
# -----------------------------


@dataclass
class User:
    id: int
    email: str
    created_at: str


@dataclass
class Profile:
    user_id: int
    display_name: str
    bio: str | None
    target_role: str | None
    resume_version: str | None
    dark_mode: int
    created_at: str
    updated_at: str


@dataclass
class Internship:
    id: int
    user_id: int
    company_name: str
    role_title: str
    location: str | None
    application_link: str | None
    deadline: str | None
    date_applied: str | None
    status: str
    notes: str | None
    recruiter_name: str | None
    recruiter_contact: str | None
    salary: str | None
    created_at: str
    updated_at: str


@dataclass
class Reminder:
    id: int
    internship_id: int
    reminder_type: str
    reminder_date: str
    completed: int
    notes: str | None
    created_at: str


@dataclass
class InterviewQuestion:
    id: int
    internship_id: int
    question_type: str
    question_text: str
    answer_notes: str | None
    created_at: str


@dataclass
class CompanyNote:
    id: int
    internship_id: int
    note_text: str
    created_at: str


@dataclass
class Activity:
    id: int
    internship_id: int | None
    action: str
    details: str | None
    created_at: str


@dataclass
class AIResult:
    id: int
    internship_id: int | None
    prompt_type: str
    input_text: str
    output_json: str
    created_at: str


# -----------------------------
# Utilities
# -----------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today_iso() -> str:
    return date.today().isoformat()


def money_fmt(value: str | None) -> str:
    return value or "Not set"


def short(value: str | None, limit: int = 80) -> str:
    if not value:
        return ""
    return value if len(value) <= limit else value[: limit - 1] + "…"


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    return secrets.compare_digest(hash_password(password, salt), stored)


def table_to_csv(rows: list[dict[str, Any]]) -> bytes:
    if not rows:
        return b""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


# -----------------------------
# Database
# -----------------------------


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            create table if not exists users (
              id integer primary key autoincrement,
              email text not null unique,
              password_hash text not null,
              created_at text not null
            );

            create table if not exists profiles (
              user_id integer primary key,
              display_name text not null,
              bio text,
              target_role text,
              resume_version text,
              dark_mode integer not null default 0,
              created_at text not null,
              updated_at text not null,
              foreign key(user_id) references users(id) on delete cascade
            );

            create table if not exists internships (
              id integer primary key autoincrement,
              user_id integer not null,
              company_name text not null,
              role_title text not null,
              location text,
              application_link text,
              deadline text,
              date_applied text,
              status text not null,
              notes text,
              recruiter_name text,
              recruiter_contact text,
              salary text,
              created_at text not null,
              updated_at text not null,
              foreign key(user_id) references users(id) on delete cascade
            );

            create table if not exists reminders (
              id integer primary key autoincrement,
              internship_id integer not null,
              reminder_type text not null,
              reminder_date text not null,
              completed integer not null default 0,
              notes text,
              created_at text not null,
              foreign key(internship_id) references internships(id) on delete cascade
            );

            create table if not exists interview_questions (
              id integer primary key autoincrement,
              internship_id integer not null,
              question_type text not null,
              question_text text not null,
              answer_notes text,
              created_at text not null,
              foreign key(internship_id) references internships(id) on delete cascade
            );

            create table if not exists company_notes (
              id integer primary key autoincrement,
              internship_id integer not null,
              note_text text not null,
              created_at text not null,
              foreign key(internship_id) references internships(id) on delete cascade
            );

            create table if not exists activity_log (
              id integer primary key autoincrement,
              user_id integer not null,
              internship_id integer,
              action text not null,
              details text,
              created_at text not null,
              foreign key(user_id) references users(id) on delete cascade,
              foreign key(internship_id) references internships(id) on delete cascade
            );

            create table if not exists ai_results (
              id integer primary key autoincrement,
              internship_id integer,
              prompt_type text not null,
              input_text text not null,
              output_json text not null,
              created_at text not null,
              foreign key(internship_id) references internships(id) on delete cascade
            );
            """
        )
        conn.commit()
    migrate_legacy_internships()


def migrate_legacy_internships() -> None:
    with get_conn() as conn:
        columns = {row["name"] for row in conn.execute("pragma table_info(internships)").fetchall()}
        if "user_id" in columns:
            return

        # Preserve existing internship rows by attaching them to the demo account.
        demo_email = "demo@local"
        demo_password = hash_password("demo1234")
        demo_user = conn.execute("select id from users where email = ?", (demo_email,)).fetchone()
        if demo_user is None:
            cursor = conn.execute(
                "insert into users (email, password_hash, created_at) values (?, ?, ?)",
                (demo_email, demo_password, now_iso()),
            )
            demo_user_id = int(cursor.lastrowid)
            conn.execute(
                """
                insert into profiles (user_id, display_name, bio, target_role, resume_version, dark_mode, created_at, updated_at)
                values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (demo_user_id, "Demo User", "", "", "", 0, now_iso(), now_iso()),
            )
        else:
            demo_user_id = int(demo_user["id"])

        conn.execute("alter table internships rename to internships_legacy")
        conn.execute(
            """
            create table internships (
              id integer primary key autoincrement,
              user_id integer not null,
              company_name text not null,
              role_title text not null,
              location text,
              application_link text,
              deadline text,
              date_applied text,
              status text not null,
              notes text,
              recruiter_name text,
              recruiter_contact text,
              salary text,
              created_at text not null,
              updated_at text not null,
              foreign key(user_id) references users(id) on delete cascade
            )
            """
        )
        legacy_rows = conn.execute("select * from internships_legacy").fetchall()
        for row in legacy_rows:
            conn.execute(
                """
                insert into internships (
                  id, user_id, company_name, role_title, location, application_link, deadline,
                  date_applied, status, notes, recruiter_name, recruiter_contact, salary,
                  created_at, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    demo_user_id,
                    row["company_name"],
                    row["role_title"],
                    row["location"] if "location" in row.keys() else None,
                    row["application_link"] if "application_link" in row.keys() else None,
                    row["deadline"],
                    row["date_applied"] if "date_applied" in row.keys() else None,
                    row["status"],
                    row["notes"],
                    row["recruiter_name"] if "recruiter_name" in row.keys() else None,
                    row["recruiter_contact"] if "recruiter_contact" in row.keys() else None,
                    row["salary"] if "salary" in row.keys() else None,
                    row["created_at"],
                    row["updated_at"],
                ),
            )
        conn.execute("drop table internships_legacy")
        conn.commit()


def q(sql: str, params: tuple[Any, ...] = (), *, fetch: str | None = None) -> Any:
    with get_conn() as conn:
        cur = conn.execute(sql, params)
        if fetch == "one":
            return cur.fetchone()
        if fetch == "all":
            return cur.fetchall()
        conn.commit()
        return cur.lastrowid


def row_to_user(row: sqlite3.Row | None) -> User | None:
    if row is None:
        return None
    return User(id=row["id"], email=row["email"], created_at=row["created_at"])


def row_to_profile(row: sqlite3.Row | None) -> Profile | None:
    if row is None:
        return None
    return Profile(
        user_id=row["user_id"],
        display_name=row["display_name"],
        bio=row["bio"],
        target_role=row["target_role"],
        resume_version=row["resume_version"],
        dark_mode=row["dark_mode"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_internship(row: sqlite3.Row) -> Internship:
    return Internship(
        id=row["id"],
        user_id=row["user_id"],
        company_name=row["company_name"],
        role_title=row["role_title"],
        location=row["location"],
        application_link=row["application_link"],
        deadline=row["deadline"],
        date_applied=row["date_applied"],
        status=row["status"],
        notes=row["notes"],
        recruiter_name=row["recruiter_name"],
        recruiter_contact=row["recruiter_contact"],
        salary=row["salary"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_reminder(row: sqlite3.Row) -> Reminder:
    return Reminder(
        id=row["id"],
        internship_id=row["internship_id"],
        reminder_type=row["reminder_type"],
        reminder_date=row["reminder_date"],
        completed=row["completed"],
        notes=row["notes"],
        created_at=row["created_at"],
    )


def row_to_question(row: sqlite3.Row) -> InterviewQuestion:
    return InterviewQuestion(
        id=row["id"],
        internship_id=row["internship_id"],
        question_type=row["question_type"],
        question_text=row["question_text"],
        answer_notes=row["answer_notes"],
        created_at=row["created_at"],
    )


def row_to_note(row: sqlite3.Row) -> CompanyNote:
    return CompanyNote(id=row["id"], internship_id=row["internship_id"], note_text=row["note_text"], created_at=row["created_at"])


def row_to_activity(row: sqlite3.Row) -> Activity:
    return Activity(
        id=row["id"],
        internship_id=row["internship_id"],
        action=row["action"],
        details=row["details"],
        created_at=row["created_at"],
    )


def row_to_ai_result(row: sqlite3.Row) -> AIResult:
    return AIResult(
        id=row["id"],
        internship_id=row["internship_id"],
        prompt_type=row["prompt_type"],
        input_text=row["input_text"],
        output_json=row["output_json"],
        created_at=row["created_at"],
    )


# -----------------------------
# Auth
# -----------------------------


def get_user_by_email(email: str) -> User | None:
    return row_to_user(q("select * from users where email = ?", (email.lower().strip(),), fetch="one"))


def get_user_by_id(user_id: int) -> User | None:
    return row_to_user(q("select * from users where id = ?", (user_id,), fetch="one"))


def ensure_profile(user_id: int, email: str) -> Profile:
    profile = row_to_profile(q("select * from profiles where user_id = ?", (user_id,), fetch="one"))
    if profile:
        return profile
    q(
        """
        insert into profiles (user_id, display_name, bio, target_role, resume_version, dark_mode, created_at, updated_at)
        values (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, email.split("@")[0], "", "", "", 0, now_iso(), now_iso()),
    )
    return row_to_profile(q("select * from profiles where user_id = ?", (user_id,), fetch="one"))  # type: ignore[return-value]


def signup(email: str, password: str, display_name: str) -> tuple[bool, str]:
    if not email.strip() or not password:
        return False, "Email and password are required."
    if get_user_by_email(email):
        return False, "An account with that email already exists."
    user_id = q(
        "insert into users (email, password_hash, created_at) values (?, ?, ?)",
        (email.lower().strip(), hash_password(password), now_iso()),
    )
    q(
        """
        insert into profiles (user_id, display_name, bio, target_role, resume_version, dark_mode, created_at, updated_at)
        values (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, display_name.strip() or email.split("@")[0], "", "", "", 0, now_iso(), now_iso()),
    )
    st.session_state["user_id"] = user_id
    return True, "Account created. You can log in now."


def login(email: str, password: str) -> tuple[bool, str]:
    user_row = q("select * from users where email = ?", (email.lower().strip(),), fetch="one")
    if not user_row:
        return False, "No account found for that email."
    if not verify_password(password, user_row["password_hash"]):
        return False, "Incorrect password."
    st.session_state["user_id"] = user_row["id"]
    return True, "Logged in."


def logout() -> None:
    st.session_state.pop("user_id", None)
    st.session_state.pop("selected_internship_id", None)


def current_user() -> User | None:
    user_id = st.session_state.get("user_id")
    if not user_id:
        return None
    return get_user_by_id(int(user_id))


def current_profile() -> Profile | None:
    user = current_user()
    if not user:
        return None
    return ensure_profile(user.id, user.email)


# -----------------------------
# CRUD helpers
# -----------------------------


def log_activity(user_id: int, action: str, internship_id: int | None = None, details: str | None = None) -> None:
    q(
        "insert into activity_log (user_id, internship_id, action, details, created_at) values (?, ?, ?, ?, ?)",
        (user_id, internship_id, action, details, now_iso()),
    )


def add_default_reminders(internship_id: int, deadline: str | None, follow_up_date: str | None) -> None:
    if deadline:
        q(
            """
            insert into reminders (internship_id, reminder_type, reminder_date, completed, notes, created_at)
            values (?, ?, ?, 0, ?, ?)
            """,
            (internship_id, "Deadline", deadline, "Application deadline", now_iso()),
        )
    if follow_up_date:
        q(
            """
            insert into reminders (internship_id, reminder_type, reminder_date, completed, notes, created_at)
            values (?, ?, ?, 0, ?, ?)
            """,
            (internship_id, "Follow-up", follow_up_date, "Follow-up reminder", now_iso()),
        )


def add_internship(user_id: int, payload: dict[str, Any]) -> int:
    internship_id = q(
        """
        insert into internships (
          user_id, company_name, role_title, location, application_link, deadline, date_applied,
          status, notes, recruiter_name, recruiter_contact, salary, created_at, updated_at
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            payload["company_name"],
            payload["role_title"],
            payload.get("location"),
            payload.get("application_link"),
            payload.get("deadline"),
            payload.get("date_applied"),
            payload.get("status", "Wishlist"),
            payload.get("notes"),
            payload.get("recruiter_name"),
            payload.get("recruiter_contact"),
            payload.get("salary"),
            now_iso(),
            now_iso(),
        ),
    )
    add_default_reminders(int(internship_id), payload.get("deadline"), payload.get("follow_up_date"))
    log_activity(user_id, "Added internship", int(internship_id), f"{payload['company_name']} - {payload['role_title']}")
    return int(internship_id)


def update_internship(user_id: int, internship_id: int, payload: dict[str, Any]) -> None:
    q(
        """
        update internships
        set company_name = ?, role_title = ?, location = ?, application_link = ?, deadline = ?,
            date_applied = ?, status = ?, notes = ?, recruiter_name = ?, recruiter_contact = ?,
            salary = ?, updated_at = ?
        where id = ? and user_id = ?
        """,
        (
            payload["company_name"],
            payload["role_title"],
            payload.get("location"),
            payload.get("application_link"),
            payload.get("deadline"),
            payload.get("date_applied"),
            payload.get("status", "Wishlist"),
            payload.get("notes"),
            payload.get("recruiter_name"),
            payload.get("recruiter_contact"),
            payload.get("salary"),
            now_iso(),
            internship_id,
            user_id,
        ),
    )
    # Refresh reminder dates by deleting old auto reminders and recreating them.
    q("delete from reminders where internship_id = ?", (internship_id,))
    add_default_reminders(internship_id, payload.get("deadline"), payload.get("follow_up_date"))
    log_activity(user_id, "Updated internship", internship_id, f"{payload['company_name']} - {payload['role_title']}")


def delete_internship(user_id: int, internship_id: int) -> None:
    internship = get_internship(user_id, internship_id)
    q("delete from internships where id = ? and user_id = ?", (internship_id, user_id))
    log_activity(user_id, "Deleted internship", internship_id, internship.company_name if internship else None)


def update_status(user_id: int, internship_id: int, status: str) -> None:
    q(
        "update internships set status = ?, updated_at = ? where id = ? and user_id = ?",
        (status, now_iso(), internship_id, user_id),
    )
    log_activity(user_id, "Updated status", internship_id, f"Status set to {status}")


def get_internships(user_id: int) -> list[Internship]:
    rows = q(
        "select * from internships where user_id = ? order by coalesce(deadline, '9999-12-31'), updated_at desc",
        (user_id,),
        fetch="all",
    )
    return [row_to_internship(row) for row in rows]


def get_internship(user_id: int, internship_id: int) -> Internship | None:
    row = q("select * from internships where id = ? and user_id = ?", (internship_id, user_id), fetch="one")
    return row_to_internship(row) if row else None


def get_counts(user_id: int) -> dict[str, int]:
    counts = {status: 0 for status in STATUS_OPTIONS}
    counts["total"] = 0
    for internship in get_internships(user_id):
        counts["total"] += 1
        if internship.status in counts:
            counts[internship.status] += 1
    return counts


def get_upcoming_deadlines(user_id: int, limit: int = 7) -> list[Internship]:
    today = today_iso()
    internships = [i for i in get_internships(user_id) if i.deadline and i.deadline >= today]
    return internships[:limit]


def get_recent_activity(user_id: int, limit: int = 10) -> list[Activity]:
    rows = q(
        "select * from activity_log where user_id = ? order by created_at desc limit ?",
        (user_id, limit),
        fetch="all",
    )
    return [row_to_activity(row) for row in rows]


def get_new_internships(user_id: int, limit_days: int = 2) -> list[Internship]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=limit_days)
    internships = []
    for internship in get_internships(user_id):
        try:
            created = datetime.fromisoformat(internship.created_at)
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            else:
                created = created.astimezone(timezone.utc)
        except ValueError:
            continue
        if created >= cutoff:
            internships.append(internship)
    return internships


def get_reminders(user_id: int) -> list[tuple[Reminder, Internship | None]]:
    rows = q(
        """
        select r.*, i.user_id
        from reminders r
        join internships i on i.id = r.internship_id
        where i.user_id = ?
        order by r.completed asc, r.reminder_date asc
        """,
        (user_id,),
        fetch="all",
    )
    result: list[tuple[Reminder, Internship | None]] = []
    for row in rows:
        rem = row_to_reminder(row)
        internship = get_internship(user_id, rem.internship_id)
        result.append((rem, internship))
    return result


def add_reminder(user_id: int, internship_id: int, reminder_type: str, reminder_date: str, notes: str | None) -> None:
    q(
        """
        insert into reminders (internship_id, reminder_type, reminder_date, completed, notes, created_at)
        values (?, ?, ?, 0, ?, ?)
        """,
        (internship_id, reminder_type, reminder_date, notes, now_iso()),
    )
    log_activity(user_id, "Added reminder", internship_id, f"{reminder_type} on {reminder_date}")


def toggle_reminder(user_id: int, reminder_id: int, completed: int) -> None:
    q("update reminders set completed = ? where id = ?", (completed, reminder_id))
    log_activity(user_id, "Updated reminder", None, f"Reminder {reminder_id} marked {'done' if completed else 'open'}")


def delete_reminder(user_id: int, reminder_id: int) -> None:
    q("delete from reminders where id = ?", (reminder_id,))
    log_activity(user_id, "Deleted reminder", None, f"Reminder {reminder_id} deleted")


def get_questions(user_id: int, internship_id: int) -> list[InterviewQuestion]:
    internship = get_internship(user_id, internship_id)
    if not internship:
        return []
    rows = q("select * from interview_questions where internship_id = ? order by created_at desc", (internship_id,), fetch="all")
    return [row_to_question(row) for row in rows]


def add_question(user_id: int, internship_id: int, question_type: str, question_text: str, answer_notes: str | None) -> None:
    q(
        """
        insert into interview_questions (internship_id, question_type, question_text, answer_notes, created_at)
        values (?, ?, ?, ?, ?)
        """,
        (internship_id, question_type, question_text, answer_notes, now_iso()),
    )
    log_activity(user_id, "Added interview question", internship_id, question_type)


def delete_question(user_id: int, question_id: int) -> None:
    q("delete from interview_questions where id = ?", (question_id,))
    log_activity(user_id, "Deleted interview question", None, f"Question {question_id} deleted")


def get_company_notes(user_id: int, internship_id: int) -> list[CompanyNote]:
    rows = q("select * from company_notes where internship_id = ? order by created_at desc", (internship_id,), fetch="all")
    return [row_to_note(row) for row in rows]


def add_company_note(user_id: int, internship_id: int, note_text: str) -> None:
    q("insert into company_notes (internship_id, note_text, created_at) values (?, ?, ?)", (internship_id, note_text, now_iso()))
    log_activity(user_id, "Added company note", internship_id, short(note_text, 60))


def delete_company_note(user_id: int, note_id: int) -> None:
    q("delete from company_notes where id = ?", (note_id,))
    log_activity(user_id, "Deleted company note", None, f"Note {note_id} deleted")


def save_ai_result(user_id: int, internship_id: int | None, prompt_type: str, input_text: str, output: dict[str, Any]) -> None:
    q(
        "insert into ai_results (internship_id, prompt_type, input_text, output_json, created_at) values (?, ?, ?, ?, ?)",
        (internship_id, prompt_type, input_text, json.dumps(output), now_iso()),
    )
    log_activity(user_id, f"Ran AI: {prompt_type}", internship_id, short(input_text, 60))


def get_ai_results(user_id: int, internship_id: int | None = None) -> list[AIResult]:
    if internship_id is None:
        rows = q("select * from ai_results order by created_at desc", fetch="all")
    else:
        rows = q("select * from ai_results where internship_id = ? order by created_at desc", (internship_id,), fetch="all")
    return [row_to_ai_result(row) for row in rows]


def create_demo_account() -> tuple[bool, str]:
    email = "demo@local"
    existing = get_user_by_email(email)
    if existing:
        q("update users set password_hash = ? where email = ?", (hash_password("demo1234"), email))
        st.session_state["user_id"] = existing.id
        return True, "Signed in as demo user."
    ok, msg = signup(email, "demo1234", "Demo User")
    if ok:
        user = get_user_by_email(email)
        if user:
            st.session_state["user_id"] = user.id
    return ok, msg


# -----------------------------
# AI helpers
# -----------------------------


def tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-zA-Z][a-zA-Z0-9+/.-]+", text.lower())
    stop = {"the", "and", "for", "with", "that", "you", "your", "this", "are", "will", "our", "from", "role"}
    return {token for token in tokens if token not in stop and len(token) > 2}


def heuristic_summary(job_description: str) -> dict[str, Any]:
    skill_bank = [
        "React", "TypeScript", "JavaScript", "Python", "SQL", "Docker", "CI/CD", "AWS",
        "Figma", "Git", "REST APIs", "Node.js", "Next.js", "Flask", "Django", "Kubernetes",
        "Testing", "Analytics", "Communication", "Leadership", "Product thinking",
    ]
    lower = job_description.lower()
    matched = [skill for skill in skill_bank if skill.lower() in lower]
    if not matched:
        matched = ["Problem solving", "Communication", "Teamwork"]
    missing = [skill for skill in ["React", "TypeScript", "Docker", "CI/CD", "SQL", "Python"] if skill not in matched]
    deadline_match = re.search(
        r"\b(?:deadline|apply by|applications? close|due)\b.*?(?:\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2})",
        lower,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if "frontend" in lower or "react" in lower:
        summary = "Frontend-heavy role. Strong UI and collaboration examples will help."
    elif "data" in lower or "analytics" in lower:
        summary = "Data-oriented role. SQL, analysis, and insight storytelling matter most."
    elif "product" in lower:
        summary = "Product-oriented role. Emphasize tradeoffs, user thinking, and collaboration."
    else:
        summary = "Solid match if you can show impact, ownership, and clear communication."
    return {
        "fit_score": min(95, max(45, 60 + len(matched) * 6 - len(missing) * 4)),
        "fit_summary": summary,
        "key_skills": matched[:6],
        "missing_skills": missing[:6],
        "deadline": deadline_match.group(0).strip() if deadline_match else "Not found in the posting",
    }


def openai_summary(job_description: str) -> dict[str, Any] | None:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or OpenAI is None:
        return None
    try:
        client = OpenAI(api_key=api_key)
        response = client.responses.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            input=(
                "Summarize this internship posting for a student tracker. "
                "Return strict JSON with keys fit_score (0-100 integer), fit_summary, key_skills, missing_skills, deadline.\n\n"
                + job_description
            ),
        )
        raw_text = response.output_text.strip()
        data = json.loads(raw_text)
        return {
            "fit_score": int(data.get("fit_score", 0)),
            "fit_summary": str(data.get("fit_summary", "")) or "AI summary unavailable.",
            "key_skills": data.get("key_skills", []) if isinstance(data.get("key_skills"), list) else [],
            "missing_skills": data.get("missing_skills", []) if isinstance(data.get("missing_skills"), list) else [],
            "deadline": data.get("deadline") or "Not found in the posting",
        }
    except Exception:
        return None


def summarize_job_description(job_description: str) -> dict[str, Any]:
    return openai_summary(job_description) or heuristic_summary(job_description)


def generate_cover_letter(company_name: str, role_title: str, job_description: str, profile: Profile | None) -> str:
    display_name = profile.display_name if profile else "Applicant"
    target_role = profile.target_role if profile and profile.target_role else role_title
    if OpenAI and os.getenv("OPENAI_API_KEY"):
        try:
            client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
            response = client.responses.create(
                model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
                input=(
                    f"Write a concise internship cover letter for {display_name} applying to {company_name} "
                    f"for {role_title}. Use this profile target role: {target_role}.\n\nJob description:\n{job_description}"
                ),
            )
            return response.output_text.strip()
        except Exception:
            pass
    return (
        f"Dear {company_name} hiring team,\n\n"
        f"I’m excited to apply for the {role_title} role. My experience aligns well with this opportunity, "
        f"and I’m especially interested in contributing to work that values ownership, collaboration, and measurable impact.\n\n"
        f"Best,\n{display_name}"
    )


def generate_interview_questions(job_description: str, role_title: str) -> list[str]:
    base = [
        f"Tell me about yourself for this {role_title} role.",
        "Describe a time you handled ambiguity.",
        "What project are you most proud of and why?",
        "How do you prioritize when everything feels important?",
    ]
    lower = job_description.lower()
    if "react" in lower or "frontend" in lower:
        base.extend(["How do you structure a frontend component?", "How would you improve performance in a UI-heavy app?"])
    if "data" in lower or "sql" in lower:
        base.extend(["How do you validate data quality?", "How would you analyze a drop in conversion?"])
    if "product" in lower:
        base.extend(["How do you balance user needs and engineering constraints?", "Tell me about a tradeoff you made."])
    return base[:8]


def generate_resume_match(resume_text: str, job_description: str) -> dict[str, Any]:
    resume_tokens = tokenize(resume_text)
    job_tokens = tokenize(job_description)
    overlap = sorted(resume_tokens & job_tokens)
    missing = sorted(job_tokens - resume_tokens)
    score = min(98, 35 + len(overlap) * 5)
    if not resume_text.strip():
        score = 0
    return {
        "score": score,
        "matching_terms": overlap[:12],
        "missing_terms": missing[:12],
        "summary": "The more overlap you build into the resume, the stronger the match score gets." if resume_text.strip() else "Paste your resume text to compute a match score.",
    }


# -----------------------------
# Theme / UI helpers
# -----------------------------


def apply_theme(dark: bool) -> None:
    st.markdown(
        """
        <style>
        :root {
          color-scheme: light;
        }
        .stApp {
          background: radial-gradient(circle at top left, rgba(26, 77, 255, 0.08), transparent 30%), #f5f7fb;
          color: #111111 !important;
        }
        .stApp, .stApp * {
          color: #111111;
        }
        section[data-testid="stSidebar"] {
          background: linear-gradient(180deg, #ffffff 0%, #eef3fa 100%) !important;
          border-right: 1px solid #d7dde7 !important;
        }
        section[data-testid="stSidebar"] * {
          color: #111111 !important;
        }
        section[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
          padding-top: 1rem;
        }
        .sidebar-brand {
          margin: 0 0 1rem;
          padding: 1rem 1rem 0.9rem;
          border-radius: 1.25rem;
          background: linear-gradient(135deg, #111827 0%, #374151 100%) !important;
          box-shadow: 0 16px 30px rgba(15, 23, 42, 0.12);
        }
        .sidebar-brand, .sidebar-brand * {
          color: #ffffff !important;
        }
        .sidebar-brand-title {
          margin: 0;
          font-size: 1.05rem;
          line-height: 1.15;
          font-weight: 800;
        }
        .sidebar-brand-subtitle {
          margin: 0.4rem 0 0;
          color: rgba(255, 255, 255, 0.78) !important;
          font-size: 0.88rem;
        }
        .sidebar-nav-label {
          margin: 1rem 0 0.5rem;
          color: #667085 !important;
          font-size: 0.72rem;
          font-weight: 800;
          letter-spacing: 0.12em;
          text-transform: uppercase;
        }
        section[data-testid="stSidebar"] .stRadio > div,
        section[data-testid="stSidebar"] .stRadio [role="radiogroup"] {
          gap: 0.45rem !important;
        }
        section[data-testid="stSidebar"] .stRadio label {
          display: block;
          margin: 0;
          padding: 0.2rem 0.15rem;
          border-radius: 0.95rem;
          font-weight: 600 !important;
          transition: background 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
        }
        section[data-testid="stSidebar"] .stRadio label:hover {
          background: rgba(15, 23, 42, 0.05);
        }
        section[data-testid="stSidebar"] .stRadio label:has(input:checked) {
          background: linear-gradient(135deg, rgba(37, 99, 235, 0.12), rgba(59, 130, 246, 0.18));
          box-shadow: inset 0 0 0 1px rgba(37, 99, 235, 0.26);
        }
        section[data-testid="stSidebar"] button,
        section[data-testid="stSidebar"] [aria-label*="sidebar"],
        section[data-testid="stSidebar"] [title*="sidebar"],
        section[data-testid="stSidebar"] [title*="Sidebar"],
        section[data-testid="stSidebar"] [data-testid="collapsedControl"],
        section[data-testid="stSidebar"] [data-testid="collapsedControl"] button {
          background: #ffffff !important;
          color: #111111 !important;
          border: 1px solid #d0d7e2 !important;
          box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        }
        section[data-testid="stSidebar"] button:hover,
        section[data-testid="stSidebar"] [aria-label*="sidebar"]:hover,
        section[data-testid="stSidebar"] [title*="sidebar"]:hover,
        section[data-testid="stSidebar"] [title*="Sidebar"]:hover,
        section[data-testid="stSidebar"] [data-testid="collapsedControl"]:hover,
        section[data-testid="stSidebar"] [data-testid="collapsedControl"] button:hover {
          background: #f8fafc !important;
          color: #111111 !important;
        }
        section[data-testid="collapsedControl"] button,
        button[aria-label*="sidebar"],
        button[title*="sidebar"],
        button[title*="Sidebar"] {
          background: #ffffff !important;
          color: #111111 !important;
          border: 1px solid #d0d7e2 !important;
          box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        }
        section[data-testid="collapsedControl"] button:hover,
        button[aria-label*="sidebar"]:hover,
        button[title*="sidebar"]:hover,
        button[title*="Sidebar"]:hover {
          background: #f8fafc !important;
          color: #111111 !important;
        }
        section[data-testid="stSidebar"] [data-baseweb="radio"] {
          color: #111111 !important;
        }
        section[data-testid="stSidebar"] h1,
        section[data-testid="stSidebar"] h2,
        section[data-testid="stSidebar"] h3,
        section[data-testid="stSidebar"] h4 {
          color: #111111 !important;
        }
        .stMarkdown, .stCaption, .stText, .stMetric, .stRadio, .stSelectbox, .stTextInput, .stTextArea, .stDateInput {
          color: #111111 !important;
        }
        .stSidebar, .stSidebar * {
          color: #111111 !important;
        }
        div[data-testid="stButton"] button,
        div[data-testid="stFormSubmitButton"] button,
        div[data-testid="stDownloadButton"] button,
        button[kind="primary"],
        button[kind="secondary"],
        .stButton > button {
          background: #ffffff !important;
          color: #111111 !important;
          border: 1px solid #d0d7e2 !important;
          box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
          font-weight: 700 !important;
        }
        div[data-testid="stButton"] button:hover,
        div[data-testid="stFormSubmitButton"] button:hover,
        div[data-testid="stDownloadButton"] button:hover,
        button[kind="primary"]:hover,
        button[kind="secondary"]:hover,
        .stButton > button:hover {
          background: #f8fafc !important;
          color: #111111 !important;
          border-color: #b8c4d3 !important;
        }
        .stTextInput input, .stTextArea textarea, .stSelectbox div, .stDateInput input {
          background-color: #ffffff !important;
          color: #111111 !important;
          border-color: #d0d7e2 !important;
        }
        .stDataFrame, .stTable {
          color: #111111 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def section_header(title: str, subtitle: str) -> None:
    st.markdown(f"## {title}")
    st.caption(subtitle)


def metric_row(user_id: int) -> None:
    counts = get_counts(user_id)
    st.metric("Total", counts["total"])
    for batch_start in range(0, len(STATUS_OPTIONS), 4):
        batch = STATUS_OPTIONS[batch_start : batch_start + 4]
        cols = st.columns(len(batch))
        for col, status in zip(cols, batch):
            col.metric(status, counts[status])


def sidebar_nav() -> str:
    st.sidebar.markdown(
        """
        <div class="sidebar-brand" style="background: linear-gradient(135deg, #111827 0%, #374151 100%) !important;">
          <div class="sidebar-brand-title" style="color:#ffffff !important;">Internship Tracker</div>
          <div class="sidebar-brand-subtitle" style="color:rgba(255,255,255,0.78) !important;">MVP + stretch features in one app</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.sidebar.markdown('<div class="sidebar-nav-label">Workspace</div>', unsafe_allow_html=True)
    return st.sidebar.radio(
        "Go to",
        ["Dashboard", "Internships", "Calendar", "Notifications", "Interview Prep", "Analytics", "AI Features", "Profile", "Export"],
        label_visibility="collapsed",
    )


def auth_screen() -> None:
    st.title(APP_TITLE)
    st.caption("Sign up or log in to save internships, track status, and prep for interviews.")

    left, right = st.columns(2)

    with left:
        st.subheader("Log in")
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            submit = st.form_submit_button("Log in")
        if submit:
            ok, msg = login(email, password)
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)

        if st.button("Use demo account"):
            ok, msg = create_demo_account()
            if ok:
                st.success(msg)
                st.rerun()
            st.error(msg)

    with right:
        st.subheader("Sign up")
        with st.form("signup_form"):
            name = st.text_input("Display name", key="signup_name")
            email = st.text_input("Email", key="signup_email")
            password = st.text_input("Password", type="password", key="signup_password")
            submit = st.form_submit_button("Create account")
        if submit:
            ok, msg = signup(email, password, name)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)


# -----------------------------
# Renderers
# -----------------------------


def render_dashboard(user: User, profile: Profile) -> None:
    st.title(APP_TITLE)
    st.caption("Dashboard: total applications, status breakdown, deadlines, and recent activity.")
    metric_row(user.id)

    top_left, top_right = st.columns([2, 1])
    with top_left:
        section_header("Applications by status", "A quick view of your pipeline.")
        counts = get_counts(user.id)
        chart_data = {k: v for k, v in counts.items() if k != "total"}
        st.bar_chart(chart_data)

        section_header("Recent activity", "What changed most recently.")
        activity = get_recent_activity(user.id)
        if not activity:
            st.info("No recent activity yet.")
        for item in activity:
            with st.container(border=True):
                st.markdown(f"**{item.action}**")
                st.write(item.details or "")
                st.caption(item.created_at)

    with top_right:
        section_header("Upcoming deadlines", "Deadlines and follow-ups in one place.")
        deadlines = get_upcoming_deadlines(user.id)
        if not deadlines:
            st.info("No upcoming deadlines yet.")
        for internship in deadlines:
            with st.container(border=True):
                st.markdown(f"**{internship.company_name}**")
                st.write(f"{internship.role_title}")
                st.caption(f"Deadline: {money_fmt(internship.deadline)}")

        section_header("New internship alerts", "Internships added in the last 48 hours.")
        new_items = get_new_internships(user.id)
        if not new_items:
            st.info("No new internship alerts.")
        for internship in new_items:
            st.write(f"- {internship.company_name} - {internship.role_title}")


def internship_form(user: User, internship: Internship | None = None, *, key_prefix: str) -> None:
    is_edit = internship is not None
    with st.form(f"{key_prefix}_internship_form", clear_on_submit=not is_edit):
        company_name = st.text_input("Company", value=internship.company_name if internship else "", key=f"{key_prefix}_company")
        role_title = st.text_input("Role", value=internship.role_title if internship else "", key=f"{key_prefix}_role")
        location = st.text_input("Location", value=internship.location or "" if internship else "", key=f"{key_prefix}_location")
        application_link = st.text_input("Application link", value=internship.application_link or "" if internship else "", key=f"{key_prefix}_link")
        date_applied = st.text_input("Date applied (YYYY-MM-DD)", value=internship.date_applied or "" if internship else "", key=f"{key_prefix}_date_applied")
        deadline = st.text_input("Deadline (YYYY-MM-DD)", value=internship.deadline or "" if internship else "", key=f"{key_prefix}_deadline")
        follow_up_date = st.text_input("Follow-up date (YYYY-MM-DD)", value="" if not is_edit else "", key=f"{key_prefix}_follow_up")
        status = st.selectbox("Status", STATUS_OPTIONS, index=STATUS_OPTIONS.index(internship.status) if internship else 0, key=f"{key_prefix}_status")
        recruiter_name = st.text_input("Recruiter/contact name", value=internship.recruiter_name or "" if internship else "", key=f"{key_prefix}_recruiter_name")
        recruiter_contact = st.text_input("Recruiter/contact info", value=internship.recruiter_contact or "" if internship else "", key=f"{key_prefix}_recruiter_contact")
        salary = st.text_input("Salary (optional)", value=internship.salary or "" if internship else "", key=f"{key_prefix}_salary")
        notes = st.text_area("Notes", value=internship.notes or "" if internship else "", height=140, key=f"{key_prefix}_notes")
        submit_label = "Save changes" if is_edit else "Add internship"
        submitted = st.form_submit_button(submit_label)

    if submitted:
        if not company_name.strip() or not role_title.strip():
            st.error("Company and role are required.")
            return

        payload = {
            "company_name": company_name.strip(),
            "role_title": role_title.strip(),
            "location": location.strip() or None,
            "application_link": application_link.strip() or None,
            "date_applied": date_applied.strip() or None,
            "deadline": deadline.strip() or None,
            "follow_up_date": follow_up_date.strip() or None,
            "status": status,
            "notes": notes.strip() or None,
            "recruiter_name": recruiter_name.strip() or None,
            "recruiter_contact": recruiter_contact.strip() or None,
            "salary": salary.strip() or None,
        }

        if is_edit and internship:
            update_internship(user.id, internship.id, payload)
            st.success("Internship updated.")
        else:
            add_internship(user.id, payload)
            st.success("Internship added.")
        st.rerun()


def render_internships(user: User) -> None:
    st.title("Internships")
    section_header("Add or edit an internship", "Save company, role, location, link, dates, notes, recruiter info, and salary.")

    internships = get_internships(user.id)
    if not internships:
        st.info("No internships yet. Add one below.")
    else:
        options = {f"{item.company_name} - {item.role_title}": item.id for item in internships}
        selected_label = st.selectbox("Choose internship to edit", list(options), index=0)
        internship = get_internship(user.id, options[selected_label])
        if internship:
            st.markdown("### Edit selected internship")
            internship_form(user, internship, key_prefix="edit")
            st.divider()

            col1, col2 = st.columns([2, 1])
            with col1:
                st.markdown("### Detail")
                st.write(f"Company: {internship.company_name}")
                st.write(f"Role: {internship.role_title}")
                st.write(f"Location: {money_fmt(internship.location)}")
                st.write(f"Link: {money_fmt(internship.application_link)}")
                st.write(f"Date applied: {money_fmt(internship.date_applied)}")
                st.write(f"Deadline: {money_fmt(internship.deadline)}")
                st.write(f"Recruiter: {money_fmt(internship.recruiter_name)}")
                st.write(f"Contact: {money_fmt(internship.recruiter_contact)}")
                st.write(f"Salary: {money_fmt(internship.salary)}")
            with col2:
                st.metric("Status", internship.status)
                if st.button("Delete internship"):
                    delete_internship(user.id, internship.id)
                    st.warning("Internship deleted.")
                    st.rerun()

    st.markdown("### Add new internship")
    internship_form(user, None, key_prefix="new")


def render_calendar(user: User) -> None:
    st.title("Calendar")
    section_header("Deadline calendar", "Upcoming deadlines, interviews, and follow-up reminders.")

    items: list[tuple[str, str, str]] = []
    for internship in get_internships(user.id):
        if internship.deadline:
            items.append((internship.deadline, "Deadline", f"{internship.company_name} - {internship.role_title}"))
        if internship.date_applied:
            items.append((internship.date_applied, "Applied", f"{internship.company_name}"))
        reminders = q("select * from reminders where internship_id = ? order by reminder_date asc", (internship.id,), fetch="all")
        for row in reminders:
            items.append((row["reminder_date"], row["reminder_type"], f"{internship.company_name}: {short(row['notes'], 40)}"))

    if not items:
        st.info("No calendar items yet.")
        return

    items.sort(key=lambda x: x[0])
    for dt, kind, label in items:
        with st.container(border=True):
            st.write(f"**{dt}** - {kind}")
            st.write(label)


def render_notifications(user: User) -> None:
    st.title("Notifications")
    section_header("Deadline reminders and follow-ups", "Use reminders to keep momentum.")

    internships = get_internships(user.id)
    if not internships:
        st.info("Add an internship first.")
        return

    options = {f"{item.company_name} - {item.role_title}": item.id for item in internships}
    selected_label = st.selectbox("Choose internship", list(options), key="reminder_internship_select")
    internship_id = options[selected_label]

    col1, col2 = st.columns(2)
    with col1:
        with st.form("add_reminder_form"):
            reminder_type = st.selectbox("Type", REMINDER_TYPES)
            reminder_date = st.text_input("Date (YYYY-MM-DD)", value=today_iso())
            notes = st.text_input("Notes", placeholder="Optional")
            if st.form_submit_button("Add reminder"):
                add_reminder(user.id, internship_id, reminder_type, reminder_date, notes or None)
                st.success("Reminder added.")
                st.rerun()

    with col2:
        st.markdown("### Reminder list")
        reminders = get_reminders(user.id)
        if not reminders:
            st.info("No reminders yet.")
        for rem, internship in reminders:
            with st.container(border=True):
                st.write(f"**{rem.reminder_type}** - {rem.reminder_date}")
                st.caption(internship.company_name if internship else "")
                st.write(rem.notes or "")
                if rem.completed:
                    st.caption("Completed")
                btn1, btn2 = st.columns(2)
                if btn1.button("Mark complete", key=f"done-{rem.id}") and not rem.completed:
                    toggle_reminder(user.id, rem.id, 1)
                    st.rerun()
                if btn2.button("Delete", key=f"del-{rem.id}"):
                    delete_reminder(user.id, rem.id)
                    st.rerun()


def render_interview_prep(user: User) -> None:
    st.title("Interview Prep")
    section_header("Store interview prep for each company", "Save questions, company notes, behavioral prompts, and technical/PM questions.")

    internships = get_internships(user.id)
    if not internships:
        st.info("Add an internship first.")
        return

    options = {f"{item.company_name} - {item.role_title}": item.id for item in internships}
    selected_label = st.selectbox("Choose internship", list(options), key="prep_internship_select")
    internship_id = options[selected_label]
    internship = get_internship(user.id, internship_id)
    if not internship:
        return

    tabs = st.tabs(["Questions", "Company Notes", "AI Question Generator"])

    with tabs[0]:
        section_header("Interview questions", "Store behavioral, technical, and PM questions.")
        with st.form("add_question_form"):
            question_type = st.selectbox("Question type", QUESTION_TYPES)
            question_text = st.text_area("Question", height=100, placeholder="Tell me about a time you...")
            answer_notes = st.text_area("Answer notes", height=100)
            if st.form_submit_button("Save question"):
                if question_text.strip():
                    add_question(user.id, internship_id, question_type, question_text.strip(), answer_notes.strip() or None)
                    st.success("Question saved.")
                    st.rerun()
        for qitem in get_questions(user.id, internship_id):
            with st.container(border=True):
                st.markdown(f"**{qitem.question_type}**")
                st.write(qitem.question_text)
                st.caption(qitem.answer_notes or "")
                if st.button("Delete question", key=f"del-q-{qitem.id}"):
                    delete_question(user.id, qitem.id)
                    st.rerun()

    with tabs[1]:
        section_header("Company notes", "Keep recruiter notes, values, and interview reminders together.")
        with st.form("add_company_note_form"):
            note_text = st.text_area("Note", height=120, placeholder="Company values, recruiter preferences, etc.")
            if st.form_submit_button("Save note"):
                if note_text.strip():
                    add_company_note(user.id, internship_id, note_text.strip())
                    st.success("Note saved.")
                    st.rerun()
        for note in get_company_notes(user.id, internship_id):
            with st.container(border=True):
                st.write(note.note_text)
                st.caption(note.created_at)
                if st.button("Delete note", key=f"del-note-{note.id}"):
                    delete_company_note(user.id, note.id)
                    st.rerun()

    with tabs[2]:
        section_header("Generate questions", "Create behavioral, technical, and PM interview questions from the job description.")
        job_description = st.text_area("Paste job description", height=220, placeholder="Paste the posting here...")
        if st.button("Generate questions"):
            if not job_description.strip():
                st.error("Paste a job description first.")
            else:
                generated = generate_interview_questions(job_description, internship.role_title)
                st.session_state["generated_questions"] = generated
                st.session_state["generated_questions_job"] = job_description.strip()
        generated = st.session_state.get("generated_questions", [])
        if generated:
            st.markdown("### Generated questions")
            for idx, question in enumerate(generated, start=1):
                st.write(f"{idx}. {question}")
            if st.button("Save generated questions"):
                for question in generated:
                    add_question(user.id, internship_id, "AI Generated", question, None)
                st.success("Saved generated questions.")
                st.rerun()


def compute_metrics(user_id: int) -> dict[str, Any]:
    internships = get_internships(user_id)
    total = len(internships)
    interviewish = sum(1 for i in internships if i.status in {"Interview", "Final Round", "Offer", "Accepted"})
    offers = sum(1 for i in internships if i.status in {"Offer", "Accepted"})
    responses = sum(1 for i in internships if i.status not in {"Wishlist"})
    upcoming = len(get_upcoming_deadlines(user_id))
    interview_rate = round((interviewish / total) * 100) if total else 0
    offer_rate = round((offers / total) * 100) if total else 0
    response_rate = round((responses / total) * 100) if total else 0
    avg_days_to_response = 0
    applied = [i for i in internships if i.date_applied and i.updated_at]
    if applied:
        intervals = []
        for i in applied:
            try:
                start = datetime.fromisoformat(i.date_applied)
                end = datetime.fromisoformat(i.updated_at)
                intervals.append(max(0, (end - start).days))
            except ValueError:
                pass
        if intervals:
            avg_days_to_response = round(sum(intervals) / len(intervals))
    return {
        "total": total,
        "upcoming": upcoming,
        "interview_rate": interview_rate,
        "offer_rate": offer_rate,
        "response_rate": response_rate,
        "avg_days_to_response": avg_days_to_response,
    }


def render_analytics(user: User) -> None:
    st.title("Analytics")
    section_header("Track your process", "Interview rate, offer rate, applications over time, and more.")
    metrics = compute_metrics(user.id)

    cols = st.columns(5)
    cols[0].metric("Applications sent", metrics["total"])
    cols[1].metric("Interview rate", f"{metrics['interview_rate']}%")
    cols[2].metric("Offer rate", f"{metrics['offer_rate']}%")
    cols[3].metric("Response rate", f"{metrics['response_rate']}%")
    cols[4].metric("Avg days to response", metrics["avg_days_to_response"])

    internships = get_internships(user.id)
    if internships:
        st.markdown("### Applications over time")
        applied_dates = {}
        for item in internships:
            if item.date_applied:
                applied_dates[item.date_applied] = applied_dates.get(item.date_applied, 0) + 1
        if applied_dates:
            st.line_chart(applied_dates)
        else:
            st.info("No application dates yet.")

        st.markdown("### Success by resume version")
        profile = current_profile()
        versions = profile.resume_version if profile and profile.resume_version else "Version 1"
        st.write(f"Current resume version: {versions}")
        st.caption("Add your resume version in Profile and compare results over time.")


def render_ai_tools(user: User) -> None:
    st.title("AI Features")
    section_header("Optional AI tools", "Resume match, missing skills, cover letter, JD summary, and interview questions.")

    internships = get_internships(user.id)
    if not internships:
        st.info("Add an internship first.")
        return

    options = {f"{item.company_name} - {item.role_title}": item.id for item in internships}
    selected_label = st.selectbox("Choose internship", list(options), key="ai_internship_select")
    internship_id = options[selected_label]
    internship = get_internship(user.id, internship_id)
    if not internship:
        return

    tabs = st.tabs(["Resume Match", "Cover Letter", "Job Summary"])
    profile = current_profile()

    with tabs[0]:
        resume_text = st.text_area("Paste resume text", height=200, placeholder="Paste your resume bullets or text here...")
        job_description = st.text_area("Paste job description", height=200, placeholder="Paste the internship posting...")
        if st.button("Get match score"):
            result = generate_resume_match(resume_text, job_description)
            save_ai_result(user.id, internship_id, "resume_match", resume_text + "\n\n" + job_description, result)
            st.metric("Match score", f"{result['score']}%")
            st.write(f"**Summary:** {result['summary']}")
            st.write(f"**Matching terms:** {', '.join(result['matching_terms']) if result['matching_terms'] else 'None'}")
            st.write(f"**Missing terms:** {', '.join(result['missing_terms']) if result['missing_terms'] else 'None'}")

    with tabs[1]:
        job_description = st.text_area("Job description for cover letter", height=160, key="cover_jd")
        if st.button("Generate cover letter"):
            letter = generate_cover_letter(internship.company_name, internship.role_title, job_description, profile)
            save_ai_result(user.id, internship_id, "cover_letter", job_description, {"cover_letter": letter})
            st.text_area("Cover letter draft", value=letter, height=240)

    with tabs[2]:
        job_description = st.text_area("Job description for summary", height=160, key="summary_jd")
        if st.button("Summarize posting"):
            result = summarize_job_description(job_description)
            save_ai_result(user.id, internship_id, "job_summary", job_description, result)
            st.metric("Fit score", f"{result['fit_score']}%")
            st.write(f"**Fit summary:** {result['fit_summary']}")
            st.write(f"**Key skills:** {', '.join(result['key_skills']) if result['key_skills'] else 'None'}")
            st.write(f"**Missing skills:** {', '.join(result['missing_skills']) if result['missing_skills'] else 'None'}")
            st.write(f"**Deadline:** {result['deadline']}")

    st.markdown("### Interview question generator")
    questions = generate_interview_questions(" ".join([internship.role_title, profile.target_role or "", internship.notes or ""]), internship.role_title)
    for qtext in questions:
        st.write(f"- {qtext}")


def render_profile(user: User, profile: Profile) -> None:
    st.title("Profile")
    section_header("Your profile", "Set your name, target role, resume version, and theme preference.")
    with st.form("profile_form"):
        display_name = st.text_input("Display name", value=profile.display_name)
        bio = st.text_area("Bio", value=profile.bio or "", height=100)
        target_role = st.text_input("Target role", value=profile.target_role or "")
        resume_version = st.text_input("Resume version", value=profile.resume_version or "")
        dark_mode = st.checkbox("Dark mode", value=bool(profile.dark_mode))
        saved = st.form_submit_button("Save profile")
    if saved:
        q(
            """
            update profiles
            set display_name = ?, bio = ?, target_role = ?, resume_version = ?, dark_mode = ?, updated_at = ?
            where user_id = ?
            """,
            (display_name.strip(), bio.strip() or None, target_role.strip() or None, resume_version.strip() or None, int(dark_mode), now_iso(), user.id),
        )
        st.success("Profile saved.")
        st.rerun()

    st.markdown("### Account")
    st.write(f"Email: {user.email}")
    if st.button("Log out"):
        logout()
        st.rerun()


def render_export(user: User) -> None:
    st.title("Export")
    section_header("Export applications to CSV", "Nice-to-have done: download all your internships as CSV.")
    internships = get_internships(user.id)
    rows = [
        {
            "company_name": i.company_name,
            "role_title": i.role_title,
            "location": i.location,
            "application_link": i.application_link,
            "deadline": i.deadline,
            "date_applied": i.date_applied,
            "status": i.status,
            "notes": i.notes,
            "recruiter_name": i.recruiter_name,
            "recruiter_contact": i.recruiter_contact,
            "salary": i.salary,
        }
        for i in internships
    ]
    st.download_button(
        "Download CSV",
        data=table_to_csv(rows),
        file_name="internship_tracker_export.csv",
        mime="text/csv",
    )

    st.markdown("### Chrome extension note")
    st.write("A Chrome extension is a separate project. This app is ready for it later, but it is not included in one Python file.")


# -----------------------------
# Main
# -----------------------------


def main() -> None:
    init_db()
    user = current_user()

    if not user:
        auth_screen()
        return

    profile = ensure_profile(user.id, user.email)
    apply_theme(bool(profile.dark_mode))

    nav = sidebar_nav()

    if nav == "Dashboard":
        render_dashboard(user, profile)
    elif nav == "Internships":
        render_internships(user)
    elif nav == "Calendar":
        render_calendar(user)
    elif nav == "Notifications":
        render_notifications(user)
    elif nav == "Interview Prep":
        render_interview_prep(user)
    elif nav == "Analytics":
        render_analytics(user)
    elif nav == "AI Features":
        render_ai_tools(user)
    elif nav == "Profile":
        render_profile(user, profile)
    elif nav == "Export":
        render_export(user)


if __name__ == "__main__":
    main()
