"""Tests for watched_issues.py. Run with `python -m pytest mobile/release_health`."""
import json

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


@pytest.mark.parametrize("name, ev", [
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
    ("user-data-in-report", event([ISE], logs=["login|mary@kmc-ug.commcarehq.org|abc"])),
])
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
])
def test_shipped_entries_leave_expected_reports_alone(ev):
    assert wi.check([ev], wi.load()) == []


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
