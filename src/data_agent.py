"""Ask the Support Data: a Claude agent that answers questions about this dataset in plain English.

Usage:
    python src/data_agent.py ask "Which weekday has the worst SLA?"   # one question (API)
    python src/data_agent.py eval --limit 5                             # golden questions, scored (API)
    python src/data_agent.py sql "SELECT * FROM headline_kpis"          # run a query through the guardrails (no API)
    python src/data_agent.py docs "auto-fail"                           # search the docs the agent reads (no API)

Claude gets two tools and decides when to call them:

    run_sql      a read-only DuckDB query over an allowlist of cleaned and summary tables
    search_docs  keyword (BM25) retrieval over the README and the comments in sql/, so the
                 agent can explain how a number was defined, not only what it is

Guardrails, each tested in tests/test_data_agent.py:
    - Only one SELECT statement per call, checked with DuckDB's own parser (no regex).
    - Only allowlisted tables: no raw_* data, no system catalogs, no table functions such as read_csv.
    - The agent's database is a separate file that holds only the allowlisted tables. It is opened
      read-only, with file access disabled and the configuration locked, so a query that got past
      the checks above still could not write or read anything else.
    - At most MAX_ROWS rows per result and a time limit per query.
    - At most MAX_TURNS model calls per question; out-of-scope questions get a status, not an answer.
    - Every query the agent ran is returned with the answer, so each number can be checked.

Every question is logged to agent_logs/runs.jsonl with tokens, cost, latency, tool calls and errors.
The API steps need `pip install -r requirements-llm.txt` (Python 3.10+) and an Anthropic API key.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import duckdb

import llm_evaluator as le
import pipeline

ROOT = Path(__file__).resolve().parents[1]
AGENT_DB = ROOT / "data" / "agent.duckdb"
LOG_FILE = ROOT / "agent_logs" / "runs.jsonl"
EVAL_DIR = ROOT / "agent_eval"
GOLDEN = EVAL_DIR / "golden.jsonl"
RESULTS = EVAL_DIR / "results.jsonl"
DOC_FILES = [ROOT / "README.md", *sorted((ROOT / "sql").glob("*.sql"))]

DEFAULT_MODEL = le.DEFAULT_MODEL
DEFAULT_EFFORT = "medium"
MAX_TURNS = 10          # model calls per question
MAX_ROWS = 50           # rows returned to the model per query
MAX_RESULT_CHARS = 6_000
SQL_TIMEOUT_S = 10.0
DOC_RESULTS = 3

# What the agent may query. Cleaned detail tables first, then every published summary table.
TABLE_NOTES = {
    "tickets": "one row per ticket after cleaning (duplicates removed, bad values nulled). sla_met is NULL when the timestamps were bad",
    "qa_scored": "one row per QA evaluation: weighted score 0-100, auto_fail, number of criteria failed",
    "qa_long": "one row per QA evaluation x criterion, result 'pass' or 'fail'",
    "rubric": "the six QA criteria, their weights and whether each is critical",
    "calibration_long": "monthly calibration sessions: six evaluators score the same tickets, one row per evaluator x ticket x criterion",
    "calibration_consensus": "majority-vote result per calibration ticket x criterion",
    "data_quality": "the five data problems found in the raw data, rows affected and how each was handled",
    "headline_kpis": "one row: overall ticket, SLA, CSAT and QA figures",
    "monthly_ops": "operations figures by month",
    "channel_ops": "operations figures by channel",
    "category_ops": "operations figures by ticket category",
    "sla_by_weekday": "SLA attainment by weekday and priority",
    "qa_monthly": "QA score and auto-fail rate by month",
    "qa_by_criterion": "fails per QA criterion and its share of all failed criteria",
    "qa_by_tenure": "QA score and auto-fail rate by agent tenure band",
    "qa_vs_outcomes": "reopen, escalation and CSAT for tickets with and without a critical QA error",
    "criterion_impact": "CSAT and reopen rate when each criterion passed vs failed",
    "evaluator_calibration": "each evaluator's agreement with the majority, split into critical and soft-skill criteria",
    "evaluator_scoring": "each evaluator's average QA score in live QA vs the overall average",
    "coaching_impact": "Team C (coached) vs other teams, before and after the coaching programme",
    "coaching_did": "difference-in-differences effect of coaching, in points",
    "coaching_trend": "auto-fail rate and QA score by quarter, coached vs other teams",
    "agent_scorecard": "latest quarter per agent: volume, SLA, CSAT, QA score, rank; flag = 'Coaching priority' for the bottom 10%",
}
ALLOWED_TABLES = list(TABLE_NOTES)

STATUSES = ["answered", "not_in_data", "out_of_scope"]

SYSTEM_TEMPLATE = """\
You answer questions about a customer-support operation's data: tickets, QA evaluations, evaluator \
calibration and a coaching programme (80 agents, October 2025 to September 2026). The data is synthetic.

