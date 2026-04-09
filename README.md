# 在线练习平台（HTML + Python）

按 `doc/api.md` 规范实现的题库解析与练习平台，支持：

- `PDF -> 标准 Markdown -> JSON -> SQLite` 自动生成
- 单选题、填空题在线练习
- 自动判分、解析展示
- 错题本、历史统计、成绩导出
- 题库导入与基础 CRUD API
- Windows 一键启动

## 目录结构

```text
.
├─doc/                      # 题目文档（PDF + api.md）
├─data/
│  ├─question_bank.md       # 自动生成的标准题库 Markdown
│  ├─questions.json         # 自动生成的题库 JSON
│  └─quiz_store.db          # SQLite 数据库
├─static/
│  ├─app.js
│  └─style.css
├─templates/
│  └─index.html
├─quiz_parser.py            # 解析脚本（核心）
├─app.py                    # Flask 后端
├─requirements.txt
└─start.bat                 # 一键启动
```

## 一键启动

Windows 下直接执行：

```bat
start.bat
```

启动后访问：

```text
http://127.0.0.1:8000
```

## 手动运行

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python quiz_parser.py build --doc-dir doc --password "Xfxz@pro!8848" --md-out data/question_bank.md --json-out data/questions.json --db-out data/quiz_store.db
python app.py
```

## 解析脚本命令

```bat
python quiz_parser.py build   --doc-dir doc --password "Xfxz@pro!8848"
python quiz_parser.py pdf2md  --pdf doc\xxx.pdf --password "Xfxz@pro!8848" --md-out data\question_bank.md
python quiz_parser.py md2json --md data\question_bank.md --json-out data\questions.json
python quiz_parser.py syncdb  --json data\questions.json --db-out data\quiz_store.db
```

## 主要 API

- `GET /api/questions?types=single,fill&include_answers=0`
- `POST /api/submit`
- `GET /api/stats`
- `GET /api/wrong-questions`
- `POST /api/wrong-questions/clear`
- `GET /api/export/scores.csv`
- `POST /api/questions/import`
- `POST /api/questions`
- `PUT /api/questions/<qid>`
- `DELETE /api/questions/<qid>`
- `POST /api/rebuild`
