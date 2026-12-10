"""Tests for watched_issues.py. Run with `python -m pytest mobile/release_health`."""
import json
import re

import pytest

import watched_issues as wi

GOOD = """
[[watch]]
name = "some-watch"
title = "Something that never happens"
why = "It loses data"
action = "Open a ticket"
added_on = 2026-12-01

  [[watch.match]]
  exception = ["SQLiteException"]
  method = ["DatabaseUserOpenHelper.getWritableDatabase"]
"""


def write_list(tmp_path, text):
    p = tmp_path / "list.toml"
    p.write_text(text, encoding="utf-8")
    return p


def event(types=(), message=None, frames=(), error_type="NON_FATAL", logs=(), keys=None, **kw):
    e = {"event_id": "e1", "issue_id": "i1", "error_type": error_type, "app": "commcare",
         "app_version": "2.65.0", "event_timestamp": "2026-11-30 10:00:00 UTC", "installation_uuid": "inst-1",
         "exceptions": [{"type": t, "exception_message": message if n == 0 else None,
                         "frames": [{"symbol": s} for s in frames]} for n, t in enumerate(types)],
         "blame_frame": {"symbol": frames[0]} if frames else None,
         "logs": [{"message": line} for line in logs],
         "custom_keys": [{"key": k, "value": v} for k, v in (keys or {}).items()]}
    e.update(kw)
    return e


def entry(*match, **kw):
    e = {"name": "w", "title": "W", "why": "why", "action": "do", "added_on": None, "match": list(match)}
    e.update(kw)
    return e


def test_shipped_list_is_valid():
    entries = wi.load()
    assert entries
    for e in entries.values():
        assert e["why"] and e["action"]


def test_load_good(tmp_path):
    entries = wi.load(write_list(tmp_path, GOOD))
    assert list(entries) == ["some-watch"]
    assert entries["some-watch"]["match"][0]["exception"] == ["SQLiteException"]


@pytest.mark.parametrize("change, message", [
    (('why = "It loses data"\n', ""), "missing why"),
    (('name = "some-watch"', 'name = "Some Watch"'), "lowercase words"),
    (("added_on = 2026-12-01", 'added_on = "today"'), "TOML date"),
    (('title = "Something that never happens"', 'title = "x"\nissue_id = "abc"'), "unknown field"),
    (('exception = ["SQLiteException"]', 'exception = "SQLiteException"'), "list of names"),
    (('exception = ["SQLiteException"]', 'error_types = ["CRASH"]'), "error_types"),
    (('exception = ["SQLiteException"]', 'message = "(unclosed"'), "regular expression"),
    (('exception = ["SQLiteException"]', 'invariant = " "'), "invariant must be a name"),
    (('exception = ["SQLiteException"]', 'blame = "x"'), "unknown field"),
    (('exception = ["SQLiteException"]\n  method = ["DatabaseUserOpenHelper.getWritableDatabase"]',
      'error_types = ["FATAL"]'), "needs at least one of"),
    (("  [[watch.match]]\n", ""), "unknown field"),
    (("added_on = 2026-12-01", 'added_on = 2026-12-01\nexclude_versions = "2.57.0"'), "exclude_versions"),
    (("added_on = 2026-12-01", 'added_on = 2026-12-01\nexclude_versions = [""]'), "exclude_versions"),
    (("added_on = 2026-12-01", 'added_on = 2026-12-01\nexclude_versions = [" 2.57.0"]'), "exclude_versions"),
])
def test_load_rejects(tmp_path, change, message):
    with pytest.raises(wi.ki.ListError, match=message):
        wi.load(write_list(tmp_path, GOOD.replace(*change)))


def test_load_rejects_duplicates(tmp_path):
    with pytest.raises(wi.ki.ListError, match="listed twice"):
        wi.load(write_list(tmp_path, GOOD + GOOD))