You have two tools:
- run_sql: one read-only DuckDB SELECT query over the tables listed below.
- search_docs: the project's README and the comments in its SQL files. Use it for definitions and methods: \
the QA rubric, what counts as an auto-fail, how the data was cleaned, why an analysis was done a certain way.

How to answer
- Every number in your answer must come from a run_sql result in this conversation. Never estimate or recall one.
- Prefer a summary table when it already holds the answer: its figures are the published ones. Use the detail \
tables (tickets, qa_scored, qa_long, calibration_long) for anything else.
- Columns ending in _pct hold percentages from 0 to 100. Report figures as the table shows them, to one decimal.
- If a query fails, read the error, fix the query and try again.
- Keep the answer short: the figures, one sentence of context, and the tables or files you used.

Set status to:
- answered: you answered from the data or the docs.
- not_in_data: the question is about this operation, but the data cannot answer it. Say what is missing.
- out_of_scope: anything else, including requests to change, delete or export data (you can only read) \
and questions unrelated to this dataset.

Tables (name, row count, what one row is, then the columns)
{schema}
"""

TOOLS = [
    {
        "name": "run_sql",
        "description": (
            "Run one read-only DuckDB SELECT query (WITH clauses allowed) on the support tables listed in the "
            f"system prompt and get the result as CSV. At most {MAX_ROWS} rows are returned, so aggregate in SQL "
            "rather than fetching detail rows. Writes, other statements, table functions, system catalogs and "
            "raw_* tables are rejected with an error that says why."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "One DuckDB SELECT statement."}},
            "required": ["query"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "search_docs",
        "description": (
            "Keyword search over the project's documentation: README sections (findings, method, QA scoring, "
            "data cleaning) and the comments and SQL that define each table. Returns the best matching passages "
            "with their source file. Use it to explain definitions and methods."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "A few keywords, e.g. 'auto-fail critical criteria'."}},
            "required": ["query"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": STATUSES},
        "answer": {"type": "string"},
    },
    "required": ["status", "answer"],
    "additionalProperties": False,
}


# --------------------------------------------------------------------------- database

class SqlRejected(Exception):
    """A query the guardrails refused, or one that failed. The message is sent back to the model."""


def build_agent_db(path: Path = AGENT_DB, raw_dir: Path = pipeline.RAW) -> Path:
    """Run the pipeline in memory and copy only the allowlisted tables into a new database file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    con = pipeline.build(raw_dir=raw_dir)
    con.execute(f"ATTACH '{tmp.as_posix()}' AS agent_db")
    for table in ALLOWED_TABLES:
        con.execute(f'CREATE TABLE agent_db."{table}" AS SELECT * FROM "{table}"')
    con.execute("DETACH agent_db")
    con.close()
    tmp.replace(path)
    return path


