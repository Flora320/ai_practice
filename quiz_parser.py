from __future__ import annotations

import argparse
import json
import random
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

TYPE_HEADER_TO_KEY = {
    "单选题": "single",
    "多选题": "multi",
    "填空题": "fill",
    "判断题": "judge",
}

TYPE_KEY_TO_HEADER = {
    "single": "单选题",
    "multi": "多选题",
    "fill": "填空题",
    "judge": "判断题",
}

TYPE_QID_PREFIX = {
    "single": "SINGLE",
    "multi": "MULTI",
    "fill": "FILL",
    "judge": "JUDGE",
}

STOP_TERMS = {
    "解答",
    "解析",
    "答案",
    "题干",
    "输入",
    "输出",
    "核心",
    "开发语言",
    "第一章",
    "第二章",
    "第三章",
    "第四章",
    "第五章",
    "第六章",
    "第七章",
    "第八章",
    "第九章",
    "第十章",
}


@dataclass
class TermItem:
    term: str
    definition: str
    chapter: str


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def open_sqlite(db_path: Path) -> sqlite3.Connection:
    target = db_path
    if db_path.is_absolute():
        try:
            target = db_path.relative_to(Path.cwd())
        except ValueError:
            target = db_path
    uri = f"file:{target.as_posix()}?mode=rwc&cache=shared"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA journal_mode=MEMORY")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def extract_text_from_pdf(pdf_path: Path, password: str | None = None) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    if reader.is_encrypted:
        if not password:
            raise ValueError(f"PDF 已加密且未提供密码: {pdf_path}")
        result = reader.decrypt(password)
        if result == 0:
            raise ValueError(f"PDF 解密失败（密码错误）: {pdf_path}")

    text_parts: list[str] = []
    for page in reader.pages:
        text_parts.append(page.extract_text() or "")
    return "\n".join(text_parts)


def normalize_line(line: str) -> str:
    line = line.strip()
    line = re.sub(r"\s+", " ", line)
    return line


def split_pdf_lines(raw_text: str) -> list[str]:
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace(" / ", "\n")
    lines = [normalize_line(line) for line in text.split("\n")]
    return [line for line in lines if line]


def chapter_from_line(line: str) -> str | None:
    match = re.match(r"^第([一二三四五六七八九十百零〇0-9]+)章[：:]?$", line)
    if match:
        return f"第{match.group(1)}章"
    return None


def is_valid_term(term: str) -> bool:
    term = term.strip()
    if not term or len(term) < 2 or len(term) > 40:
        return False
    if term in STOP_TERMS:
        return False
    if term.startswith(("图", "表", "注", "例", "（", "(")):
        return False
    if re.match(r"^第.+章$", term):
        return False
    if re.match(r"^[0-9]+$", term):
        return False
    if any(char in term for char in ("。", "，", "？", "！", "；", "：")):
        return False
    return True


def normalize_term(term: str) -> str:
    term = term.strip()
    term = re.sub(r"^\d+\s*[.、．]\s*", "", term)
    term = re.sub(r"^[（(]\s*\d+\s*[）)]\s*", "", term)
    term = re.sub(r"\s+", " ", term)
    return term


def clean_definition(text: str) -> str:
    text = text.strip()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([，。；：、？！])", r"\1", text)
    text = text.strip()
    return text


def first_sentence(text: str, max_len: int = 96) -> str:
    text = text.strip()
    if not text:
        return ""
    parts = re.split(r"(?<=[。！？；])", text, maxsplit=1)
    sentence = parts[0] if parts else text
    sentence = sentence.strip()
    if len(sentence) > max_len:
        sentence = sentence[:max_len].rstrip() + "…"
    if not sentence.endswith(("。", "？", "！", "；")):
        sentence += "。"
    return sentence


def difficulty_from_definition(definition: str) -> str:
    size = len(definition)
    if size <= 45:
        return "易"
    if size <= 95:
        return "中"
    return "难"


