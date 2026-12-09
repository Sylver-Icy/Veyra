import sys
from contextlib import nullcontext
from importlib import import_module
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest


FORMERLY_EXEMPT_ID = 1355171756624580772


@pytest.fixture
def jobs_services(monkeypatch):
    # Importing the real session module initializes and seeds the database.
    sessionmaker = ModuleType("database.sessionmaker")
    catalog_session = Mock()
    catalog_session.query.return_value.all.return_value = []
    sessionmaker.Session = lambda: nullcontext(catalog_session)
    monkeypatch.setitem(sys.modules, "database.sessionmaker", sessionmaker)
    return import_module("services.jobs_services")


def test_formerly_exempt_target_must_be_registered(jobs_services, monkeypatch):
    is_user = Mock(return_value=False)
    monkeypatch.setattr(jobs_services, "is_user", is_user)
    worker = jobs_services.JobsClass(123)
    consume_energy = Mock()
    monkeypatch.setattr(worker, "consume_energy", consume_energy)

    result = worker.thief(SimpleNamespace(id=FORMERLY_EXEMPT_ID))

    assert result == "They are not resident of Natlade"
    is_user.assert_called_once_with(FORMERLY_EXEMPT_ID)
    consume_energy.assert_not_called()


def test_formerly_exempt_target_can_be_robbed(jobs_services, monkeypatch):
    worker = jobs_services.JobsClass(123)
    session = object()
    consume_energy = Mock(return_value=True)
    add_gold = Mock()
    remove_gold = Mock()
    update_quest = Mock()
    render_response = Mock(return_value="Robbery succeeded")
    monkeypatch.setattr(worker, "consume_energy", consume_energy)
    monkeypatch.setattr(jobs_services, "is_user", lambda user_id: user_id == FORMERLY_EXEMPT_ID)
    monkeypatch.setattr(jobs_services, "check_wallet", Mock(return_value=1_000))
    monkeypatch.setattr(jobs_services, "Session", lambda: nullcontext(session))
    monkeypatch.setattr(jobs_services, "get_active_user_effect", Mock(return_value=None))
    monkeypatch.setattr(jobs_services, "random", SimpleNamespace(random=lambda: 0.0, uniform=lambda *_: 0.1))
    monkeypatch.setattr(jobs_services, "robbery_shields", {})
    monkeypatch.setattr(jobs_services, "add_gold", add_gold)
    monkeypatch.setattr(jobs_services, "remove_gold", remove_gold)
    monkeypatch.setattr(jobs_services, "update_quest_progress", update_quest)
    monkeypatch.setattr(jobs_services, "create_response", render_response)

    result = worker.thief(SimpleNamespace(id=FORMERLY_EXEMPT_ID))

    assert result == "Robbery succeeded"
    consume_energy.assert_called_once_with(69)
    jobs_services.check_wallet.assert_called_once_with(FORMERLY_EXEMPT_ID)
    add_gold.assert_called_once_with(worker.user_id, 100, session)
    remove_gold.assert_called_once_with(FORMERLY_EXEMPT_ID, 10, session)
    assert FORMERLY_EXEMPT_ID in jobs_services.robbery_shields
    update_quest.assert_called_once_with(worker.user_id, "JOB_COMPLETE", 1)
    render_response.assert_called_once_with("thief", 1, target=FORMERLY_EXEMPT_ID, gold=100)