def test_load_rejects_unknown_top_level_key(tmp_path):
    with pytest.raises(wi.ki.ListError, match="top-level"):
        wi.load(write_list(tmp_path, GOOD.replace("[[watch]]", "[[issue]]")))


def test_type_matches_on_trailing_parts_loosely():
    assert wi.type_matches("SQLiteException", "android.database.sqlite.SQLiteException")
    assert wi.type_matches("sqlite.SQLiteException", "android.database.sqlite.SQLiteException")
    assert wi.type_matches("FormRecord.InvalidStateException",
                           "org.commcare.android.database.user.models.FormRecord$InvalidStateException")
    assert not wi.type_matches("SQLiteException", "android.database.sqlite.SQLiteDatabaseCorruptException")
    assert not wi.type_matches("Exception", "java.lang.RuntimeException")
    assert not wi.type_matches("SQLiteException", None)


def test_method_matches_methods_classes_and_lambdas():
    sym = "org.commcare.models.database.user.DatabaseUserOpenHelper.getWritableDatabase"
    assert wi.method_matches("DatabaseUserOpenHelper.getWritableDatabase", sym)
    assert wi.method_matches("DatabaseUserOpenHelper", sym)
    assert not wi.method_matches("DatabaseAppOpenHelper.getWritableDatabase", sym)
    assert wi.method_matches("ConnectDatabaseHelper.getHandle",
                             "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle")
    assert wi.method_matches("FormEntryActivity.onCreate", "org.commcare.FormEntryActivity.lambda$onCreate$0")
    assert wi.method_matches("Foo.bar", "Foo.bar(Foo.java:12)")
    assert not wi.method_matches("getHandle", "")


def test_match_needs_every_matcher_given():
    m = {"exception": ["SQLiteException"], "method": ["DatabaseUserOpenHelper.getWritableDatabase"]}
    sym = "x.DatabaseUserOpenHelper.getWritableDatabase"
    assert wi.matches(m, event(["android.database.sqlite.SQLiteException"], frames=[sym]))
    assert not wi.matches(m, event(["java.lang.RuntimeException"], frames=[sym]))
    assert not wi.matches(m, event(["android.database.sqlite.SQLiteException"], frames=["x.Other.method"]))


def test_match_reads_the_whole_exception_chain():
    e = event(["java.lang.RuntimeException", "org.commcare.util.EncryptionUtils$EncryptionException"])
    assert wi.matches({"exception": ["EncryptionUtils.EncryptionException"]}, e)


def test_match_reads_blamed_threads_for_anrs():
    e = event(error_type="ANR", threads=[
        {"blamed": False, "frames": [{"symbol": "x.Worker.run"}]},
        {"blamed": True, "frames": [{"symbol": "x.SqlStorage.getMetaDataForRecord"}]}])
    assert wi.matches({"method": ["SqlStorage.getMetaDataForRecord"]}, e)
    assert not wi.matches({"method": ["Worker.run"]}, e)


def test_match_error_types_message_log_and_invariant():
    e = event(["java.lang.IllegalStateException"], message="Login invalidated due to reason: X_ERROR",
              error_type="FATAL", logs=["opened db"], keys={"invariant": "one_user_per_username"})
    assert wi.matches({"message": "X_ERROR"}, e)
    assert not wi.matches({"message": "Y_ERROR"}, e)
    assert wi.matches({"message": "X_ERROR", "error_types": ["FATAL"]}, e)
    assert not wi.matches({"message": "X_ERROR", "error_types": ["NON_FATAL", "ANR"]}, e)
    assert wi.matches({"log": "opened"}, e)
    assert not wi.matches({"log": "closed"}, e)
    assert wi.matches({"invariant": "one_user_per_username"}, e)
    assert not wi.matches({"invariant": "other"}, e)
    assert not wi.matches({"invariant": "one_user_per_username"}, event())


