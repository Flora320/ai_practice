from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from quiz_parser import (
    TYPE_QID_PREFIX,
    build_full_pipeline,
    init_db,
    parse_markdown_question_bank,
    questions_to_json_file,
    reindex_questions_by_type,
    sync_questions_to_db,
)


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DOC_DIR = BASE_DIR / "doc"
DB_PATH = DATA_DIR / "quiz_store.db"
MARKDOWN_PATH = DATA_DIR / "question_bank.md"
JSON_PATH = DATA_DIR / "questions.json"
PDF_PASSWORD = "Xfxz@pro!8848"

TYPE_LABELS = {
    "single": "单选题",
    "multi": "多选题",
    "fill": "填空题",
    "judge": "判断题",
}

QID_PREFIX_TO_TYPE = {value: key for key, value in TYPE_QID_PREFIX.items()}


app = Flask(__name__, template_folder="templates", static_folder="static")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    target = DB_PATH
    if DB_PATH.is_absolute():
        try:
            target = DB_PATH.relative_to(Path.cwd())
        except ValueError:
            target = DB_PATH
    uri = f"file:{target.as_posix()}?mode=rwc&cache=shared"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=MEMORY")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def db_question_row_to_dict(row: sqlite3.Row, include_answer: bool) -> dict[str, Any]:
    options = json.loads(row["options_json"])
    answer = json.loads(row["answer_json"])
    item: dict[str, Any] = {
        "qid": row["qid"],
        "type": row["type"],
        "type_label": TYPE_LABELS.get(row["type"], row["type"]),
        "stem": row["stem"],
        "options": options,
        "analysis": row["analysis"],
        "difficulty": row["difficulty"],
        "chapter": row["chapter"],
        "blank_count": max(1, len(answer)) if row["type"] == "fill" else 0,
    }
    if include_answer:
        item["answer"] = answer
    return item