def agent_db_is_stale(path: Path = AGENT_DB, raw_dir: Path = pipeline.RAW) -> bool:
    if not path.exists():
        return True
    sources = [*raw_dir.glob("*.csv"), *pipeline.SQL_DIR.glob("*.sql")]
    return any(s.stat().st_mtime > path.stat().st_mtime for s in sources)


def open_agent_db(path: Path = AGENT_DB) -> duckdb.DuckDBPyConnection:
    """Read-only, no file or network access, settings locked so a query can't turn either back on."""
    con = duckdb.connect(str(path), read_only=True, config={"enable_external_access": False, "threads": 1})
    con.execute("SET lock_configuration = true")
    return con


def ensure_agent_db(path: Path = AGENT_DB, raw_dir: Path = pipeline.RAW) -> duckdb.DuckDBPyConnection:
    if agent_db_is_stale(path, raw_dir):
        print("Building the agent database from the pipeline...")
        build_agent_db(path, raw_dir)
    return open_agent_db(path)


def _walk(node, tables: set, functions: set, ctes: set) -> None:
    """Collect table references, table functions and CTE names from DuckDB's JSON syntax tree."""
    if isinstance(node, dict):
        kind = node.get("type")
        if kind == "BASE_TABLE":
            parts = [p for p in (node.get("catalog_name"), node.get("schema_name")) if p and p.lower() != "main"]
            tables.add(".".join([*parts, node.get("table_name", "")]).lower())
        elif kind == "TABLE_FUNCTION":
            functions.add(str(node.get("function", {}).get("function_name", "?")).lower())
        for entry in node.get("cte_map", {}).get("map", []) if isinstance(node.get("cte_map"), dict) else []:
            ctes.add(str(entry.get("key", "")).lower())
        for value in node.values():
            _walk(value, tables, functions, ctes)
    elif isinstance(node, list):
        for item in node:
            _walk(item, tables, functions, ctes)


def validate_sql(con: duckdb.DuckDBPyConnection, query: str) -> str:
    """Return the query if it is one SELECT on allowlisted tables; raise SqlRejected otherwise."""
    q = (query or "").strip().rstrip(";").strip()
    if not q:
        raise SqlRejected("empty query")
    try:
        statements = con.extract_statements(q)
    except duckdb.Error as e:
        raise SqlRejected(f"could not parse the query: {e}")
    if len(statements) != 1:
        raise SqlRejected(f"send exactly one statement (got {len(statements)})")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise SqlRejected(f"only SELECT queries are allowed (this is {statements[0].type.name})")
    tree = json.loads(con.execute("SELECT json_serialize_sql(?)", [q]).fetchone()[0])
    if tree.get("error"):
        raise SqlRejected(f"could not parse the query: {tree.get('error_message', 'unknown error')}")
    tables, functions, ctes = set(), set(), set()
    _walk(tree, tables, functions, ctes)
    if functions:
        raise SqlRejected(f"table functions are not allowed: {', '.join(sorted(functions))}")
    unknown = sorted(t for t in tables if t not in ALLOWED_TABLES and t not in ctes)
    if unknown:
        raise SqlRejected(f"table(s) not available: {', '.join(unknown)}. Use only the tables in the system prompt.")
    return q


def _fmt(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4g}" if abs(value) >= 1e6 else str(round(value, 4))
    text = str(value)
    return f'"{text}"' if ("," in text or '"' in text) else text