def dedupe_terms(items: list[TermItem]) -> list[TermItem]:
    result: dict[str, TermItem] = {}
    for item in items:
        key = re.sub(r"\s+", "", item.term).lower()
        if key not in result:
            result[key] = item
            continue
        if len(item.definition) > len(result[key].definition):
            result[key] = item
    return list(result.values())


def extract_glossary_terms(lines: list[str]) -> list[TermItem]:
    terms: list[TermItem] = []
    current_chapter = "未分章"
    in_glossary = False
    current_term: str | None = None
    definition_buffer: list[str] = []

    def flush_current() -> None:
        nonlocal current_term, definition_buffer
        if not current_term:
            return
        definition = clean_definition("".join(definition_buffer))
        if len(definition) >= 8:
            terms.append(
                TermItem(term=current_term, definition=definition, chapter=current_chapter)
            )
        current_term = None
        definition_buffer = []

    for line in lines:
        chapter = chapter_from_line(line)
        if chapter:
            current_chapter = chapter
            continue

        if re.match(r"^一[、.．]\s*名词解释$", line):
            flush_current()
            in_glossary = True
            continue

        if in_glossary and re.match(r"^[二三四五六七八九十][、.．]", line):
            flush_current()
            in_glossary = False
            continue

        if not in_glossary:
            continue

        term_match = re.match(r"^(.{1,40}?)：(.+)$", line)
        if term_match:
            candidate_term = normalize_term(term_match.group(1))
            candidate_definition = term_match.group(2).strip()
            if is_valid_term(candidate_term):
                flush_current()
                current_term = candidate_term
                definition_buffer = [candidate_definition]
                continue

        if current_term:
            definition_buffer.append(line)

    flush_current()
    return dedupe_terms(terms)


def extract_generic_terms(lines: list[str], chapter: str = "未分章") -> list[TermItem]:
    terms: list[TermItem] = []
    for line in lines:
        term_match = re.match(r"^(.{1,40}?)：(.+)$", line)
        if not term_match:
            continue
        term = normalize_term(term_match.group(1))
        if not is_valid_term(term):
            continue
        definition = clean_definition(term_match.group(2))
        if len(definition) < 8:
            continue
        terms.append(TermItem(term=term, definition=definition, chapter=chapter))
    return dedupe_terms(terms)


def create_question_pairs(terms: list[TermItem], random_seed: int = 20260409) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if len(terms) < 4:
        raise ValueError("可用术语数量不足，至少需要 4 条才能生成单选题。")

    rng = random.Random(random_seed)
    single_questions: list[dict[str, Any]] = []
    fill_questions: list[dict[str, Any]] = []

    for index, item in enumerate(terms):
        term = item.term
        definition = item.definition
        chapter = f"{item.chapter}-名词解释"
        summary = first_sentence(definition, max_len=96)
        difficulty = difficulty_from_definition(definition)

        pool_same_chapter = [
            term_item.term
            for i, term_item in enumerate(terms)
            if i != index and term_item.chapter == item.chapter
        ]
        pool_global = [term_item.term for i, term_item in enumerate(terms) if i != index]
        pool = pool_same_chapter if len(pool_same_chapter) >= 3 else pool_global
        distractors = rng.sample(pool, 3)
        options = [term, *distractors]
        rng.shuffle(options)
        answer_letter = "ABCD"[options.index(term)]

        single_questions.append(
            {
                "type": "single",
                "stem": f"以下定义对应的术语是：{summary}",
                "options": options,
                "answer": [answer_letter],
                "analysis": definition,
                "difficulty": difficulty,
                "chapter": chapter,
            }
        )

        fill_questions.append(
            {
                "type": "fill",
                "stem": f"{summary}该术语是______。",
                "options": [],
                "answer": [term],
                "analysis": definition,
                "difficulty": difficulty,
                "chapter": chapter,
            }
        )

    return single_questions, fill_questions


