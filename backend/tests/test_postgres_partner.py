"""The partner API on real Postgres, with many calls at once (see
test_postgres.py for how these are run)."""
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from tests.conftest import sample_image
from tests.partner_kit import API, WAUID, Partner, Reader, bill, send
from tests.test_postgres import pg, pytestmark  # noqa: F401 - the server and the skip

CALLERS = 8


@pytest.fixture()
def soham(pg, monkeypatch):  # noqa: F811
    import app.api.documents as documents_module

    Session = sessionmaker(bind=pg, autoflush=False)

    def session():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = session
    monkeypatch.setattr(documents_module, "SessionLocal", Session)
    monkeypatch.setattr(documents_module.settings, "ocr_worker_enabled", False)
    reader = Reader(monkeypatch)
    reader.readings = [bill()]
    partner = Partner(TestClient(app), Session).ready()
    partner.reader = reader
    yield partner
    app.dependency_overrides.clear()
    with pg.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(Base.metadata.tables)} CASCADE"))


def _at_once(work, n=CALLERS):
    start, out = threading.Barrier(n), [None] * n

    def run(i):
        start.wait()
        out[i] = work(i)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(timeout=60) for t in threads]
    return out


def test_the_same_upload_sent_many_times_at_once_is_one_scan(soham):
    data = sample_image("INVOICE")
    answers = _at_once(lambda _i: send(soham, data=data))
    assert [r.status_code for r in answers] == [200] * CALLERS, [r.text for r in answers if r.status_code != 200]
    assert len({r.json()["scanId"] for r in answers}) == 1
    assert sum(not r.json()["duplicate"] for r in answers) == 1
    assert soham.reader.read == 1
    with soham.db() as s:
        for table in ("partner_scans", "documents", "scan_files", "ocr_jobs"):
            assert s.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 1, table


def test_a_new_clients_first_uploads_at_once_make_one_client(soham):
    answers = _at_once(lambda i: send(soham, wauid=f"W{i}"))
    assert [r.status_code for r in answers] == [200] * CALLERS, [r.text for r in answers if r.status_code != 200]
    with soham.db() as s:
        assert s.execute(text("SELECT count(*) FROM organizations WHERE partner_client_code = 'CMP001'")).scalar() == 1
        assert s.execute(text("SELECT count(*) FROM shops WHERE api_environment = 'LIVE'")).scalar() == 1


def test_a_reader_of_the_feed_never_misses_a_change(soham):
    """Numbers are given out in one order and could be committed in another: a
    reader that saw 7 before 6 was there would never come back for 6."""
    from app.models.partner_scan import ScanChange

    seen, done, problems = [], threading.Event(), []

    def follow():
        last = 0
        while True:
            finished = done.is_set()
            with soham.db() as s:
                rows = s.query(ScanChange.id).filter(ScanChange.id > last).order_by(ScanChange.id).all()
            for (n,) in rows:
                seen.append(n)
                last = n
            if finished and not rows:
                return

    reader = threading.Thread(target=follow)
    reader.start()
    try:
        for r in _at_once(lambda i: [send(soham, wauid=f"F{i}-{n}") for n in range(3)]):
            problems += [x.text for x in r if x.status_code != 200]
    finally:
        done.set()
        reader.join(timeout=30)
    assert problems == []
    with soham.db() as s:
        assert seen == [n for (n,) in s.query(ScanChange.id).order_by(ScanChange.id)] and len(seen) == CALLERS * 6


def test_two_rechecks_at_once_are_one(soham):
    send(soham)
    held = []
    from app.services import partner_scans

    partner_scans.launch = lambda work, *args: held.append(args)   # restored by the reader's monkeypatch
    answers = _at_once(lambda _i: soham.http.post(f"{API}/scan/{WAUID}/recheck", headers=soham.auth,
                                                 json={"level": "FIELD", "fields": [{"fieldId": 4}]}))
    assert {r.status_code for r in answers} == {202}, [r.text for r in answers]
    assert len({r.json()["recheckId"] for r in answers}) == 1 and len(held) == 1


def test_samples_read_at_the_same_moment_are_all_counted(soham):
    """Each was measured before the other was there: ten right samples could leave
    the field one short of its ten for good."""
    from app.models.field_training import FieldTraining, FieldTrainingSample
    from app.services import field_training

    soham.portal("POST", "/fields", 201, json={
        "code": "food_licence", "name": "Food licence", "field_type": "header", "data_type": "string",
        "description": 'Label "FSSAI No"', "map_to": [soham.purchase["id"]]})
    with soham.db() as s:
        training = s.query(FieldTraining).one()
        rows = [FieldTrainingSample(training_id=training.id, source="ADMIN_UPLOAD", expected=f"1072{n}", tries=1)
                for n in range(CALLERS)]
        s.add_all(rows)
        s.commit()
        ids = [r.id for r in rows]

    def finish(i):
        with soham.db() as s:
            sample = s.get(FieldTrainingSample, ids[i])
            t = s.get(FieldTraining, sample.training_id)
            field_training._judge_with(s, sample, {"page_text": f"FSSAI No: 1072{i}\nTotal"},
                                       field_training._setting(s, t))
            s.commit()

    _at_once(finish)
    with soham.db() as s:
        training = s.query(FieldTraining).one()
        assert (training.sample_count, training.accuracy) == (CALLERS, 100.0)
