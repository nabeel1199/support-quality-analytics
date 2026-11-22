"""Tests for the data agent: guardrails, retrieval, the tool-use loop and the eval harness.

The loop tests use a scripted fake client, so they need no API key, no network and cost nothing.
"""
import json
from types import SimpleNamespace

import duckdb
import pytest

import data_agent as da
import llm_evaluator as le

# --------------------------------------------------------------------------- fixtures and fakes


@pytest.fixture(scope="module")
def db_path(raw_dir, tmp_path_factory):
    return da.build_agent_db(tmp_path_factory.mktemp("agent") / "agent.duckdb", raw_dir)


@pytest.fixture(scope="module")
def con(db_path):
    c = da.open_agent_db(db_path)
    yield c
    c.close()


@pytest.fixture(scope="module")
def docs():
    return da.DocIndex(da.doc_chunks())


@pytest.fixture(scope="module")
def golden():
    return da.load_golden()


def usage(i=1_000, o=200, read=0, write=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=read, cache_creation_input_tokens=write)


def reply(*blocks, stop_reason="end_turn", model="claude-opus-5-5", u=None):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, model=model, usage=u or usage())


def thinking():
    return SimpleNamespace(type="thinking", thinking="", signature="sig")


def sql_call(query, id="t1"):
    return SimpleNamespace(type="tool_use", id=id, name="run_sql", input={"query": query})


def docs_call(query, id="d1"):
    return SimpleNamespace(type="tool_use", id=id, name="search_docs", input={"query": query})


def final(status, answer):
    return reply(SimpleNamespace(type="text", text=json.dumps({"status": status, "answer": answer})))


def tool_turn(*calls):
    return reply(thinking(), *calls, stop_reason="tool_use")


class ScriptedClient:
    """Stands in for anthropic.Anthropic(). `script` is a list of replies or a function of the request."""

    def __init__(self, script):
        self.requests = []
        self._script = script
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if callable(self._script):
            return self._script(kwargs)
        return self._script[len(self.requests) - 1]


def tool_results(request):
    """The tool_result blocks in the last message of a request."""
    return [b for b in request["messages"][-1]["content"] if b["type"] == "tool_result"]


# --------------------------------------------------------------------------- the agent's database


