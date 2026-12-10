import httpx

from openmind.config import Settings
from openmind.storage import Database
from openmind.storage.d1 import D1Connection, D1Error


def _conn(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return D1Connection("acct", "db", "tok", client=client)


def test_execute_parses_rows_and_changes():
    def handler(req):
        assert req.url.path == "/client/v4/accounts/acct/d1/database/db/query"
        return httpx.Response(
            200,
            json={"success": True, "result": [{"results": [{"id": "a"}], "meta": {"changes": 1}}]},
        )

    cur = _conn(handler).execute("SELECT 1 WHERE ? = ?", ("x", "x"))
    assert cur.fetchone()["id"] == "a" and cur.rowcount == 1


def test_executemany_sums_changes_via_batch():
    def handler(req):
        body = req.read()
        assert b'"batch"' in body
        return httpx.Response(
            200,
            json={"success": True, "result": [{"meta": {"changes": 1}}, {"meta": {"changes": 0}}]},
        )

    assert _conn(handler).executemany("INSERT ...", [("a",), ("b",)]) == 1


def test_api_error_raises():
    def handler(req):
        return httpx.Response(403, json={"success": False, "errors": [{"message": "denied"}]})

    try:
        _conn(handler).execute("SELECT 1")
    except D1Error as exc:
        assert "403" in str(exc)
    else:
        raise AssertionError("expected D1Error")


def test_from_settings_falls_back_to_sqlite_when_d1_fails(tmp_path, monkeypatch):
    import openmind.storage.db as dbmod

    class Boom:
        def __init__(self, *a, **k):
            raise D1Error("unreachable")

    monkeypatch.setattr(dbmod, "D1Connection", Boom)
    s = Settings(
        db_path=tmp_path / "f.db", d1_account_id="a", d1_database_id="b", d1_api_token="c"
    )
    assert Database.from_settings(s).backend == "sqlite"


def test_from_settings_defaults_to_sqlite(tmp_path):
    assert Database.from_settings(Settings(db_path=tmp_path / "x.db")).backend == "sqlite"