def test_entry_matches_any_of_its_tables():
    e = entry({"message": "nope"}, {"exception": ["IllegalStateException"]})
    assert wi.entry_matches(e, event(["java.lang.IllegalStateException"]))
    assert not wi.entry_matches(e, event(["java.lang.RuntimeException"]))


def test_entry_matches_leaves_out_excluded_versions():
    e = entry({"exception": ["IllegalStateException"]}, exclude_versions=["2.57.0"])
    assert not wi.entry_matches(e, event([ISE], app_version="2.57.0"))
    assert not wi.entry_matches(e, event([ISE], app_version=None, application={"display_version": "2.57.0"}))
    assert wi.entry_matches(e, event([ISE], app_version="2.65.0"))
    assert wi.entry_matches(e, event([ISE], app_version="2.57.1"))
    assert wi.check([event([ISE], app_version="2.57.0")], {"w": e}) == []


def test_check_flags_a_single_event_and_sums_by_entry():
    entries = {"a": entry({"exception": ["IllegalStateException"]}, name="a"),
               "b": entry({"message": "never"}, name="b")}
    events = [
        event(["java.lang.IllegalStateException"], keys={"device_id": "d1", "domain": "proj-a.commcarehq.org"},
              event_timestamp="2026-11-30 10:00:00 UTC"),
        event(["java.lang.IllegalStateException"], keys={"device_id": "d1"}, app="lts", app_version=None,
              application={"display_version": "2.53.2"}, error_type="FATAL",
              event_timestamp="2026-11-29 08:00:00 UTC", event_id="e2"),
        event(["java.lang.IllegalStateException"], installation_uuid="inst-9", issue_id="i2"),
        event(["java.lang.RuntimeException"]),
    ]
    [f] = wi.check(events, entries)
    assert (f["name"], f["events"], f["devices"]) == ("a", 3, 2)
    assert f["apps"] == ["commcare", "lts"] and f["versions"] == ["2.53.2", "2.65.0"]
    assert f["projects"] == ["proja"] and f["error_types"] == ["FATAL", "NON_FATAL"]
    assert f["issue_ids"] == ["i1", "i2"]
    assert (f["first_seen"], f["last_seen"]) == ("2026-11-29 08:00:00 UTC", "2026-11-30 10:00:00 UTC")
    assert f["sample_event_id"] == "e1"
    assert wi.check([event(["x.Other"])], entries) == []


SQLITE = "android.database.sqlite.SQLiteException"
ISE = "java.lang.IllegalStateException"
LOGIN = "org.commcare.connect.network.personalId.LoginInvalidatedException"


