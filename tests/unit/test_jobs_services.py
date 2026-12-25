import sys
from datetime import datetime, timedelta, timezone
from contextlib import nullcontext
from importlib import import_module
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


FORMERLY_EXEMPT_ID = 1355171756624580772


@pytest.fixture
def jobs_services(monkeypatch):
    # Keep the item catalog offline at import time.
    sessionmaker = ModuleType("database.sessionmaker")
    catalog_session = Mock()
    catalog_session.query.return_value.all.return_value = []
    sessionmaker.Session = lambda: nullcontext(catalog_session)
    monkeypatch.setitem(sys.modules, "database.sessionmaker", sessionmaker)
    return import_module("services.jobs_services")


def test_formerly_exempt_target_must_be_registered(jobs_services, monkeypatch):
    session = Mock()
    session.scalars.return_value = []
    monkeypatch.setattr(jobs_services, "Session", SimpleNamespace(begin=lambda: nullcontext(session)))
    worker = jobs_services.JobsClass(123)
    consume_energy = Mock()
    monkeypatch.setattr(worker, "consume_energy", consume_energy)
    assert worker.thief(SimpleNamespace(id=FORMERLY_EXEMPT_ID)) == "They are not resident of Natlade"
    assert "robbing someone else" in worker.thief(SimpleNamespace(id=123))
    consume_energy.assert_not_called()


def test_formerly_exempt_target_can_be_robbed(jobs_services, monkeypatch):
    worker = jobs_services.JobsClass(123)
    session = Mock()
    now = datetime.now(timezone.utc)
    victim = SimpleNamespace(user_id=FORMERLY_EXEMPT_ID, gold=1000, robbery_shield_until=None)
    session.scalars.return_value = [SimpleNamespace(user_id=123, gold=30), victim]
    session.scalar.return_value = now
    session.get.return_value = None
    monkeypatch.setattr(jobs_services, "Session", SimpleNamespace(begin=lambda: nullcontext(session)))
    monkeypatch.setattr(worker, "consume_energy", Mock(return_value=True))
    monkeypatch.setattr(jobs_services, "random", SimpleNamespace(random=lambda: 0.0, uniform=lambda *_: 0.1))
    for name in ("add_gold", "remove_gold", "update_quest_progress"):
        monkeypatch.setattr(jobs_services, name, Mock())
    monkeypatch.setattr(jobs_services, "create_response", Mock(return_value="Robbery succeeded"))

    result = worker.thief(SimpleNamespace(id=FORMERLY_EXEMPT_ID))

    assert result.startswith("Robbery succeeded")
    worker.consume_energy.assert_called_once_with(69, session=session)
    jobs_services.add_gold.assert_called_once_with(worker.user_id, 100, session)
    jobs_services.remove_gold.assert_called_once_with(FORMERLY_EXEMPT_ID, 10, session)
    assert victim.robbery_shield_until == now + timedelta(hours=6)
    jobs_services.update_quest_progress.assert_called_once_with(worker.user_id, "JOB_COMPLETE", 1, session=session)
    jobs_services.create_response.assert_called_once_with("thief", 1, target=FORMERLY_EXEMPT_ID, gold=100)
