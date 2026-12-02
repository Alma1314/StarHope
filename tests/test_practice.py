"""Practice identity, report lifecycle and schema upgrades use synthetic local data."""
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import sessionmaker

from starhope import database, db_migrations
from starhope.api.question_issues import create_question_issues_router
from starhope.backup import create_full_backup, verify_full_backup, restore_full_backup
from starhope.learning import learning
from starhope.learning.learning import create_learning_router


@pytest.fixture
def practice(tmp_path, monkeypatch):
    path = tmp_path / 'practice.sqlite'
    engine = create_engine('sqlite:///' + str(path), connect_args={'check_same_thread': False})
    @event.listens_for(engine, 'connect')
    def foreign_keys(connection, _):
        connection.execute('PRAGMA foreign_keys=ON')
    database.Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql('PRAGMA user_version=25')
    factory = sessionmaker(bind=engine)
    def get_db():
        with factory() as session:
            yield session
    queued = []
    app = FastAPI()
    app.include_router(create_learning_router(get_db, updater=SimpleNamespace(queue=queued.append, state=lambda _: 'idle')))
    app.include_router(create_question_issues_router(get_db))
    with factory() as session:
        session.add(database.Question(id=1, content='计算速度。', answer_markdown='原答案',
            subject='物理', education_stage='高中', subject_topics='运动学', question_type='detailed_answer'))
        session.commit()
    provider = SimpleNamespace(api_key='fixture', model_name='fixture', provider_code='bailian',
        api_base='https://fixture.invalid', chat_completions_url='https://fixture.invalid/chat/completions',
        reasoning_effort=None)
    monkeypatch.setattr(learning, 'resolve_text_provider', lambda *_: provider)
    reply = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
        'outcome': 'ungraded', 'certainty': 'review', 'reference_answer': '原答案',
        'student_answer_text': '', 'error_types': [], 'evidence': '',
        'reason': '测试未自动判分', 'suggestion': '人工核对'}, ensure_ascii=False)}}]}
    monkeypatch.setattr(learning, 'post_chat_completion',
                        lambda _provider, _payload, **_kwargs: SimpleNamespace(json=lambda: reply))
    with TestClient(app) as client:
        yield client, factory, engine, queued, path, tmp_path
    engine.dispose()


def report(client, **changes):
    snapshot = client.get('/api/learning/practice/1').json()
    payload = {'request_id': str(uuid.uuid4()), 'question_id': 1,
        'question_revision': snapshot['question_revision'], 'kind': 'answer',
        'description': '解析最后一步计算有误。', **changes}
    response = client.post('/api/question-issues', json=payload)
    assert response.status_code == 200, response.text
    return response.json(), payload


def test_default_identity_is_shared_idempotent_and_grades_update_the_same_profile(practice):
    client, factory, _, queued, *_ = practice
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: client.post('/api/learning/default-learner').json()['id'], range(2)))
    assert ids[0] == ids[1]
    with factory() as session:
        assert session.query(database.Learner).count() == 1
    owner = ids[0]
    snapshot = client.get('/api/learning/practice/1').json()
    assert 'reference_answer' not in snapshot
    saved = client.post(f'/api/learning/learners/{owner}/attempts', json={
        'request_id': str(uuid.uuid4()), 'question_id': 1, 'question_revision': snapshot['question_revision'],
        'student_answer': '速度等于路程乘时间', 'origin': 'practice', 'outcome': 'ungraded'}).json()
    assert client.get(f'/api/learning/learners/{owner}').json()['ungraded'] == 1
    graded = client.patch(f'/api/learning/learners/{owner}/attempts/{saved["id"]}', json={
        'revision': saved['revision'], 'outcome': 'incorrect', 'notes': '概念混淆', 'error_types': ['concept']})
    assert graded.status_code == 200, graded.text
    detail = client.get(f'/api/learning/learners/{owner}').json()
    assert detail['graded'] == detail['incorrect'] == 1
    assert detail['mastery'][0]['score_rate'] == 0
    assert queued == [owner, owner]
    assert client.post('/api/learning/default-learner').json()['id'] == owner


def test_reports_are_idempotent_and_do_not_change_learning_records(practice):
    client, factory, *_ = practice
    owner = client.post('/api/learning/default-learner').json()['id']
    before = client.get(f'/api/learning/learners/{owner}').json()
    row, payload = report(client, learner_id=owner)
    assert client.post('/api/question-issues', json=payload).json()['id'] == row['id']
    assert client.post('/api/question-issues', json={**payload, 'description': '另一条报错'}).status_code == 409
    after = client.get(f'/api/learning/learners/{owner}').json()
    assert (after['revision'], after['attempts']) == (before['revision'], 0)
    with factory() as session:
        assert session.query(database.QuestionIssue).count() == 1
        question = session.get(database.Question, 1); session.delete(question); session.commit()
        learner = session.get(database.Learner, owner); session.delete(learner); session.commit()
    replay = client.post('/api/question-issues', json=payload)
    assert replay.status_code == 200 and replay.json()['question_id'] is None
    detail = client.get('/api/question-issues/' + row['id']).json()
    assert detail['question'] is None and detail['description'] == payload['description']