SHIPPED_EXAMPLES = [
    ("form-record-not-saved", event(
        ["org.commcare.android.database.user.models.FormRecord$InvalidStateException"],
        frames=["org.commcare.android.database.user.models.FormRecord.updateAndWriteRecord",
                "org.commcare.android.database.user.models.FormRecord.updateAndProcessRecord"])),
    ("form-cannot-be-decrypted", event(
        ["java.security.InvalidKeyException"],
        frames=["javax.crypto.Cipher.init", "org.commcare.utils.FormUploadUtil.getDecryptCipher"])),
    ("encrypted-db-open-crash", event(
        [SQLITE], message="file is not a database", error_type="FATAL",
        frames=["org.commcare.models.database.user.DatabaseUserOpenHelper.getWritableDatabase"])),
    ("connect-db-unreadable", event(
        ["java.lang.RuntimeException", "org.commcare.util.EncryptionUtils$EncryptionException"],
        frames=["org.commcare.connect.database.ConnectDatabaseUtils.getConnectDbPassphrase",
                "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle"])),
    ("connect-db-unreadable", event(
        [LOGIN], message="Login invalidated due to reason: PERSONALID_DB_STARTUP_ERROR")),
    ("sync-encryption-key-missing", event(
        ["java.lang.Exception"], message="Failed to get or generate encryption key for data pull sync",
        frames=["org.commcare.tasks.DataPullTask.doTaskBackgroundHelper"])),
    ("personalid-login-rule-broken", event(
        [ISE], message="Duplicate Connect username in UserKeyRecord storage",
        frames=["org.commcare.connect.ConnectAppLauncher.hasMultipleMatchingUsers"])),
    ("personalid-login-rule-broken", event(
        [ISE], error_type="FATAL",
        message="Connect launch reached login with no Connect username; a Connect user must exist on this path")),
    ("personalid-credentials-rejected", event(
        [LOGIN], message="Login invalidated due to reason: PERSONALID_LOST_CONFIGURATION_ERROR")),
    ("user-data-in-report", event([ISE], message="No user found for asha.devi@gmail.com")),
    ("user-data-in-report", event([ISE], message="Bad number +254712345678 in request")),
    ("user-data-in-report", event([ISE], logs=["Sent report for asha.devi@gmail.com"])),
    ("user-data-in-report", event(
        ["javax.net.ssl.SSLHandshakeException"],
        message="Unacceptable certificate: EMAILADDRESS=mobile@huawei.com, CN=root.home, contact asha.devi@gmail.com")),
    ("user-data-in-report", event([ISE], logs=[
        "Beginning install attempt for profile http://bit.ly/abc for asha.devi@gmail.com"])),
    ("form-record-not-saved", event(
        ["org.commcare.utils.SessionUnavailableException"], message="The user database has been closed!",
        frames=["org.commcare.CommCareApplication$2.getHandle",
                "org.commcare.tasks.FormRecordCleanupTask.updateAndWriteRecord",
                "org.commcare.android.database.user.models.FormRecord.updateAndWriteRecord",
                "org.commcare.android.database.user.models.FormRecord.updateAndProcessRecord",
                "org.commcare.android.database.user.models.FormRecord.finalizeRecord"])),
    ("form-record-not-saved", event(
        ["android.database.SQLException"], message="Failed to update Instance row 5764",
        frames=["org.commcare.android.database.user.models.FormRecord.finalizeRecord",
                "org.commcare.android.database.user.models.FormRecord.updateStatus"])),
    ("form-cannot-be-decrypted", event(
        ["java.lang.Exception", "java.security.InvalidAlgorithmParameterException"],
        message="Failed to initialize decryption cipher : Invalid IV",
        frames=["org.javarosa.core.services.Logger.exception", "org.commcare.utils.FormUploadUtil.getDecryptCipher",
                "org.commcare.network.EncryptedFileBody.writeTo"])),
    ("encrypted-db-open-crash", event(
        ["android.database.sqlite.SQLiteDatabaseLockedException"], error_type="FATAL",
        message="database is locked (code 5): , while compiling: SELECT COUNT(*) FROM sqlite_schema;",
        frames=["net.zetetic.database.sqlcipher.SQLiteDatabase.openOrCreateDatabase",
                "org.commcare.models.database.DbUtil.trySqlCipherDbUpdate",
                "org.commcare.models.database.user.DatabaseUserOpenHelper.getWritableDatabase"])),
    ("connect-db-unreadable", event(
        ["java.lang.RuntimeException"], message="We don't find a record in db to get passphrase",
        frames=["org.commcare.connect.database.ConnectDatabaseUtils.getConnectDbPassphrase",
                "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle",
                "org.commcare.models.database.SqlStorage.iterate"])),
    ("connect-db-unreadable", event(error_type="FATAL", exceptions=[
        {"type": "java.lang.RuntimeException", "exception_message": "Unable to start activity", "frames": []},
        {"type": "org.commcare.connect.network.LoginInvalidatedException",
         "exception_message": "Login invalidated due to reason: PERSONALID_DB_STARTUP_ERROR",
         "frames": [{"symbol": "org.commcare.utils.GlobalErrorUtil.triggerGlobalError"},
                    {"symbol": "org.commcare.connect.PersonalIdManager.init"}]}])),
    ("sync-encryption-key-missing", event(
        ["java.lang.Exception", "java.lang.Exception"],
        message="Encryption Key Failure: Failed to get or generate encryption key for data pull sync",
        frames=["org.javarosa.core.services.Logger.exception", "org.commcare.tasks.DataPullTask.doTaskBackgroundHelper"])),
    ("personalid-credentials-rejected", event(
        [LOGIN], message="Login invalidated due to reason: PERSONALID_LOST_CONFIGURATION_ERROR",
        frames=["org.commcare.utils.GlobalErrorUtil.triggerGlobalError",
                "org.commcare.connect.network.personalId.ConnectSsoHelper$1.onFailure"])),
]
SHIPPED_EXAMPLES = [pytest.param(*x, id="%d-%s" % (n, x[0])) for n, x in enumerate(SHIPPED_EXAMPLES)]