def fetch_questions(include_answer: bool = False, question_types: list[str] | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if question_types:
            placeholders = ",".join("?" for _ in question_types)
            rows = conn.execute(
                f"""
                SELECT *
                FROM questions
                WHERE type IN ({placeholders})
                ORDER BY qid
                """,
                question_types,
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM questions ORDER BY qid").fetchall()
    return [db_question_row_to_dict(row, include_answer=include_answer) for row in rows]


def ensure_bootstrap() -> None:
    init_db(DB_PATH)
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    if count > 0:
        return

    if MARKDOWN_PATH.exists():
        markdown_text = MARKDOWN_PATH.read_text(encoding="utf-8")
        questions = parse_markdown_question_bank(markdown_text)
        sync_questions_to_db(questions, DB_PATH, replace=True)
        questions_to_json_file(questions, JSON_PATH)
        return

    build_full_pipeline(
        doc_dir=DOC_DIR,
        password=PDF_PASSWORD,
        markdown_out=MARKDOWN_PATH,
        json_out=JSON_PATH,
        db_out=DB_PATH,
    )


def normalize_answer_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().lower()
    normalized = re.sub(r"\s+", "", normalized)
    normalized = normalized.strip("，,。.;；!?！？")
    return normalized


def variants_for_fill_answer(answer: str) -> set[str]:
    answer = answer.strip()
    variants: set[str] = set()
    if not answer:
        return variants
    variants.add(normalize_answer_text(answer))

    full_width_parentheses = re.match(r"^(.+?)（(.+?)）$", answer)
    if full_width_parentheses:
        variants.add(normalize_answer_text(full_width_parentheses.group(1)))
        variants.add(normalize_answer_text(full_width_parentheses.group(2)))

    half_width_parentheses = re.match(r"^(.+?)\((.+?)\)$", answer)
    if half_width_parentheses:
        variants.add(normalize_answer_text(half_width_parentheses.group(1)))
        variants.add(normalize_answer_text(half_width_parentheses.group(2)))

    return {item for item in variants if item}


def grade_single(question: dict[str, Any], user_answer: Any) -> tuple[bool, str, str]:
    correct_letter = str(question["answer"][0]).strip().upper()
    user_letter = str(user_answer or "").strip().upper()
    return user_letter == correct_letter, user_letter, correct_letter


def grade_fill(question: dict[str, Any], user_answer: Any) -> tuple[bool, str, str]:
    expected: list[str] = list(question["answer"])
    if isinstance(user_answer, list):
        user_values = [str(item or "").strip() for item in user_answer]
    else:
        user_raw = str(user_answer or "").strip()
        if len(expected) > 1:
            user_values = [item.strip() for item in re.split(r"[，,]", user_raw) if item.strip()]
        else:
            user_values = [user_raw]

    if not expected:
        return False, ",".join(user_values), ""

    if len(expected) == 1:
        user_normalized = normalize_answer_text(user_values[0] if user_values else "")
        accepted = set()
        for item in expected:
            accepted |= variants_for_fill_answer(item)
        return user_normalized in accepted, ",".join(user_values), expected[0]

    if len(user_values) != len(expected):
        return False, ",".join(user_values), ",".join(expected)

    all_correct = True
    for index, answer in enumerate(expected):
        user_normalized = normalize_answer_text(user_values[index])
        accepted = variants_for_fill_answer(answer)
        if user_normalized not in accepted:
            all_correct = False
            break
    return all_correct, ",".join(user_values), ",".join(expected)


def grade_question(question: dict[str, Any], user_answer: Any) -> tuple[bool, str, str]:
    question_type = question["type"]
    if question_type == "single":
        return grade_single(question, user_answer)
    if question_type == "fill":
        return grade_fill(question, user_answer)
    return False, str(user_answer or ""), ",".join(question["answer"])


def record_attempt(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    correct = sum(1 for result in results if result["correct"])
    accuracy = (correct / total) if total else 0.0
    detail_json = json.dumps(results, ensure_ascii=False)

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO attempts (submitted_at, total, correct, accuracy, detail_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (now_iso(), total, correct, accuracy, detail_json),
        )
        for result in results:
            if result["correct"]:
                continue
            conn.execute(
                """
                INSERT INTO wrong_questions (qid, wrong_count, last_wrong_answer, last_wrong_at)
                VALUES (?, 1, ?, ?)
                ON CONFLICT(qid) DO UPDATE SET
                    wrong_count = wrong_count + 1,
                    last_wrong_answer = excluded.last_wrong_answer,
                    last_wrong_at = excluded.last_wrong_at
                """,
                (result["qid"], result["user_answer"], now_iso()),
            )

    return {"total": total, "correct": correct, "accuracy": round(accuracy, 4)}


def parse_question_types_param(value: str | None) -> list[str] | None:
    if not value:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    valid = [item for item in items if item in TYPE_LABELS]
    return valid if valid else None


def next_qid(question_type: str) -> str:
    prefix = TYPE_QID_PREFIX[question_type]
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT qid FROM questions WHERE qid LIKE ? ORDER BY qid DESC LIMIT 1",
            (f"{prefix}-%",),
        ).fetchall()
    if not rows:
        return f"{prefix}-001"
    last_qid = rows[0]["qid"]
    last_index = int(last_qid.split("-")[1])
    return f"{prefix}-{last_index + 1:03d}"


def upsert_questions(questions: list[dict[str, Any]], replace: bool = False) -> int:
    normalized = reindex_questions_by_type(questions)
    return sync_questions_to_db(normalized, DB_PATH, replace=replace)


@app.route("/")
def index() -> str:
    return render_template("index.html")


@app.get("/api/questions")
def api_get_questions() -> Response:
    include_answers = request.args.get("include_answers", "0") == "1"
    question_types = parse_question_types_param(request.args.get("types"))
    questions = fetch_questions(include_answer=include_answers, question_types=question_types)
    return jsonify({"questions": questions, "count": len(questions)})


@app.post("/api/submit")
def api_submit() -> Response:
    payload = request.get_json(silent=True) or {}
    answers: dict[str, Any] = payload.get("answers", {})
    questions = fetch_questions(include_answer=True)

    results: list[dict[str, Any]] = []
    for question in questions:
        user_answer = answers.get(question["qid"])
        is_correct, normalized_user, correct_answer = grade_question(question, user_answer)
        results.append(
            {
                "qid": question["qid"],
                "type": question["type"],
                "stem": question["stem"],
                "correct": is_correct,
                "user_answer": normalized_user,
                "correct_answer": correct_answer,
                "analysis": question["analysis"],
            }
        )

    summary = record_attempt(results)
    return jsonify({"summary": summary, "items": results})


@app.get("/api/wrong-questions")
def api_wrong_questions() -> Response:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                w.qid,
                w.wrong_count,
                w.last_wrong_answer,
                w.last_wrong_at,
                q.type,
                q.stem,
                q.options_json,
                q.answer_json,
                q.analysis,
                q.difficulty,
                q.chapter
            FROM wrong_questions w
            JOIN questions q ON q.qid = w.qid
            ORDER BY w.last_wrong_at DESC
            """
        ).fetchall()

    items = []
    for row in rows:
        items.append(
            {
                "qid": row["qid"],
                "wrong_count": row["wrong_count"],
                "last_wrong_answer": row["last_wrong_answer"],
                "last_wrong_at": row["last_wrong_at"],
                "type": row["type"],
                "type_label": TYPE_LABELS.get(row["type"], row["type"]),
                "stem": row["stem"],
                "options": json.loads(row["options_json"]),
                "answer": json.loads(row["answer_json"]),
                "analysis": row["analysis"],
                "difficulty": row["difficulty"],
                "chapter": row["chapter"],
            }
        )
    return jsonify({"items": items, "count": len(items)})


@app.post("/api/wrong-questions/clear")
def api_clear_wrong_questions() -> Response:
    with get_conn() as conn:
        conn.execute("DELETE FROM wrong_questions")
    return jsonify({"ok": True})


@app.get("/api/stats")
def api_stats() -> Response:
    with get_conn() as conn:
        total_questions = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        by_type_rows = conn.execute(
            "SELECT type, COUNT(*) as count FROM questions GROUP BY type"
        ).fetchall()
        attempts_count = conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        accuracy_row = conn.execute(
            "SELECT AVG(accuracy), MAX(accuracy) FROM attempts"
        ).fetchone()
        last_attempt = conn.execute(
            """
            SELECT submitted_at, total, correct, accuracy
            FROM attempts
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        wrong_count = conn.execute("SELECT COUNT(*) FROM wrong_questions").fetchone()[0]

    by_type = {row["type"]: row["count"] for row in by_type_rows}
    stats = {
        "total_questions": total_questions,
        "by_type": by_type,
        "attempts_count": attempts_count,
        "avg_accuracy": round(accuracy_row[0], 4) if accuracy_row and accuracy_row[0] is not None else 0.0,
        "best_accuracy": round(accuracy_row[1], 4) if accuracy_row and accuracy_row[1] is not None else 0.0,
        "wrong_book_count": wrong_count,
        "last_attempt": {
            "submitted_at": last_attempt["submitted_at"],
            "total": last_attempt["total"],
            "correct": last_attempt["correct"],
            "accuracy": round(last_attempt["accuracy"], 4),
        }
        if last_attempt
        else None,
    }
    return jsonify(stats)


@app.get("/api/export/scores.csv")
def api_export_scores() -> Response:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, submitted_at, total, correct, accuracy FROM attempts ORDER BY id"
        ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["attempt_id", "submitted_at", "total", "correct", "accuracy_percent"])
    for row in rows:
        writer.writerow(
            [
                row["id"],
                row["submitted_at"],
                row["total"],
                row["correct"],
                f"{row['accuracy'] * 100:.2f}",
            ]
        )

    csv_bytes = output.getvalue().encode("utf-8-sig")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=scores.csv"},
    )