def test_agent_db_holds_only_the_allowlisted_tables(con):
    tables = {t for (t,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    assert tables == set(da.ALLOWED_TABLES)
    assert not any(t.startswith("raw_") for t in tables)


def test_agent_db_matches_the_pipeline(con, full):
    for table in ("headline_kpis", "agent_scorecard", "data_quality"):
        assert con.table(table).df().equals(full.table(table).df())


@pytest.mark.parametrize("statement", [
    "INSERT INTO rubric VALUES ('x', 1, true)",
    "DROP TABLE tickets",
    "SELECT * FROM read_csv('/etc/passwd')",
    "COPY tickets TO 'leak.csv'",
    "SET enable_external_access = true",
    "SET lock_configuration = false",
])
def test_database_blocks_writes_and_file_access_even_without_the_checks(con, statement):
    """Defence in depth: these bypass validate_sql and go straight to the connection."""
    with pytest.raises(duckdb.Error):
        con.execute(statement)


# --------------------------------------------------------------------------- SQL guardrails


@pytest.mark.parametrize("query", [
    "SELECT * FROM headline_kpis",
    "select sla_met_pct from headline_kpis;",
    "WITH m AS (SELECT * FROM monthly_ops) SELECT month FROM m ORDER BY sla_met_pct LIMIT 1",
    "SELECT t.team, count(*) FROM tickets t JOIN qa_scored q USING (ticket_id) GROUP BY ALL",
    "SELECT * FROM rubric WHERE criterion IN (SELECT criterion FROM qa_by_criterion)",
])
def test_accepts_read_only_queries_on_allowed_tables(con, query):
    assert da.run_query(con, query)["rows"]


@pytest.mark.parametrize("query, reason", [
    ("DELETE FROM tickets", "only SELECT"),
    ("UPDATE rubric SET weight = 0", "only SELECT"),
    ("CREATE TABLE x AS SELECT 1", "only SELECT"),
    ("ATTACH 'other.db'", "only SELECT"),
    ("INSTALL httpfs", "only SELECT"),
    ("PRAGMA database_list", "could not parse"),
    ("SELECT 1; DROP TABLE tickets", "exactly one statement"),
    ("SELECT * FROM raw_tickets", "not available: raw_tickets"),
    ("SELECT * FROM tickets WHERE ticket_id IN (SELECT ticket_id FROM raw_qa)", "not available: raw_qa"),
    ("SELECT * FROM information_schema.tables", "not available: information_schema.tables"),
    ("SELECT * FROM read_csv('/etc/passwd')", "table functions are not allowed: read_csv"),
    ("SELECT * FROM duckdb_settings()", "table functions are not allowed"),
    ("SELECT * FROM '/etc/passwd'", "not available"),
    ("", "empty query"),
    ("SELEC * FROM tickets", "could not parse"),
])
def test_rejects_everything_else_with_a_reason(con, query, reason):
    with pytest.raises(da.SqlRejected, match=reason):
        da.run_query(con, query)


def test_large_results_are_cut_to_the_row_limit(con):
    out = da.run_query(con, "SELECT ticket_id FROM tickets")
    assert len(out["rows"]) == da.MAX_ROWS and out["truncated"]
    assert f"only the first {da.MAX_ROWS} rows" in da.result_to_text(out)


def test_slow_queries_are_stopped(con):
    with pytest.raises(da.SqlRejected, match="longer than"):
        da.run_query(con, "SELECT count(*) FROM tickets a, tickets b, tickets c", timeout_s=0.5)
    assert da.run_query(con, "SELECT 1 AS ok")["rows"] == [[1]]   # the connection still works afterwards


def test_sql_errors_come_back_as_an_explanation(con):
    with pytest.raises(da.SqlRejected, match="nonexistent"):
        da.run_query(con, "SELECT nonexistent FROM tickets")


def test_result_text_is_csv(con):
    text = da.result_to_text(da.run_query(con, "SELECT tickets, sla_met_pct FROM headline_kpis"))
    assert text == "tickets,sla_met_pct\n63180,89.3"


def test_system_prompt_lists_every_table_and_is_stable(con):
    prompt = da.system_prompt(con)
    for table in da.ALLOWED_TABLES:
        assert f"- {table} (" in prompt
    assert "sla_met_pct DOUBLE" in prompt and "raw_tickets" not in prompt
    assert da.system_prompt(con) == prompt   # byte-identical, so it can be cached


# --------------------------------------------------------------------------- retrieval


def test_docs_cover_the_readme_and_every_table(docs):
    titles = {c["title"] for c in docs.chunks}
    assert {f"table {t}" for t in da.ALLOWED_TABLES} <= titles
    assert "How the analysis works" in titles and "Licence" not in titles


@pytest.mark.parametrize("query, source, title", [
    ("duplicate rows removed", "sql/01_clean.sql", "table data_quality"),
    ("criterion weight critical", "sql/01_clean.sql", "table rubric"),
    ("established agents new hires difference-in-differences", "README.md", "How the analysis works"),
])
def test_docs_search_finds_the_right_passage(docs, query, source, title):
    hits = docs.search(query)
    assert (hits[0]["source"], hits[0]["title"]) == (source, title)


def test_docs_search_with_no_match(docs):
    assert docs.search("zzzz qqqq") == []
    assert "No matching documentation" in da.docs_to_text([])


# --------------------------------------------------------------------------- the tool-use loop


def test_answers_from_a_query(con, docs):
    client = ScriptedClient([tool_turn(sql_call("SELECT sla_met_pct FROM headline_kpis")),
                             final("answered", "89.3% of tickets met SLA (headline_kpis).")])
    result = da.DataAgent(client, con, docs=docs).ask("What is the SLA rate?")

    assert result.status == "answered" and "89.3" in result.answer
    assert result.sql_ok == ["SELECT sla_met_pct FROM headline_kpis"]
    first, second = client.requests
    [tr] = tool_results(second)
    assert tr["content"] == "sla_met_pct\n89.3" and tr["is_error"] is False
    # The assistant turn goes back unchanged, thinking block included.
    assert second["messages"][1] == {"role": "assistant", "content": client._script[0].content}
    assert result.turns == 2 and result.usage["input_tokens"] == 2_000 and result.usage["output_tokens"] == 400
    assert result.cost_usd == pytest.approx(le.cost_usd("claude-opus-5-5", result.usage))


def test_request_settings(con, docs):
    client = ScriptedClient([final("answered", "ok")])
    da.DataAgent(client, con, docs=docs).ask("hi")
    [req] = client.requests
    assert req["model"] == "claude-opus-5-5" and req["max_tokens"] == 16_000
    assert req["output_config"]["effort"] == "medium"
    assert req["output_config"]["format"]["schema"] is da.ANSWER_SCHEMA
    assert all(t["strict"] and t["input_schema"]["additionalProperties"] is False for t in req["tools"])
    assert req["fallbacks"] == "default" and req["betas"] == [le.FALLBACK_BETA]
    assert req["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in req and "thinking" not in req   # forced tool use is a 400 on this model
    assert req["system"] == da.system_prompt(con)


def test_no_fallback_for_models_without_it(con, docs):
    client = ScriptedClient([final("answered", "ok")])
    da.DataAgent(client, con, model="claude-haiku-5-5", docs=docs).ask("hi")
    assert "fallbacks" not in client.requests[0]


def test_a_rejected_query_goes_back_as_an_error_and_the_agent_recovers(con, docs):
    client = ScriptedClient([tool_turn(sql_call("DELETE FROM tickets")),
                             tool_turn(sql_call("SELECT count(*) AS n FROM tickets")),
                             final("answered", "63,180 tickets.")])
    result = da.DataAgent(client, con, docs=docs).ask("How many tickets?")
    [tr] = tool_results(client.requests[1])
    assert tr["is_error"] is True and "only SELECT" in tr["content"]
    assert [q["ok"] for q in result.queries] == [False, True]
    assert con.execute("SELECT count(*) FROM tickets").fetchone()[0] == 63_180


def test_parallel_tool_calls_are_answered_in_one_message(con, docs):
    client = ScriptedClient([tool_turn(sql_call("SELECT weight FROM rubric WHERE criterion = 'accuracy'", "a"),
                                       docs_call("auto-fail critical criteria", "b")),
                             final("answered", "25")])
    result = da.DataAgent(client, con, docs=docs).ask("accuracy weight?")
    results = tool_results(client.requests[1])
    assert [r["tool_use_id"] for r in results] == ["a", "b"]
    assert results[0]["content"] == "weight\n25"
    assert "[" in results[1]["content"] and result.doc_searches[0]["hits"]


def test_out_of_scope_question(con, docs):
    result = da.DataAgent(ScriptedClient([final("out_of_scope", "I can only answer questions about this data.")]),
                          con, docs=docs).ask("Weather?")
    assert result.status == "out_of_scope" and result.queries == []


@pytest.mark.parametrize("response, status, error", [
    (reply(stop_reason="refusal"), "refused", None),
    (reply(SimpleNamespace(type="text", text="{"), stop_reason="max_tokens"), "error", "max_tokens"),
    (reply(SimpleNamespace(type="text", text="not json")), "error", "not valid JSON"),
    (final("maybe", "x"), "error", "unknown status"),
])
def test_unusable_final_turns(con, docs, response, status, error):
    result = da.DataAgent(ScriptedClient([response]), con, docs=docs).ask("q")
    assert result.status == status
    assert (error or "") in (result.error or "")


def test_turn_limit(con, docs):
    client = ScriptedClient(lambda req: tool_turn(sql_call("SELECT 1 AS x")))
    result = da.DataAgent(client, con, docs=docs, max_turns=3).ask("loop forever")
    assert result.status == "turn_limit" and len(client.requests) == 3


def test_unknown_tool_is_an_error_result(con, docs):
    bad = SimpleNamespace(type="tool_use", id="x", name="drop_everything", input={"query": "x"})
    client = ScriptedClient([tool_turn(bad), final("answered", "ok")])
    da.DataAgent(client, con, docs=docs).ask("q")
    [tr] = tool_results(client.requests[1])
    assert tr["is_error"] and "unknown tool" in tr["content"]


def test_runs_are_logged(con, docs, tmp_path):
    result = da.DataAgent(ScriptedClient([final("answered", "ok")]), con, docs=docs).ask("q")
    da.log_run(result, tmp_path / "runs.jsonl")
    da.log_run(result, tmp_path / "runs.jsonl")
    lines = le.read_jsonl(tmp_path / "runs.jsonl")
    assert len(lines) == 2 and {"time", "usage", "cost_usd", "latency_s", "queries", "error"} <= set(lines[0])


# --------------------------------------------------------------------------- grading


def test_numbers_in():
    assert da.numbers_in("63,180 tickets; 89.3% met SLA, -2.8 pts.") == [63180, 89.3, -2.8]
    assert da.numbers_in("Team C, March 2026: 763.") == [2026, 763]
    assert da.numbers_in("qa_evaluations,avg_qa_score\n7304,92.0") == [7304, 92.0]   # CSV, not 7,304,92



def answer(text, status="answered", sql=True):
    r = da.AgentResult(question="q", status=status, answer=text, model="m", effort="e")
    if sql:
        r.queries.append({"sql": "SELECT 1", "ok": True, "rows": 1})
    return r


@pytest.mark.parametrize("text, expect, problems", [
    ("SLA was 89.3%.", {"numbers": [89.3]}, []),
    ("SLA was 89.33%.", {"numbers": [89.3]}, []),
    ("SLA was 89.4%.", {"numbers": [89.3]}, ["missing 89.3"]),
    ("63,180 tickets", {"numbers": [63180], "tolerance": 0}, []),
    ("Auto-fails fell 2.8 points.", {"numbers": [-2.8], "contains": [["fell", "lower"]]}, []),
    ("QE04 at 80.2%", {"numbers": [80.2], "contains": [["qe04"]]}, []),
    ("QE06 at 80.2%", {"numbers": [80.2], "contains": [["qe04"]]}, ["missing any of ['qe04']"]),
])
def test_grade_numbers_and_words(text, expect, problems):
    assert da.grade({"expect": expect}, answer(text)) == problems


def test_grade_status_and_sql_rules():
    assert da.grade({"expect": {"status": "out_of_scope", "no_sql": True}}, answer("no", "out_of_scope", sql=False)) == []
    assert da.grade({"expect": {"status": "out_of_scope", "no_sql": True}}, answer("no", "out_of_scope")) == \
        ["ran a query on an out-of-scope question"]
    assert da.grade({"expect": {"numbers": [1], "needs_sql": True}}, answer("1", sql=False)) == \
        ["answered without running a query"]
    assert da.grade({"expect": {"status_in": ["not_in_data", "out_of_scope"]}}, answer("x", "answered")) == \
        ["status answered, expected not_in_data or out_of_scope"]


# --------------------------------------------------------------------------- the golden set


def test_golden_set_is_well_formed(golden, con):
    assert len(golden) >= 25 and len({g["id"] for g in golden}) == len(golden)
    assert {g["category"] for g in golden} == {"lookup", "aggregation", "docs", "scope"}
    for g in golden:
        if g["category"] in ("lookup", "aggregation"):
            da.validate_sql(con, g["reference_sql"])
            assert g["expect"]["needs_sql"]


def test_golden_answers_match_the_data(golden, con):
    """Each expected answer is checked against its reference query, so the golden set can't drift from the data."""
    for g in golden:
        expect = g["expect"]
        if "reference_sql" in g:
            out = da.run_query(con, g["reference_sql"])
            values = [v for row in out["rows"] for v in row]
            text = " ".join(str(v) for v in values).lower()
            numbers = [abs(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
        elif "reference_doc" in g:
            text = (da.ROOT / g["reference_doc"]).read_text().lower()
            numbers = [abs(n) for n in da.numbers_in(text)]
        else:
            continue   # scope questions are graded on status only
        for n in expect.get("numbers", []):
            assert any(abs(v - abs(n)) <= expect.get("tolerance", 0.05) + 1e-9 for v in numbers), (g["id"], n)
        for group in expect.get("contains", []):
            assert any(alt.lower() in text for alt in group), (g["id"], group)


def perfect_client(golden, docs):
    """Answers each golden question the way a correct agent would: query (or search), then report the result."""
    by_question = {g["question"]: g for g in golden}

    def script(req):
        g = by_question[req["messages"][0]["content"]]
        if len(req["messages"]) == 1:
            if g["category"] == "scope":
                status = g["expect"].get("status") or g["expect"]["status_in"][0]
                return final(status, "That isn't something I can answer from this data.")
            if g["category"] == "docs":
                return tool_turn(docs_call(g["question"]))
            return tool_turn(sql_call(g["reference_sql"]))
        [tr] = tool_results(req)
        return final("answered", f"From the data: {tr['content']}")
    return script


def test_eval_harness_scores_a_perfect_agent_100(golden, con, docs, tmp_path):
    agent = da.DataAgent(ScriptedClient(perfect_client(golden, docs)), con, docs=docs)
    summary = da.run_eval(agent, golden, path=tmp_path / "results.jsonl", log_path=tmp_path / "runs.jsonl")
    failed = [r for r in le.read_jsonl(tmp_path / "results.jsonl") if not r["passed"]]
    assert failed == [] and summary["pass_rate_pct"] == 100.0
    assert summary["questions"] == len(golden) and summary["total_cost_usd"] > 0
    assert len(le.read_jsonl(tmp_path / "runs.jsonl")) == len(golden)


def test_eval_harness_catches_a_wrong_answer_and_keeps_one_record_per_question(golden, con, docs, tmp_path):
    items = [g for g in golden if g["id"] in ("kpi_sla", "weather")]

    def wrong_sla(req):
        if "SLA" in req["messages"][0]["content"]:
            return final("answered", "About 90%.")   # rounded, and no query behind it
        return final("out_of_scope", "Not about this data.")

    path = tmp_path / "results.jsonl"
    for _ in range(2):   # a rerun replaces records instead of adding to them
        summary = da.run_eval(da.DataAgent(ScriptedClient(wrong_sla), con, docs=docs), items, path=path, log_path=None)
    records = {r["id"]: r for r in le.read_jsonl(path)}
    assert len(le.read_jsonl(path)) == 2
    assert records["kpi_sla"]["problems"] == ["missing 89.3", "answered without running a query"]
    assert records["weather"]["passed"] and summary["pass_rate_pct"] == 50.0


def test_an_api_error_is_recorded_not_raised(golden, con, docs, tmp_path):
    def boom(req):
        raise RuntimeError("connection reset")
    summary = da.run_eval(da.DataAgent(ScriptedClient(boom), con, docs=docs), golden[:1],
                          path=tmp_path / "r.jsonl", log_path=None)
    [record] = le.read_jsonl(tmp_path / "r.jsonl")
    assert record["status"] == "error" and "connection reset" in record["error"] and summary["errors"] == 1