def render_standard_markdown(single_questions: list[dict[str, Any]], fill_questions: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append("# 单选题")
    for index, question in enumerate(single_questions, start=1):
        lines.append(f"{index}. 题干：{question['stem']}")
        for letter, option in zip("ABCD", question["options"]):
            lines.append(f"   {letter}. {option}")
        lines.append(f"   答案：{question['answer'][0]}")
        lines.append(f"   解析：{question['analysis']}")
        lines.append(f"   难度：{question['difficulty']}")
        lines.append(f"   章节：{question['chapter']}")

    lines.append("# 填空题")
    for index, question in enumerate(fill_questions, start=1):
        lines.append(f"{index}. 题干：{question['stem']}")
        lines.append(f"   答案：{','.join(question['answer'])}")
        lines.append(f"   解析：{question['analysis']}")
        lines.append(f"   难度：{question['difficulty']}")
        lines.append(f"   章节：{question['chapter']}")

    return "\n".join(lines).strip() + "\n"


def parse_answers_by_type(question_type: str, raw_answer: str) -> list[str]:
    value = raw_answer.strip()
    if question_type == "single":
        return [value.upper()]
    if question_type == "multi":
        items = [item.strip().upper() for item in value.split(",") if item.strip()]
        return sorted(items)
    if question_type == "judge":
        mapping = {
            "对": "T",
            "错": "F",
            "T": "T",
            "F": "F",
            "TRUE": "T",
            "FALSE": "F",
        }
        normalized = mapping.get(value.upper(), value.upper())
        return [normalized]
    answers = [item.strip() for item in value.split(",") if item.strip()]
    return answers if answers else [value]


def reindex_questions_by_type(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counters = {key: 0 for key in TYPE_QID_PREFIX}
    normalized: list[dict[str, Any]] = []
    for question in questions:
        question_type = question["type"]
        counters[question_type] += 1
        qid = f"{TYPE_QID_PREFIX[question_type]}-{counters[question_type]:03d}"
        normalized.append(
            {
                "qid": qid,
                "type": question_type,
                "stem": question["stem"].strip(),
                "options": list(question.get("options", [])),
                "answer": list(question.get("answer", [])),
                "analysis": question.get("analysis", "").strip(),
                "difficulty": question.get("difficulty", "").strip() or "中",
                "chapter": question.get("chapter", "").strip() or "未分类",
            }
        )
    return normalized


def parse_markdown_question_bank(markdown_text: str) -> list[dict[str, Any]]:
    lines = markdown_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    questions: list[dict[str, Any]] = []
    current_type: str | None = None
    current: dict[str, Any] | None = None

    def flush_current() -> None:
        nonlocal current
        if not current:
            return
        if not current["answer"]:
            raise ValueError(f"题目缺少答案: {current['stem']}")
        questions.append(current)
        current = None

    for raw_line in lines:
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            continue

        header_match = re.match(r"^#\s*(.+)$", stripped)
        if header_match:
            flush_current()
            header = header_match.group(1).strip()
            if header not in TYPE_HEADER_TO_KEY:
                current_type = None
                continue
            current_type = TYPE_HEADER_TO_KEY[header]
            continue

        question_match = re.match(r"^\d+\.\s*题干：(.+)$", stripped)
        if question_match:
            if not current_type:
                raise ValueError(f"题干未处于合法题型标题下: {stripped}")
            flush_current()
            current = {
                "type": current_type,
                "stem": question_match.group(1).strip(),
                "options": [],
                "answer": [],
                "analysis": "",
                "difficulty": "中",
                "chapter": "未分类",
            }
            continue

        if not current:
            continue

        option_match = re.match(r"^([A-D])\.\s*(.+)$", stripped)
        if option_match:
            current["options"].append(option_match.group(2).strip())
            continue

        if stripped.startswith("答案："):
            current["answer"] = parse_answers_by_type(
                current["type"], stripped.split("：", 1)[1]
            )
            continue

        if stripped.startswith("解析："):
            current["analysis"] = stripped.split("：", 1)[1].strip()
            continue

        if stripped.startswith("难度："):
            current["difficulty"] = stripped.split("：", 1)[1].strip() or "中"
            continue

        if stripped.startswith("章节："):
            current["chapter"] = stripped.split("：", 1)[1].strip() or "未分类"
            continue

    flush_current()

    normalized = reindex_questions_by_type(questions)
    return normalized


def questions_to_json_file(questions: list[dict[str, Any]], json_path: Path) -> None:
    payload = {"questions": questions}
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def questions_from_json_file(json_path: Path) -> list[dict[str, Any]]:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return list(payload.get("questions", []))
    if isinstance(payload, list):
        return payload
    raise ValueError("JSON 结构非法，预期为列表或包含 questions 的对象。")


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with open_sqlite(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS questions (
                qid TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                stem TEXT NOT NULL,
                options_json TEXT NOT NULL,
                answer_json TEXT NOT NULL,
                analysis TEXT NOT NULL DEFAULT '',
                difficulty TEXT NOT NULL DEFAULT '中',
                chapter TEXT NOT NULL DEFAULT '未分类',
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submitted_at TEXT NOT NULL,
                total INTEGER NOT NULL,
                correct INTEGER NOT NULL,
                accuracy REAL NOT NULL,
                detail_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wrong_questions (
                qid TEXT PRIMARY KEY,
                wrong_count INTEGER NOT NULL DEFAULT 0,
                last_wrong_answer TEXT NOT NULL DEFAULT '',
                last_wrong_at TEXT NOT NULL
            )
            """
        )


def sync_questions_to_db(
    questions: list[dict[str, Any]],
    db_path: Path,
    replace: bool = True,
) -> int:
    init_db(db_path)
    with open_sqlite(db_path) as conn:
        if replace:
            conn.execute("DELETE FROM questions")
        for question in questions:
            conn.execute(
                """
                INSERT OR REPLACE INTO questions (
                    qid, type, stem, options_json, answer_json,
                    analysis, difficulty, chapter, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    question["qid"],
                    question["type"],
                    question["stem"],
                    json.dumps(question.get("options", []), ensure_ascii=False),
                    json.dumps(question.get("answer", []), ensure_ascii=False),
                    question.get("analysis", ""),
                    question.get("difficulty", "中"),
                    question.get("chapter", "未分类"),
                    now_iso(),
                ),
            )
        conn.execute(
            "DELETE FROM wrong_questions WHERE qid NOT IN (SELECT qid FROM questions)"
        )
    return len(questions)


def build_markdown_from_doc_directory(
    doc_dir: Path,
    password: str | None,
    markdown_out: Path,
) -> tuple[int, int, int]:
    pdf_files = sorted(doc_dir.glob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"未在目录中发现 PDF 文件: {doc_dir}")

    all_terms: list[TermItem] = []
    for pdf_file in pdf_files:
        raw_text = extract_text_from_pdf(pdf_file, password=password)
        lines = split_pdf_lines(raw_text)
        terms = extract_glossary_terms(lines)
        if not terms:
            terms = extract_generic_terms(lines, chapter=pdf_file.stem)
        all_terms.extend(terms)

    deduped_terms = dedupe_terms(all_terms)
    single_questions, fill_questions = create_question_pairs(deduped_terms)
    markdown_text = render_standard_markdown(single_questions, fill_questions)
    markdown_out.parent.mkdir(parents=True, exist_ok=True)
    markdown_out.write_text(markdown_text, encoding="utf-8")
    return len(pdf_files), len(single_questions), len(fill_questions)


def build_full_pipeline(
    doc_dir: Path,
    password: str | None,
    markdown_out: Path,
    json_out: Path,
    db_out: Path,
) -> dict[str, Any]:
    pdf_count, single_count, fill_count = build_markdown_from_doc_directory(
        doc_dir=doc_dir,
        password=password,
        markdown_out=markdown_out,
    )
    markdown_text = markdown_out.read_text(encoding="utf-8")
    questions = parse_markdown_question_bank(markdown_text)
    questions_to_json_file(questions, json_out)
    synced_count = sync_questions_to_db(questions, db_out, replace=True)
    return {
        "pdf_count": pdf_count,
        "single_count": single_count,
        "fill_count": fill_count,
        "question_count": synced_count,
        "markdown_out": str(markdown_out),
        "json_out": str(json_out),
        "db_out": str(db_out),
    }


def command_pdf2md(args: argparse.Namespace) -> None:
    pdf_path = Path(args.pdf)
    raw_text = extract_text_from_pdf(pdf_path, password=args.password)
    lines = split_pdf_lines(raw_text)
    terms = extract_glossary_terms(lines)
    if not terms:
        terms = extract_generic_terms(lines, chapter=pdf_path.stem)
    single_questions, fill_questions = create_question_pairs(terms)
    markdown_text = render_standard_markdown(single_questions, fill_questions)
    output = Path(args.md_out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown_text, encoding="utf-8")
    print(f"已生成 Markdown: {output}")
    print(f"单选题: {len(single_questions)} | 填空题: {len(fill_questions)}")


def command_md2json(args: argparse.Namespace) -> None:
    md_path = Path(args.md)
    markdown_text = md_path.read_text(encoding="utf-8")
    questions = parse_markdown_question_bank(markdown_text)
    json_path = Path(args.json_out)
    questions_to_json_file(questions, json_path)
    print(f"已生成 JSON: {json_path}（题目数: {len(questions)}）")


def command_syncdb(args: argparse.Namespace) -> None:
    json_path = Path(args.json)
    questions = questions_from_json_file(json_path)
    reindexed = reindex_questions_by_type(questions)
    db_path = Path(args.db_out)
    count = sync_questions_to_db(reindexed, db_path, replace=not args.keep_existing)
    print(f"数据库同步完成: {db_path}（题目数: {count}）")


def command_build(args: argparse.Namespace) -> None:
    result = build_full_pipeline(
        doc_dir=Path(args.doc_dir),
        password=args.password,
        markdown_out=Path(args.md_out),
        json_out=Path(args.json_out),
        db_out=Path(args.db_out),
    )
    print("构建完成")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="将题目文档（PDF/Markdown）转换为标准题库，并写入 JSON/SQLite。"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    pdf2md = subparsers.add_parser("pdf2md", help="从单个 PDF 生成标准题库 Markdown")
    pdf2md.add_argument("--pdf", required=True, help="PDF 文件路径")
    pdf2md.add_argument("--password", default=None, help="PDF 密码")
    pdf2md.add_argument("--md-out", default="data/question_bank.md", help="输出 Markdown")
    pdf2md.set_defaults(func=command_pdf2md)

    md2json = subparsers.add_parser("md2json", help="从标准 Markdown 生成 JSON")
    md2json.add_argument("--md", required=True, help="Markdown 路径")
    md2json.add_argument("--json-out", default="data/questions.json", help="输出 JSON")
    md2json.set_defaults(func=command_md2json)

    syncdb = subparsers.add_parser("syncdb", help="从 JSON 同步到 SQLite")
    syncdb.add_argument("--json", required=True, help="questions.json 路径")
    syncdb.add_argument("--db-out", default="data/quiz_store.db", help="SQLite 文件路径")
    syncdb.add_argument("--keep-existing", action="store_true", help="不清空已有题目，执行覆盖写入")
    syncdb.set_defaults(func=command_syncdb)

    build = subparsers.add_parser("build", help="一键执行 PDF -> Markdown -> JSON -> SQLite")
    build.add_argument("--doc-dir", default="doc", help="题目文档目录")
    build.add_argument("--password", default="Xfxz@pro!8848", help="PDF 密码")
    build.add_argument("--md-out", default="data/question_bank.md", help="输出 Markdown")
    build.add_argument("--json-out", default="data/questions.json", help="输出 JSON")
    build.add_argument("--db-out", default="data/quiz_store.db", help="输出 SQLite")
    build.set_defaults(func=command_build)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