def test_report_requires_current_snapshot_and_valid_fields(practice):
    client, factory, *_ = practice
    row, payload = report(client)
    with factory() as session:
        session.get(database.Question, 1).content = '修订后的题干'; session.commit()
    assert client.post('/api/question-issues', json={**payload, 'request_id': str(uuid.uuid4())}).status_code == 409
    assert client.post('/api/question-issues', json={**payload, 'kind': 'invalid'}).status_code == 422
    assert client.post('/api/question-issues', json={**payload, 'description': '   '}).status_code == 422
    assert client.post('/api/question-issues', json={**payload, 'question_id': True}).status_code == 422


def test_resolution_requires_saved_correction_and_both_revisions(practice):
    client, factory, *_ = practice
    row, _ = report(client)
    path = '/api/question-issues/' + row['id']
    original = client.get(path).json()['question']['question_revision']
    payload = {'revision': 1, 'status': 'resolved', 'resolution': '更正末步计算', 'current_question_revision': original}
    assert client.patch(path, json=payload).status_code == 409
    with factory() as session:
        session.get(database.Question, 1).answer_markdown = '已修正的答案'; session.commit()
    assert client.patch(path, json=payload).status_code == 409
    current = client.get(path).json()
    assert current['question']['changed_since_report']
    payload['current_question_revision'] = current['question']['question_revision']
    assert client.patch(path, json=payload).json()['status'] == 'resolved'
    assert client.patch(path, json=payload).status_code == 409
    assert client.get('/api/question-issues?status=open').json()['total'] == 0
    assert client.get('/api/question-issues?status=resolved').json()['total'] == 1
    reopened = client.patch(path, json={**payload, 'revision': 2, 'status': 'open'})
    assert reopened.json()['status'] == 'open'


def test_open_reports_suspend_recommendations_and_existing_daily_plan(practice):
    client, _, _, _, *_ = practice
    owner = client.post('/api/learning/default-learner').json()['id']
    base = f'/api/learning/learners/{owner}'
    plan = client.post(base + '/daily-practice', json={'education_stage': '高中', 'subject': '物理'}).json()
    assert plan['items'][0]['available']
    row, _ = report(client)
    assert not client.get(base + '/daily-practice?education_stage=高中&subject=物理').json()['items'][0]['available']
    assert client.get(base + '/recommendations?subject=物理').json()['items'] == []
    revision = client.get('/api/question-issues/' + row['id']).json()['question']['question_revision']
    assert client.patch('/api/question-issues/' + row['id'], json={'revision': 1, 'status': 'dismissed',
        'resolution': '已对照原卷，答案无误', 'current_question_revision': revision}).status_code == 200
    assert client.get(base + '/daily-practice?education_stage=高中&subject=物理').json()['items'][0]['available']


def test_v24_upgrade_is_backup_first_transactional_and_reports_survive_full_backup(practice, monkeypatch):
    client, factory, engine, _, path, root = practice
    with engine.begin() as connection:
        connection.exec_driver_sql('DROP TABLE question_issues')
        connection.exec_driver_sql('PRAGMA user_version=24')
    monkeypatch.setattr(db_migrations, 'SCHEMA_SNAPSHOT_DIR', root / 'snapshots')
    validate = db_migrations._validate_learning_schema
    with monkeypatch.context() as patch:
        def fail(connection, **kwargs):
            validate(connection, **kwargs)
            raise RuntimeError('injected issue-table validation failure')
        patch.setattr(db_migrations, '_validate_learning_schema', fail)
        with pytest.raises(RuntimeError, match='issue-table'):
            db_migrations.migrate_database(engine)
    assert db_migrations.schema_version(engine) == 24 and 'question_issues' not in inspect(engine).get_table_names()
    result = db_migrations.migrate_database(engine)
    assert result['to_version'] == 25 and Path(result['backup']).is_file()
    row, _ = report(client)
    uploads = root / 'uploads'; uploads.mkdir()
    archive = create_full_backup(database_path=path, uploads_dir=uploads, metadata_path=root / 'metadata.json',
        output_dir=root / 'backups', retention=None)
    manifest = verify_full_backup(archive)
    assert manifest['database']['schema_version'] == 25
    restored = root / 'restored.sqlite'
    restore_full_backup(archive, database_path=restored, uploads_dir=root / 'restored-uploads',
        metadata_path=root / 'restored-metadata.json', safety_backup_dir=root / 'pre-restore',
        runtime_lock_path=root / 'restore.lock', content_sources_dir=root / 'restored-sources')
    import sqlite3
    with sqlite3.connect(restored) as connection:
        assert connection.execute('SELECT id,description FROM question_issues').fetchone() == (row['id'], row['description'])
