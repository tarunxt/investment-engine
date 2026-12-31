from datetime import datetime, timedelta, timezone
import pytest
from app.domains.runs.basket_score_history import score_history_view
from app.domains.runs.models import FinalActionableHistory
from app.shared.types import JobStatus
from test_recommendation_audit_integration import db, source  # noqa: F401

AS_OF = datetime(2026, 10, 28, 18, tzinfo=timezone.utc)


@pytest.mark.parametrize("market,portfolio,exchange,other_exchange", [
    ("india", "india", "NSE", "BSE"), ("us", "indmoney_us", "NASDAQ", "NYSE"),
])
def test_analysis_basket_reads_pinned_partial_and_original_history_by_listing(db, market, portfolio, exchange, other_exchange):
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    from app.domains.scorecards.storage import stage_key

    Workflow.__table__.create(db.bind)
    Stage.__table__.create(db.bind)
    end = AS_OF.replace(microsecond=123456)

    def workflow(sequence, owner=1, venue=portfolio):
        entry = Workflow(user_id=owner, portfolio=venue, sequence=sequence, label=str(sequence))
        db.add(entry)
        db.flush()
        return entry

    def saved(symbol, final, venue=exchange, **overrides):
        return {"listing": f"{venue}:{symbol}", "exchange": venue, "symbol": symbol, "final": final,
                "analysis_only": True, "trade_eligible": False, "action": None, "suggested_units": None, **overrides}

    def capture(entry, revision, offset, rows, status="partial"):
        stage = Stage(workflow_id=entry.id, stage=stage_key("final", f"fixture-{revision}", revision), status=status,
                      created_at=(end - offset).replace(tzinfo=None), summary_json={"revision_id": revision, "result": {
                          "schema": "independent-scorecards-v1", "sequence": entry.sequence, "portfolio": entry.portfolio,
                          "revision_id": revision, "analysis_only": status == "partial",
                          "stage2_coverage": {"status": status, "analysis_only": status == "partial"}, "rows": rows,
                      }})
        db.add(stage)
        db.flush()
        return stage

    past = workflow(1)
    capture(past, 10, timedelta(days=2), [saved("STOCK", 44)])
    previous = capture(past, 11, timedelta(days=1), [saved("STOCK", 60), saved("STOCK", 35, other_exchange)])
    capture(past, 12, timedelta(microseconds=-1), [saved("STOCK", 99)])
    published = workflow(2)
    capture(published, 20, timedelta(days=2), [saved("STOCK", 70)], "completed")
    capture(published, 21, timedelta(days=1), [saved("STOCK", 90)])
    capture(workflow(3), 30, timedelta(days=5), [saved("STOCK", 100)])
    capture(workflow(4, owner=2), 40, timedelta(days=1), [saved("STOCK", 100)])
    wrong_portfolio = "indmoney_us" if portfolio == "india" else "india"
    capture(workflow(5, venue=wrong_portfolio), 50, timedelta(days=1), [saved("STOCK", 100)])
    current = workflow(6)
    pin = capture(current, 60, timedelta(), [
        saved("STOCK", 80), saved("ZERO", 0), saved("MISSING", None), saved("INVALID", True),
        saved("TRADE", 50, suggested_units=1), saved("DUPE", 50), saved("DUPE", 52),
        saved("WRONG", 75, listing=f"{exchange}:TRADE"), saved("OTHER", 500),
    ])
    capture(current, 61, timedelta(microseconds=-1), [saved("STOCK", 98)])
    db.commit()

    def read(**overrides):
        return score_history_view(db, **({"user_id": 1, "market": market, "days": 5, "as_of": end, "timezone_name": "UTC",
            "symbols": ["STOCK", "ZERO", "MISSING", "INVALID", "TRADE", "DUPE", "OTHER"],
            "basis": "analysis_workflow_final", "analysis_final_id": pin.id} | overrides))

    result = read()
    assert result["analysis_final_id"] == pin.id and not result["truncated"]
    assert [(r["sequence"], r["score"], r["source"], r.get("final_id")) for r in result["workflow_finals"]
            if r["exchange"] == exchange and r["symbol"] == "STOCK"] == [
        (2, 70, "published", None), (1, 60, "analysis_only", previous.id), (6, 80, "analysis_only", pin.id),
    ]
    assert {(r["exchange"], r["symbol"], r["score"]) for r in result["workflow_finals"]} == {
        (exchange, "STOCK", 60), (exchange, "STOCK", 70), (exchange, "STOCK", 80),
        (exchange, "ZERO", 0), (other_exchange, "STOCK", 35),
    }
    for options in ({"analysis_final_id": None}, {"analysis_final_id": previous.id}, {"user_id": 2},
                    {"market": "us" if market == "india" else "india"}, {"basis": "workflow_final"}):
        with pytest.raises(ValueError):
            read(**options)
    assert [r["score"] for r in read(basis="workflow_final", analysis_final_id=None)["workflow_finals"]] == [70]