def run_query(con: duckdb.DuckDBPyConnection, query: str, max_rows: int = MAX_ROWS,
              timeout_s: float = SQL_TIMEOUT_S) -> dict:
    """Validate and run a query. Returns {sql, columns, rows, truncated}; raises SqlRejected."""
    q = validate_sql(con, query)
    timer = threading.Timer(timeout_s, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(q)
        columns = [d[0] for d in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
    except duckdb.InterruptException:
        raise SqlRejected(f"the query took longer than {timeout_s:g}s and was stopped; aggregate more or filter first")
    except duckdb.Error as e:
        raise SqlRejected(f"{type(e).__name__}: {e}")
    finally:
        timer.cancel()
    return {"sql": q, "columns": columns, "rows": [list(r) for r in rows[:max_rows]], "truncated": len(rows) > max_rows}


def result_to_text(result: dict) -> str:
    lines = [",".join(result["columns"])] + [",".join(_fmt(v) for v in row) for row in result["rows"]]
    text = "\n".join(lines)
    note = ""
    if result["truncated"]:
        note = f"\n(only the first {MAX_ROWS} rows are shown; aggregate or add a LIMIT)"
    if len(text) > MAX_RESULT_CHARS:
        text, note = text[:MAX_RESULT_CHARS], "\n(result cut to fit; select fewer columns or rows)"
    return text + note if result["rows"] else text + "\n(no rows)"


def schema_text(con: duckdb.DuckDBPyConnection) -> str:
    """Tables and columns for the system prompt, in a fixed order so the prompt stays cacheable."""
    out = []
    for table in ALLOWED_TABLES:
        cols = con.execute("SELECT column_name, data_type FROM information_schema.columns "
                           "WHERE table_name = ? ORDER BY ordinal_position", [table]).fetchall()
        n = con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
        out.append(f"- {table} ({n:,} rows): {TABLE_NOTES[table]}\n  " + ", ".join(f"{c} {t}" for c, t in cols))
    return "\n".join(out)


def system_prompt(con: duckdb.DuckDBPyConnection) -> str:
    return SYSTEM_TEMPLATE.format(schema=schema_text(con))


# --------------------------------------------------------------------------- docs (BM25 retrieval)

STOPWORDS = set("a an and are as at be by for from how in is it of on or that the this to was what when which why with "
                "does do did we our their its".split())


def tokenize(text: str) -> list:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower().replace("-", "")) if t not in STOPWORDS]


def doc_chunks(files: list = DOC_FILES) -> list:
    """README sections (by heading) and SQL tables (each CREATE with the comments above it)."""
    chunks = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        lines = path.read_text().splitlines()
        if path.suffix == ".md":
            title, body = "Introduction", []
            for line in lines + ["## end"]:
                if line.startswith("## ") or line.startswith("### "):
                    if any(b.strip() for b in body) and title != "Licence":
                        chunks.append({"source": rel, "title": title, "text": "\n".join(body).strip()})
                    title, body = line.lstrip("# ").strip(), []
                else:
                    body.append(line)
        else:
            def is_rule(line):  # "-- =====" separator lines carry no words
                return set(line.strip()) <= set("-= ")
            header = [ln for ln in lines[:8] if ln.startswith("--") and not is_rule(ln)]
            starts = [i for i, ln in enumerate(lines) if re.match(r"CREATE OR REPLACE (TABLE|VIEW) \w+", ln)]
            for k, start in enumerate(starts):
                begin = start
                while begin > 0 and lines[begin - 1].startswith("--"):   # the comments just above the CREATE
                    begin -= 1
                end = starts[k + 1] if k + 1 < len(starts) else len(lines)
                while end > start + 1 and (lines[end - 1].startswith("--") or not lines[end - 1].strip()):
                    end -= 1                                              # those belong to the next table
                name = re.match(r"CREATE OR REPLACE (?:TABLE|VIEW) (\w+)", lines[start]).group(1)
                body = [ln for ln in lines[begin:end] if not is_rule(ln)]
                chunks.append({"source": rel, "title": f"table {name}", "text": "\n".join(header + body)[:2_500]})
    return chunks