@app.post("/api/questions/import")
def api_import_questions() -> Response:
    payload = request.get_json(silent=True) or {}
    raw_paths = payload.get("paths")
    directory = payload.get("directory", "data")

    md_paths: list[Path] = []
    if raw_paths:
        for raw in raw_paths:
            path = Path(raw)
            if not path.is_absolute():
                path = BASE_DIR / path
            if path.exists() and path.suffix.lower() == ".md":
                md_paths.append(path)
    else:
        directory_path = Path(directory)
        if not directory_path.is_absolute():
            directory_path = BASE_DIR / directory_path
        md_paths = sorted(directory_path.glob("*.md"))

    if not md_paths:
        return jsonify({"ok": False, "message": "未发现可导入的 Markdown 文件"}), 400

    merged_questions: list[dict[str, Any]] = []
    for md_path in md_paths:
        markdown_text = md_path.read_text(encoding="utf-8")
        merged_questions.extend(parse_markdown_question_bank(markdown_text))

    reindexed = reindex_questions_by_type(merged_questions)
    sync_questions_to_db(reindexed, DB_PATH, replace=True)
    questions_to_json_file(reindexed, JSON_PATH)
    return jsonify({"ok": True, "count": len(reindexed), "files": [str(path) for path in md_paths]})


@app.post("/api/questions")
def api_create_question() -> Response:
    payload = request.get_json(silent=True) or {}
    question_type = payload.get("type", "").strip()
    if question_type not in TYPE_LABELS:
        return jsonify({"ok": False, "message": "题型非法"}), 400

    question = {
        "qid": next_qid(question_type),
        "type": question_type,
        "stem": str(payload.get("stem", "")).strip(),
        "options": payload.get("options", []) if isinstance(payload.get("options"), list) else [],
        "answer": payload.get("answer", []) if isinstance(payload.get("answer"), list) else [],
        "analysis": str(payload.get("analysis", "")).strip(),
        "difficulty": str(payload.get("difficulty", "中")).strip() or "中",
        "chapter": str(payload.get("chapter", "未分类")).strip() or "未分类",
    }
    if not question["stem"] or not question["answer"]:
        return jsonify({"ok": False, "message": "题干和答案不能为空"}), 400

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO questions (
                qid, type, stem, options_json, answer_json,
                analysis, difficulty, chapter, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                question["qid"],
                question["type"],
                question["stem"],
                json.dumps(question["options"], ensure_ascii=False),
                json.dumps(question["answer"], ensure_ascii=False),
                question["analysis"],
                question["difficulty"],
                question["chapter"],
                now_iso(),
            ),
        )
    return jsonify({"ok": True, "question": question})