def add(db, run, when, score=2.5, venue='NSE'):
    row = FinalActionableHistory(user_id=run.user_id, rebalance_run_id=run.id, market='india', stock_symbol='FIXTUREEQ', covered_at=when, formula_version='score-matrix-v1', formula_inputs_json={'stockExchange': venue}, coverage_status='suggested', score=score, action='Hold')
    db.add(row); db.commit(); return row


def test_window_is_half_open_and_every_completed_run_is_retained_without_daily_averaging(db):
    FinalActionableHistory.__table__.create(db.bind)
    for offset, score in [(0, 3), (1, 1), (2, -1), (5, 2), (6, 2)]:
        run, _ = source(db); add(db, run, AS_OF-timedelta(days=offset), score)
    run, _ = source(db, user=2); add(db, run, AS_OF, 99)
    result = score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='Asia/Kolkata')
    assert len(result['observations']) == 3
    assert [row['score'] for row in result['observations']] == [-1, 1, 3]
    assert all(row['completed'] for row in result['observations'])
    assert not result['truncated']


def test_failed_partial_deleted_and_wrong_market_sources_are_not_completed(db):
    FinalActionableHistory.__table__.create(db.bind)
    run, _ = source(db); run.status = JobStatus.PARTIAL; add(db, run, AS_OF)
    result = score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')
    assert result['observations'][0]['completed'] is False
    assert result['observations'][0]['exchange'] == 'NSE'
    assert score_history_view(db, user_id=2, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')['observations'] == []
    assert score_history_view(db, user_id=1, market='us', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')['observations'] == []


@pytest.mark.parametrize('stage', ['Swing', 'Technical', 'Threats'])
def test_already_persisted_overall_score_is_eligible_from_any_completed_stage(db, stage):
    FinalActionableHistory.__table__.create(db.bind)
    run, _ = source(db)
    run.auto_rebalance_label = f'India Run 1 ({stage} Scan)'
    run.prompt = f'India {stage} Scan'
    add(db, run, AS_OF, score=1.75)
    result = score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')
    assert len(result['observations']) == 1
    assert result['observations'][0]['completed'] is True
    assert result['observations'][0]['score'] == 1.75
    run.status = JobStatus.PARTIAL
    db.commit()
    assert score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')['observations'][0]['completed'] is False


def test_raw_parameter_or_confidence_values_do_not_create_overall_scores(db):
    FinalActionableHistory.__table__.create(db.bind)
    run, job = source(db)
    run.auto_rebalance_label = 'India Run 1 (Technical Scan)'
    run.prompt = '## Technical Scan Input Bundle\nMarket: India equities'
    job.response = '| Exchange | Stock Symbol | Confidence | Score Rationale Technical Setup |\n|---|---|---|---|\n| NSE | FIXTUREEQ | 7.7 | 2.5 |'
    db.commit()
    assert score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')['observations'] == []


def test_invalid_window_or_timezone_never_defaults_to_a_different_scope(db):
    for overrides in [{'days':0}, {'days':3651}, {'as_of': AS_OF.replace(tzinfo=None)}, {'timezone_name':'Invalid/Zone'}, {'symbols':[]}]:
        with pytest.raises(ValueError): score_history_view(db, **({'user_id':1,'market':'india','symbols':['HAL'],'days':5,'as_of':AS_OF,'timezone_name':'UTC'} | overrides))


def test_original_complete_immutable_scores_are_read_without_history_writes_or_latest_revision_guess(db):
    from copy import deepcopy
    from sqlalchemy import select
    from app.domains.recommendation_audit.capture import freeze_input, capture_terminal
    from app.domains.recommendation_audit.schemas import AuditRunContext
    from app.domains.recommendation_audit.models import DecisionRecord
    from test_recommendation_audit import formula
    FinalActionableHistory.__table__.create(db.bind)
    run, job = source(db)
    run.created_at = AS_OF - timedelta(hours=1)
    freeze_input(db, run, [job], AuditRunContext(formula=formula()))
    capture_terminal(db, job); db.commit()
    decision = db.scalar(select(DecisionRecord))
    read = lambda: score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')
    first = read(); assert len(first['observations']) == 1
    assert first['observations'][0]['score'] == float(decision.payload['calculation']['score'])
    assert first['observations'][0]['formula_version'] == 'immutable-captured-formula'
    assert list(db.scalars(select(FinalActionableHistory))) == []
    payload = deepcopy(decision.payload); payload['calculation']['score'] = '2.83'
    db.add(DecisionRecord(user_id=1, run_id=run.id, market='india', symbol='FIXTUREEQ', exchange='NSE', decision_at=decision.decision_at, provenance=decision.provenance, content_hash='a'*64, payload=payload)); db.commit()
    assert read()['observations'] == []
    assert read()['ambiguous_complete_runs'] == 1


def captured_queries(as_of=AS_OF):
    class Capture:
        def __init__(self): self.queries = []
        def execute(self, query): self.queries.append(query); return self
        def all(self): return []
    session = Capture()
    score_history_view(session, user_id=1, market='india', symbols=['HAL'], days=5, as_of=as_of, timezone_name='Asia/Kolkata')
    return session.queries


def test_window_bindings_match_aware_history_and_naive_utc_run_storage():
    from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
    offset = timezone(timedelta(hours=5, minutes=30))
    queries = captured_queries(AS_OF.astimezone(offset))
    bounds = [[value for value in query.compile(dialect=PGDialect_asyncpg()).params.values() if isinstance(value, datetime)] for query in queries]
    assert bounds[0] == [AS_OF-timedelta(days=5), AS_OF]
    assert all(value.tzinfo is not None for value in bounds[0])
    assert bounds[1] == [(AS_OF-timedelta(days=5)).replace(tzinfo=None), AS_OF.replace(tzinfo=None)]
    assert all(value.tzinfo is None for value in bounds[1])


import os
from pathlib import Path
from test_recommendation_audit_postgres import engine  # noqa: F401

@pytest.mark.skipif(not os.getenv('CREDX_AUDIT_TEST_POSTGRES_URL') or os.getenv('CREDX_AUDIT_DISPOSABLE_DB') != '1' or not Path('/.dockerenv').exists(), reason='Disposable PostgreSQL Docker test environment not provided')
def test_real_asyncpg_window_queries_keep_boundary_and_owner_semantics(engine):
    import asyncio
    import asyncpg
    from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
    from app.domains.recommendation_audit.models import DecisionRecord
    schema = engine.get_execution_options()['schema_translate_map'][None]
    dsn = os.environ['CREDX_AUDIT_TEST_POSTGRES_URL'].replace('postgresql+psycopg2://','postgresql://')
    async def check():
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(f'SET search_path TO "{schema}"')
            await connection.execute('CREATE TABLE runs (id INTEGER PRIMARY KEY, user_id INTEGER, created_at TIMESTAMP WITHOUT TIME ZONE); CREATE TABLE final_actionable_history (id INTEGER PRIMARY KEY, user_id INTEGER, market VARCHAR(16), stock_symbol VARCHAR(64), rebalance_run_id INTEGER, covered_at TIMESTAMP WITH TIME ZONE)')
            with pytest.raises(asyncpg.DataError):
                await connection.fetchval('SELECT $1::TIMESTAMP WITHOUT TIME ZONE', AS_OF)
            start = AS_OF-timedelta(days=5)
            await connection.executemany('INSERT INTO runs VALUES ($1,$2,$3)', [(1,1,AS_OF.replace(tzinfo=None)), (2,1,start.replace(tzinfo=None)), (3,2,AS_OF.replace(tzinfo=None))])
            await connection.executemany('INSERT INTO final_actionable_history VALUES ($1,$2,$3,$4,$5,$6)', [(1,1,'india','HAL',1,AS_OF), (2,1,'india','HAL',2,start), (3,2,'india','HAL',3,AS_OF)])
            await connection.execute("INSERT INTO recommendation_decisions (id,user_id,run_id,market,symbol,exchange,decision_at,captured_at,provenance,content_hash,payload) SELECT 'decision-'||id::text,user_id,id,'india','HAL','NSE',now(),now(),'prospective',md5(id::text)||md5(id::text),'{}'::json FROM runs")
            for query, column in zip(captured_queries(AS_OF.astimezone(timezone(timedelta(hours=5,minutes=30)))), [FinalActionableHistory.id,DecisionRecord.id]):
                compiled = query.with_only_columns(column).compile(dialect=PGDialect_asyncpg(), compile_kwargs={'render_postcompile':True})
                rows = await connection.fetch(str(compiled), *(compiled.params[key] for key in compiled.positiontup))
                assert len(rows) == 1
                assert rows[0][0] in (1,'decision-1')
        finally: await connection.close()
    asyncio.run(check())


def test_saved_partial_score_is_eligible_without_claiming_run_completed(db):
    FinalActionableHistory.__table__.create(db.bind)
    run, _ = source(db)
    run.status = JobStatus.PARTIAL
    add(db, run, AS_OF, score=1.75)
    def read():
        return score_history_view(db, user_id=1, market='india', symbols=['FIXTUREEQ'], days=5, as_of=AS_OF, timezone_name='UTC')['observations'][0]
    assert read()['eligible'] is True
    assert read()['completed'] is False
    assert read()['run_status'] == 'partial'
    run.status = JobStatus.FAILED
    db.commit()
    assert read()['eligible'] is False


def test_workflow_final_basis_uses_saved_listing_finals_once_per_workflow(db):
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    Workflow.__table__.create(db.bind)
    Stage.__table__.create(db.bind)
    def workflow(seq, owner=1, market="india"):
        w = Workflow(user_id=owner, portfolio=market, sequence=seq, label=str(seq))
        db.add(w)
        db.flush()
        return w
    def final(w, revision, when, score):
        db.add(Stage(workflow_id=w.id, stage=f"sc1.f.{revision}", status="completed",
                     created_at=when.replace(tzinfo=None), summary_json={"result": {"rows": [
                         {"listing":"NSE:HAL", "final":score, "signed":-2, "status":"Provisional"},
                         {"listing":"BSE:HAL", "final":0}, {"listing":"NSE:MISSING", "final":None}]}}))
    def legacy(w, signed):
        db.add(Stage(workflow_id=w.id, stage="actionables", status="completed", completed_at=AS_OF,
                     summary_json={"frozen_final":{"schema":"workflow-final-v2", "rows":[
                         {"exchange":"NSE", "symbol":"HAL", "effectiveScore":signed}]}}))
    first = workflow(1)
    final(first, 1, AS_OF - timedelta(days=2), 95)
    final(first, 2, AS_OF - timedelta(days=1), 40)
    final(first, 3, AS_OF + timedelta(seconds=1), 99)
    legacy(first, 3)
    legacy(workflow(2), 1.5)
    final(workflow(3), 1, AS_OF-timedelta(days=5), 90)
    final(workflow(4), 1, AS_OF, 80)
    final(workflow(5, owner=2), 1, AS_OF, 30)
    final(workflow(6, market="indmoney_us"), 1, AS_OF, 60)
    db.commit()
    result = score_history_view(db, user_id=1, market="india", symbols=["HAL","MISSING"], days=5,
                                as_of=AS_OF, timezone_name="Asia/Kolkata", basis="workflow_final")
    assert result["basis"] == "workflow_final" and result["observations"] == [] and not result["truncated"]
    assert [(r["sequence"],r["exchange"],r["score"]) for r in result["workflow_finals"]] == [
        (1,"BSE",0), (1,"NSE",40), (2,"NSE",75), (4,"BSE",0), (4,"NSE",80)]


def test_older_finals_read_twenty_successful_exact_listing_scores_with_original_weights(db):
    from app.domains.runs.workflow_final_history import older_workflow_scores
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    Workflow.__table__.create(db.bind)
    Stage.__table__.create(db.bind)
    before = AS_OF - timedelta(days=5)
    for seq in range(46):
        workflow = Workflow(user_id=1, portfolio="india", sequence=seq+1, label=str(seq))
        db.add(workflow)
        db.flush()
        when = before - timedelta(days=seq)
        data = {"policy":{"weights":{"technical":80,"pairwise":20}},"rows":[
            {"listing":"BSE:HAL","final":99},
            {"listing":"NSE:HAL","final":None if seq%2 else 0,"available_weight":80,
             "scores":{"technical":0,"pairwise":None}}]}
        db.add(Stage(workflow_id=workflow.id, stage="sc1.f.example", status="completed",
                     created_at=when.replace(tzinfo=None), summary_json={"result":data}))
    db.commit()
    rows = older_workflow_scores(db, 1, "HAL", "NSE", before, AS_OF)
    assert [r["sequence"] for r in rows] == list(range(1,40,2))
    assert rows[0]["covered_at"] == before.isoformat()
    assert rows[0]["score"] == 0 and rows[0]["calculation"] == {
        "kind":"weighted", "terms":[{"name":"technical","score":0,"weight":80},
                                    {"name":"pairwise","score":None,"weight":20}], "divisor":80}
    assert not older_workflow_scores(db, 2, "HAL", "NSE", before, AS_OF)


def test_screener_labels_count_separate_llm_jobs_even_for_the_same_model():
    from app.domains.scorecards.basket_screeners import row_labels
    jobs_run = {1, 2}
    row = {"sources":[1,1], "screener_runs":["swing:1","bottom:10","bottom:11","custom-a:12"]}
    assert row_labels(row, jobs_run, {"custom-a":"Value"}) == ["Swing Scan (1/2)", "Bottom Fishing", "Value"]
    assert row_labels({"sources":[]}, jobs_run, {}) == []


def test_three_month_chart_includes_earlier_boundary_day_and_only_recorded_delivery_buys(db):
    from app.domains.runs.workflow_score_chart import workflow_chart
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    from app.domains.zerodha.models import ZerodhaPortfolioSnapshot as Snapshot
    for model in (Workflow, Stage, Snapshot):
        model.__table__.create(db.bind)
    end = datetime(2026,11,29,13,27,tzinfo=timezone.utc)
    when = end - timedelta(days=5,hours=4)
    w = Workflow(user_id=1,portfolio="india",sequence=42,label="42")
    db.add(w); db.flush()
    db.add(Stage(workflow_id=w.id, stage="sc1.f.chart", status="completed", created_at=when.replace(tzinfo=None),
                 summary_json={"result":{"policy":{"weights":{"technical":100}},"rows":[{"listing":"NSE:HAL","final":84.02,"scores":{"technical":84.02},"available_weight":100},{"listing":"BSE:HAL","final":75}]}}))
    position = dict(exchange="BSE", tradingsymbol="HAL", product="CNC", day_buy_quantity=2, day_buy_price=100)
    for owner in (1,2):
        db.add(Snapshot(user_id=owner, snapshot_date=when.date(), captured_at=when,
               day_positions=[position,{**position,"product":"MIS"},{**position,"day_buy_quantity":0}]))
    db.commit()
    chart=workflow_chart(db,1,"HAL","NSE","3m",end,["BSE:HAL"])
    assert (chart["start"],chart["end"]) == ("2026-08-29","2026-11-29")
    assert [p["score"] for p in chart["scores"]] == [84.02]
    assert chart["scores"][0]["calculation"]["terms"] == [dict(name="technical", score=84.02, weight=100)]
    assert chart["purchases"] == [dict(date="2026-11-24",listing="BSE:HAL",quantity=2,price=100,amount=200,captured_at=when.isoformat())]
    short=workflow_chart(db,1,"HAL","NSE","5d",end)
    assert short["start"] == "2026-11-25" and not short["scores"] and not short["purchases"]


def test_history_chart_and_older_replay_the_same_pinned_values_under_current_weights(db):
    from app.domains.runs.workflow_final_history import workflow_final_history, older_workflow_scores
    from app.domains.runs.workflow_score_chart import chart_scores
    from app.domains.runs.models import AutoRebalanceWorkflow as Workflow, AutoRebalanceWorkflowStage as Stage
    from app.domains.scorecards.investor_profiles import VERSION
    from app.domains.scorecards.scoring import ACTION_SCORES

    for model in (Workflow, Stage):
        model.__table__.create(db.bind)
    end = datetime.now(timezone.utc) - timedelta(minutes=1)
    start = end - timedelta(days=5)
    stamp = end - timedelta(days=2)
    workflow = Workflow(user_id=1, portfolio="india", sequence=7, label="test")
    db.add(workflow)
    db.flush()
    pair = dict(listing="NSE:HAL", score=100, coverage="Complete", wins=8, ties=0, valid=8, expected=8)
    attempt = Stage(workflow_id=workflow.id, stage="sc1.a.pair", status="completed",
                    summary_json={"card":"pairwise", "revision_id":9, "result":{"rows":[pair]}})
    db.add(attempt)
    db.flush()
    saved = {"revision_id":9, "attempts":{"pairwise":attempt.id}, "policy":{"weights":{"pairwise":100}},
             "rows":[{"listing":"NSE:HAL", "scores":{"pairwise":100}, "final":100}]}
    db.add(Stage(workflow_id=workflow.id, stage="sc1.f.pinned", status="completed",
                 created_at=stamp.replace(tzinfo=None), summary_json={"result":saved}))
    db.commit()
    config = dict(weights={"rebalance":45,"technical":20,"threats":20,"pairwise":5,"bottom":10},
                  investor_profile="Moderately aggressive / 3–6 months", formula_version=VERSION, factors={}, actions=ACTION_SCORES)
    for weight in (5, 25):
        config["weights"].update(pairwise=weight, rebalance=50-weight)
        history, _ = workflow_final_history(db,1,{"HAL"},start,end,config)
        chart = chart_scores(db,1,"HAL","NSE",start,end,config)
        older = older_workflow_scores(db,1,"HAL","NSE",end-timedelta(hours=1),end,config)
        assert history == chart == older
        result = history[0]
        assert result["score"] == pytest.approx(50 + weight / 3)
        assert result["calculation"]["divisor"] == weight
        assert len(result["calculation"]["terms"]) == 5
        assert result["covered_at"] == stamp.isoformat()
    assert workflow_final_history(db,1,{"HAL"},start,end)[0][0]["score"] == 100