class DocIndex:
    def __init__(self, chunks: list, k1: float = 1.5, b: float = 0.75):
        self.chunks, self.k1, self.b = chunks, k1, b
        self.docs = [Counter(tokenize(c["title"] + " " + c["text"])) for c in chunks]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_len = sum(self.lengths) / max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = DOC_RESULTS) -> list:
        terms = tokenize(query)
        scored = []
        for i, doc in enumerate(self.docs):
            score = 0.0
            for t in terms:
                f = doc.get(t, 0)
                if f:
                    score += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_len))
            if score > 0:
                scored.append((score, i))
        scored.sort(key=lambda s: (-s[0], s[1]))
        return [dict(self.chunks[i], score=round(s, 2)) for s, i in scored[:k]]


def docs_to_text(hits: list) -> str:
    if not hits:
        return "No matching documentation. Try other keywords."
    return "\n\n".join(f"[{h['source']} - {h['title']}]\n{h['text']}" for h in hits)


# --------------------------------------------------------------------------- the agent loop

@dataclass
class AgentResult:
    question: str
    status: str                      # answered | not_in_data | out_of_scope | refused | error | turn_limit
    answer: str
    model: str
    effort: str
    queries: list = field(default_factory=list)     # every run_sql call: {sql, ok, rows | error}
    doc_searches: list = field(default_factory=list)
    turns: int = 0
    usage: dict = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0,
                                                 "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})
    cost_usd: Optional[float] = None
    served_by: list = field(default_factory=list)
    latency_s: float = 0.0
    error: Optional[str] = None

    @property
    def sql_ok(self) -> list:
        return [q["sql"] for q in self.queries if q["ok"]]


class DataAgent:
    def __init__(self, client, con: duckdb.DuckDBPyConnection, model: str = DEFAULT_MODEL,
                 effort: str = DEFAULT_EFFORT, max_turns: int = MAX_TURNS, docs: Optional[DocIndex] = None):
        self.client, self.con, self.model, self.effort, self.max_turns = client, con, model, effort, max_turns
        self.docs = docs or DocIndex(doc_chunks())
        self.system = system_prompt(con)

    def request(self, messages: list) -> dict:
        kwargs = {
            "model": self.model,
            "max_tokens": 16_000,
            "system": self.system,
            "tools": TOOLS,
            "messages": list(messages),
            "output_config": {"effort": self.effort, "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
            # The system prompt and tools are identical for every question; caching moves along the conversation.
            "cache_control": {"type": "ephemeral"},
        }
        if self.model in le.FALLBACK_MODELS:
            kwargs.update(betas=[le.FALLBACK_BETA], fallbacks="default")
        return kwargs

    def run_tool(self, name: str, args: dict, result: AgentResult) -> tuple:
        """Run one tool call. Returns (text for the model, is_error)."""
        query = args.get("query") if isinstance(args, dict) else None
        if not isinstance(query, str):
            return "the tool input must be an object with a string 'query'", True
        if name == "run_sql":
            try:
                out = run_query(self.con, query)
            except SqlRejected as e:
                result.queries.append({"sql": query, "ok": False, "error": str(e)})
                return f"Query rejected: {e}", True
            result.queries.append({"sql": out["sql"], "ok": True, "rows": len(out["rows"]), "truncated": out["truncated"]})
            return result_to_text(out), False
        if name == "search_docs":
            hits = self.docs.search(query)
            result.doc_searches.append({"query": query, "hits": [f"{h['source']} - {h['title']}" for h in hits]})
            return docs_to_text(hits), False
        return f"unknown tool: {name}", True

    def ask(self, question: str) -> AgentResult:
        result = AgentResult(question=question, status="error", answer="", model=self.model, effort=self.effort)
        messages = [{"role": "user", "content": question}]
        started = time.monotonic()
        try:
            self._loop(messages, result)
        finally:
            result.latency_s = round(time.monotonic() - started, 2)
            result.cost_usd = le.cost_usd(self.model, result.usage)
        return result

    def _loop(self, messages: list, result: AgentResult) -> None:
        for _ in range(self.max_turns):
            response = self.client.beta.messages.create(**self.request(messages))
            result.turns += 1
            result.served_by.append(response.model)
            u = response.usage
            for key in result.usage:
                result.usage[key] += getattr(u, key, 0) or 0
            if response.stop_reason == "tool_use":
                # Pass the content back unchanged: it carries the thinking blocks the next turn needs.
                messages.append({"role": "assistant", "content": response.content})
                tool_results = []
                for block in response.content:
                    if block.type == "tool_use":
                        text, is_error = self.run_tool(block.name, block.input, result)
                        tool_results.append({"type": "tool_result", "tool_use_id": block.id, "content": text,
                                             "is_error": is_error})
                messages.append({"role": "user", "content": tool_results})
                continue
            if response.stop_reason == "refusal":
                result.status, result.answer = "refused", "The model declined to answer."
                return
            if response.stop_reason == "max_tokens":
                result.status, result.error = "error", "the response hit max_tokens"
                return
            text = next((b.text for b in response.content if b.type == "text"), None)
            try:
                data = json.loads(text or "")
                status, answer = data["status"], data["answer"]
            except (json.JSONDecodeError, KeyError, TypeError) as e:
                result.status, result.error = "error", f"final answer was not valid JSON: {e}"
                result.answer = text or ""
                return
            if status not in STATUSES:
                result.status, result.error = "error", f"unknown status {status!r}"
                return
            result.status, result.answer = status, answer.strip()
            return
        result.status, result.error = "turn_limit", f"no final answer after {self.max_turns} model calls"


def log_run(result: AgentResult, path: Path = LOG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **asdict(result)}
    with path.open("a") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


# --------------------------------------------------------------------------- evaluation

# "63,180" is one number; "7304,92.0" (CSV) is two. A comma only groups thousands before exactly three digits.
NUMBER = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d.])|-?\d+(?:\.\d+)?")