@pytest.mark.parametrize("name, ev", SHIPPED_EXAMPLES)
def test_shipped_entries_match_what_the_app_reports(name, ev):
    entries = wi.load()
    assert [f["name"] for f in wi.check([ev], entries)] == [name]


@pytest.mark.parametrize("ev", [
    event([SQLITE], message="file is not a database",
          frames=["org.commcare.models.database.user.DatabaseUserOpenHelper.getWritableDatabase"]),
    event(error_type="ANR", threads=[{"blamed": True, "frames": [
        {"symbol": "org.commcare.models.database.connect.DatabaseConnectOpenHelper.getWritableDatabase"}]}]),
    event([LOGIN], message="Login invalidated due to reason: PERSONALID_LOGIN_FROM_DIFFERENT_DEVICE_ERROR"),
    event([ISE], message="Error at line 12, offset +1234"),
    event(["java.lang.Exception"], message="Failed to get or generate encryption key",
          frames=["org.commcare.tasks.SomethingElse.run"]),
    event(error_type="ANR", threads=[{"blamed": "true", "crashed": "false", "frames": [
        {"symbol": "net.zetetic.database.sqlcipher.SQLiteConnection.nativePrepareStatement"},
        {"symbol": "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle"}]}]),
    event(["java.lang.Exception"], message="Error during task execution: : No element in table USER with names "
          "[username] and values [mary@kmc-ug.commcarehq.org]"),
    event(["org.commcare.resources.model.UnresolvedResourceException", "javax.net.ssl.SSLHandshakeException"],
          message="Unacceptable certificate: EMAILADDRESS=mobile@huawei.com, CN=root.home, L=Wuhan, ST=Hubei, C=CN"),
    event([ISE], message="Unacceptable certificate: emailAddress=admin@example.org, CN=proxy.local, O=Example"),
    event(["org.commcare.resources.model.UnresolvedResourceException"],
          logs=["Beginning install attempt for profile http://bit.ly/simpouss@gmail.com"]),
    event(["org.commcare.resources.model.UnresolvedResourceException"],
          message="Install failed for profile http://bit.ly/simpouss@gmail.com"),
    event(["javax.net.ssl.SSLHandshakeException"],
          logs=["Handshake refused: EMAILADDRESS=mobile@huawei.com, CN=root.home, L=Wuhan"]),
    event(["javax.net.ssl.SSLHandshakeException"],
          logs=["Handshake refused: emailAddress=admin@example.org, CN=proxy.local"]),
    event(["org.commcare.resources.model.UnresolvedResourceException"],
          logs=["Beginning install attempt for profile https://bit.ly/mahadikhalifanassir14@gmail.com"]),
    event(["java.lang.RuntimeException"], message="We don't find a record in db to get passphrase", app_version="2.57.0",
          frames=["org.commcare.connect.database.ConnectDatabaseUtils.getConnectDbPassphrase",
                  "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle"]),
    event(["org.commcare.connect.network.LoginInvalidatedException"], app_version="2.57.0", error_type="FATAL",
          message="Login invalidated due to reason: PERSONALID_DB_STARTUP_ERROR"),
    event(logs=["login|+254712345678|0123456789abcdef0123456789abcdef", "Remote Auth Successful|+254712345678",
                "User Sync Successful|mary@kmc-ug.commcarehq.org",
                "Install attempt unsuccessful from: https://www.commcarehq.org/a/proj/apps/download/abc/"
                "media_profile.ccpr?latest=true&profile=None&username=+254712345678|Failed to connect"]),
])
def test_shipped_entries_leave_expected_reports_alone(ev):
    assert wi.check([ev], wi.load()) == []