@app.put("/api/questions/<qid>")
def api_update_question(qid: str) -> Response:
    payload = request.get_json(silent=True) or {}
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM questions WHERE qid = ?", (qid,)).fetchone()
        if not row:
            return jsonify({"ok": False, "message": "题目不存在"}), 404
        updated = {
            "qid": qid,
            "type": payload.get("type", row["type"]),
            "stem": payload.get("stem", row["stem"]),
            "options": payload.get("options", json.loads(row["options_json"])),
            "answer": payload.get("answer", json.loads(row["answer_json"])),
            "analysis": payload.get("analysis", row["analysis"]),
            "difficulty": payload.get("difficulty", row["difficulty"]),
            "chapter": payload.get("chapter", row["chapter"]),
        }
        conn.execute(
            """
            UPDATE questions
            SET type = ?, stem = ?, options_json = ?, answer_json = ?,
                analysis = ?, difficulty = ?, chapter = ?, updated_at = ?
            WHERE qid = ?
            """,
            (
                updated["type"],
                updated["stem"],
                json.dumps(updated["options"], ensure_ascii=False),
                json.dumps(updated["answer"], ensure_ascii=False),
                updated["analysis"],
                updated["difficulty"],
                updated["chapter"],
                now_iso(),
                qid,
            ),
        )
    return jsonify({"ok": True, "question": updated})


@app.delete("/api/questions/<qid>")
def api_delete_question(qid: str) -> Response:
    with get_conn() as conn:
        conn.execute("DELETE FROM questions WHERE qid = ?", (qid,))
        conn.execute("DELETE FROM wrong_questions WHERE qid = ?", (qid,))
    return jsonify({"ok": True})


@app.post("/api/rebuild")
def api_rebuild() -> Response:
    result = build_full_pipeline(
        doc_dir=DOC_DIR,
        password=PDF_PASSWORD,
        markdown_out=MARKDOWN_PATH,
        json_out=JSON_PATH,
        db_out=DB_PATH,
    )
    return jsonify({"ok": True, "result": result})


def bootstrap() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ensure_bootstrap()


bootstrap()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=False)