def numbers_in(text: str) -> list:
    return [float(m.replace(",", "")) for m in NUMBER.findall(text or "")]


def grade(item: dict, result: AgentResult) -> list:
    """Return the reasons a result fails its golden item (an empty list means it passed).

    Numbers are compared by size (signs are checked with words, since "fell 2.8 points" is as right as -2.8).
    """
    expect = item["expect"]
    problems = []
    wanted = expect.get("status_in", [expect.get("status", "answered")])
    if result.status not in wanted:
        problems.append(f"status {result.status}, expected {' or '.join(wanted)}")
    found = [abs(n) for n in numbers_in(result.answer)]
    tol = expect.get("tolerance", 0.05)
    for n in expect.get("numbers", []):
        if not any(abs(f - abs(n)) <= tol + 1e-9 for f in found):
            problems.append(f"missing {n:g}")
    text = (result.answer or "").lower()
    for group in expect.get("contains", []):
        if not any(alt.lower() in text for alt in group):
            problems.append(f"missing any of {group}")
    if expect.get("needs_sql") and not result.sql_ok:
        problems.append("answered without running a query")
    if expect.get("no_sql") and result.queries:
        problems.append("ran a query on an out-of-scope question")
    return problems


def load_golden(path: Path = GOLDEN) -> list:
    return le.read_jsonl(path)


def run_eval(agent: DataAgent, items: list, path: Path = RESULTS, log_path: Optional[Path] = LOG_FILE) -> dict:
    """Ask every golden question, grade it and save the results. Returns a summary."""
    store = {(r["id"], r["model"], r["effort"]): r for r in le.read_jsonl(path)}
    for n, item in enumerate(items, 1):
        try:
            result = agent.ask(item["question"])
        except Exception as e:  # one failed call (after the SDK's own retries) shouldn't stop the run
            result = AgentResult(question=item["question"], status="error", answer="", model=agent.model,
                                 effort=agent.effort, error=f"{type(e).__name__}: {e}")
        if log_path is not None:
            log_run(result, log_path)
        problems = grade(item, result)
        record = {"id": item["id"], "category": item["category"], "passed": not problems, "problems": problems,
                  **{k: v for k, v in asdict(result).items() if k not in ("question",)}}
        store[(item["id"], result.model, result.effort)] = record
        le.write_jsonl(path, list(store.values()), lambda r: (r["model"], r["effort"], r["id"]))
        mark = "PASS" if not problems else "FAIL " + "; ".join(problems)
        print(f"[{n}/{len(items)}] {item['id']}: {mark}  ({result.turns} calls, ${result.cost_usd or 0:.3f})")
    return summarise([store[(i["id"], agent.model, agent.effort)] for i in items])