def test_connect_db_unreadable_skips_2_57_0_only():
    entries = wi.load()
    passphrase = dict(message="We don't find a record in db to get passphrase",
                      frames=["org.commcare.connect.database.ConnectDatabaseUtils.getConnectDbPassphrase",
                              "org.commcare.connect.database.ConnectDatabaseHelper$1.getHandle"])
    events = [event(["java.lang.RuntimeException"], app_version="2.57.0", issue_id="fe2ddf9e", **passphrase),
              event(["java.lang.RuntimeException"], app_version="2.65.0", issue_id="cd076d78", error_type="FATAL",
                    **passphrase)]
    [f] = wi.check(events, entries)
    assert f["name"] == "connect-db-unreadable"
    assert (f["events"], f["versions"], f["issue_ids"]) == (1, ["2.65.0"], ["cd076d78"])


def test_cli_markdown_and_json(tmp_path, capsys):
    lst = write_list(tmp_path, GOOD)
    events = tmp_path / "events.json"
    events.write_text(json.dumps([event([SQLITE], frames=["x.DatabaseUserOpenHelper.getWritableDatabase"],
                                        keys={"device_id": "d1", "domain": "proj-a"})]), encoding="utf-8")
    assert wi.main([str(events), "--list", str(lst)]) == 0
    out = capsys.readouterr().out
    assert "Something that never happens `some-watch`" in out and "| 1 (1) |" in out and "It loses data" in out
    assert wi.main([str(events), "--list", str(lst), "--json"]) == 0
    [f] = json.loads(capsys.readouterr().out)
    assert f["name"] == "some-watch" and f["projects"] == ["proja"]


def test_cli_nothing_seen(tmp_path, capsys):
    events = tmp_path / "events.json"
    events.write_text("[]", encoding="utf-8")
    assert wi.main([str(events), "--list", str(write_list(tmp_path, GOOD))]) == 0
    assert "No watched issue was seen." in capsys.readouterr().out


def test_cli_validate_reports_errors(tmp_path, capsys):
    assert wi.main(["--validate", "--list", str(write_list(tmp_path, GOOD))]) == 0
    assert wi.main(["--validate", "--list", str(write_list(tmp_path, GOOD + GOOD))]) == 1
    assert "listed twice" in capsys.readouterr().err


def test_threads_read_bq_json_booleans():
    e = event(error_type="ANR", threads=[
        {"blamed": "false", "crashed": "false", "frames": [{"symbol": "x.Worker.run"}]},
        {"blamed": "true", "crashed": "false", "frames": [{"symbol": "x.SqlStorage.iterate"}]}])
    assert wi.matches({"method": ["SqlStorage.iterate"]}, e)
    assert not wi.matches({"method": ["Worker.run"]}, e)


@pytest.mark.parametrize("pattern, expected", [
    (r"(?<![\w+])\+[1-9][0-9]{8,14}\b", r"\+[1-9][0-9]{8,14}\b"),
    (r"a(?=b(c)d)e", "ae"),
    (r"^(?!(login|x)\|).*?y", "^.*?y"),
    (r"[(?=]x(?!y)", "[(?=]x"),
    (r"\(?!x", r"\(?!x"),
    ("plain (group)", "plain (group)"),
])
def test_without_lookarounds(pattern, expected):
    assert wi.without_lookarounds(pattern) == expected