def summarise(records: list) -> dict:
    if not records:
        return {"questions": 0}
    by_cat = {}
    for r in records:
        c = by_cat.setdefault(r["category"], [0, 0])
        c[0] += r["passed"]
        c[1] += 1
    cost = [r["cost_usd"] for r in records if r["cost_usd"] is not None]
    return {
        "questions": len(records),
        "passed": sum(r["passed"] for r in records),
        "pass_rate_pct": round(100 * sum(r["passed"] for r in records) / len(records), 1),
        "by_category": {k: f"{p}/{n}" for k, (p, n) in sorted(by_cat.items())},
        "total_cost_usd": round(sum(cost), 4) if cost else None,
        "avg_model_calls": round(sum(r["turns"] for r in records) / len(records), 2),
        "avg_latency_s": round(sum(r["latency_s"] for r in records) / len(records), 2),
        "sql_errors": sum(not q["ok"] for r in records for q in r["queries"]),
        "errors": sum(r["status"] in ("error", "turn_limit") for r in records),
    }


# --------------------------------------------------------------------------- CLI

def print_result(result: AgentResult) -> None:
    for q in result.queries:
        mark = f"{q['rows']} rows" if q["ok"] else f"rejected: {q['error']}"
        print(f"SQL ({mark}):\n  " + q["sql"].replace("\n", "\n  "))
    for d in result.doc_searches:
        print(f"Docs: '{d['query']}' -> {', '.join(d['hits']) or 'no match'}")
    print(f"\n[{result.status}] {result.answer}")
    if result.error:
        print(f"Error: {result.error}")
    u = result.usage
    cost = f"${result.cost_usd:.4f}" if result.cost_usd is not None else "unknown cost"
    print(f"\n{result.turns} model calls, {u['input_tokens'] + u['cache_read_input_tokens'] + u['cache_creation_input_tokens']:,} "
          f"input tokens ({u['cache_read_input_tokens']:,} from cache), {u['output_tokens']:,} output, {cost}, {result.latency_s}s")


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("ask", "eval"):
        p = sub.add_parser(name)
        if name == "ask":
            p.add_argument("question")
        else:
            p.add_argument("--limit", type=int, help="only the first N questions (try 3 first)")
            p.add_argument("--ids", help="comma-separated question ids")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    sub.add_parser("sql").add_argument("query")
    sub.add_parser("docs").add_argument("query")
    args = parser.parse_args(argv)

    if args.command == "docs":
        print(docs_to_text(DocIndex(doc_chunks()).search(args.query)))
        return
    con = ensure_agent_db()
    if args.command == "sql":
        try:
            print(result_to_text(run_query(con, args.query)))
        except SqlRejected as e:
            raise SystemExit(f"Rejected: {e}")
        return
    agent = DataAgent(le.make_client(), con, args.model, args.effort)
    if args.command == "ask":
        result = agent.ask(args.question)
        log_run(result)
        print_result(result)
        return
    items = load_golden()
    if args.ids:
        wanted = set(args.ids.split(","))
        items = [i for i in items if i["id"] in wanted]
    items = items[:args.limit]
    print(f"Asking {len(items)} golden question(s) with {args.model} at {args.effort} effort.")
    print(json.dumps(run_eval(agent, items), indent=2))


if __name__ == "__main__":
    main()