def test_load_rejects_what_re2_cannot_run(tmp_path):
    with pytest.raises(wi.ki.ListError, match="RE2"):
        wi.load(write_list(tmp_path, GOOD.replace('exception = ["SQLiteException"]', r"message = '(a)\1'")))


def sql_keeps(table, ev):
    """What watched_issues_daily.sql does with one table of sql_tables, in Python."""
    def norm(s):
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())
    exceptions = ev.get("exceptions") or []
    symbols = [norm(s) for s in wi.frame_symbols(ev)]
    checks = [
        not table["error_types"] or ev.get("error_type") in table["error_types"],
        table["symbol"] is None or any(re.search(table["symbol"], s) for s in symbols),
        table["type"] is None or any(re.search(table["type"], norm(x.get("type"))) for x in exceptions),
        table["message"] is None or any(re.search(table["message"], x.get("exception_message") or "")
                                        for x in exceptions),
        table["log"] is None or any(re.search(table["log"], line.get("message") or "")
                                    for line in ev.get("logs") or []),
        table["invariant"] is None or (wi.custom_key(ev, "invariant") or "").strip() == table["invariant"],
    ]
    return all(checks)


def test_sql_filter_keeps_every_event_the_shipped_list_matches():
    entries = wi.load()
    tables = wi.sql_tables(entries)
    assert len(tables) == sum(len(e["match"]) for e in entries.values())
    for name, ev in [p.values for p in SHIPPED_EXAMPLES]:
        assert any(sql_keeps(t, ev) for t in tables if t["name"] == name), name


def test_sql_tables_shape():
    entries = {"w": entry({"method": ["ConnectDatabaseHelper$1.getHandle", "Foo"], "error_types": ["FATAL"]},
                          {"exception": ["java.lang.Exception"], "message": r"(?<!x)abc", "invariant": " k "})}
    a, b = wi.sql_tables(entries)
    assert a == {"name": "w", "error_types": ["FATAL"], "symbol": "connectdatabasehelper.*gethandle|foo",
                 "type": None, "message": None, "log": None, "invariant": None}
    assert (b["type"], b["message"], b["invariant"]) == ("java.*lang.*exception", "abc", "k")


def test_daily_sql_holds_the_current_list():
    sql = wi.DAILY_SQL.read_text(encoding="utf-8")
    assert "JSON_QUERY_ARRAY(%s)" % wi.sql_literal(wi.load()) in sql, \
        "run: python watched_issues.py --sql-literal, and paste it into watched_issues_daily.sql"


def test_sql_literal_round_trips():
    lit = wi.sql_literal(wi.load())
    body = re.sub(r"\\(.)", r"\1", lit[1:-1])
    assert json.loads(body) == wi.sql_tables(wi.load())


def test_fill_sql():
    sql = "SELECT CURRENT_DATE() FROM UNNEST(JSON_QUERY_ARRAY('[]')) t, x(JSON_QUERY_ARRAY(t, '$.a'))"
    out = wi.fill_sql(sql, "'[1]'", "2026-12-02")
    assert out == "SELECT DATE '2026-12-02' FROM UNNEST(JSON_QUERY_ARRAY('[1]')) t, x(JSON_QUERY_ARRAY(t, '$.a'))"
    assert wi.fill_sql(sql, "'[1]'").startswith("SELECT CURRENT_DATE()")
    with pytest.raises(ValueError, match="found 0"):
        wi.fill_sql("SELECT 1", "'[]'")


def test_cli_sql(capsys):
    assert wi.main(["--sql", "--run-date", "2026-12-02"]) == 0
    out = capsys.readouterr().out
    assert "CURRENT_DATE()" not in out and "DATE '2026-12-02'" in out
    assert wi.sql_literal(wi.load()) in out
    assert wi.main(["--sql-literal"]) == 0
    assert capsys.readouterr().out.strip() == wi.sql_literal(wi.load())
