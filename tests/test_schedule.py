"""Block 1 of Job A: passages, the schedule parser, the cache file, and the preaching_schedule tool."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from servers.workspace import server as ws_server
from servers.workspace.config import ConfigError, parse_config
from servers.workspace.schedule import (ScheduleSettings, parse_date, parse_tab, quarter_tabs,
                                        split_preachers)
from shared import schedule_cache
from shared.passages import find_passage, passage_key, same_passage
from tests.test_workspace import SHEET_ID, SHEET_PATH, FakeGoogle, make_client

SETTINGS = ScheduleSettings(time_zone="America/Denver")

# Shaped like the real sheet: a title row, a blank row, the header on row 3, dated rows,
# then an undated backlog of ideas. Names and titles are made up.
Q4 = [
    ["", "", "Class Schedule", "", "", "", "Q4 Preaching Schedule"],
    [],
    ["", "Date", "Topic / Section", "Teacher", "Men's Study Leader", "Youth Group Leader",
     "Series | Text | Title", "Preacher", "Please add application questions below: "],
    ["", "10/4/2026", "Class 5", "Sam", "", "", 'Genesis 2.5-17: "The Perfect World"', "Sam"],
    ["", "10/11/2026", "Class 6", "Sam", "N/A", "N/A", 'Genesis 2.18-25: "Ultimate Marriage"', "Jack"],
    ["", "10/18/2026", "Class 7", "Sam", "Joel", "Sam", 'Genesis 3.1-7: "The Fall: Part 1"', "Brian H"],
    ["", "10/25/2026", "Class 8", "Sam", "Jack", "Sam", 'Genesis 3.8-13: "The Fall: Part 2"', "Josh G"],
    ["", "11/1/2026", "Class 9", "Sam", "Matt", "Sam", 'Genesis 3.14-21: "The Fall: Part 3"', "Joel"],
    ["", "11/8/20206", "Class 10", "Sam", "N/A", "N/A", 'Genesis 3.22-24: "The Fall: Part 4"', "Sam"],
    ["", "11/15/2026", "Theology 1", "Sam", "Joel", "", 'Genesis 4.1-16: "Cain\'s Sin & God\'s Grace"', "Matt"],
    ["", "11/22/2026", "Theology 2", "Sam", "Jack", "", 'Genesis 4.17-5.32: "Seeds Of Sin & Hope"', "Matt"],
    ["", "11/29/2026", "Hebrews", "Joel", "Matt", "",
     "Advent Week 1: Isaiah 9.1-7 - Rejoicing at the Messiah's Coming", "Matt"],
    ["", "12/6/2026", "Hebrews", "Joel", "", "", "Advent Week 2: Isaiah 11 - The Reign of the Messiah", "Joel"],
    ["", "12/13/2026", "Hebrews", "Joel", "", "", "Advent Week 3: Isaiah 35 - Redemption", "Jack"],
    ["", "12/20/2026", "Hebrews", "Joel", "", "", "Advent Week 4: Isaiah 40.1-11 - Comfort", "Sam"],
    ["", "12/27/2026", "(No class?)", "-", "", "", "One Off", "Joe/Matt"],
    ["", "", "", "", "", "", "", "", "", "", "A future series idea | Mark 9.42-50"],
    ["", "", "", "", "", "", 'Genesis 5.1-6:8 "The Increase & Decrease Of Humanity"'],
]
NOV_18 = date(2026, 11, 18)


# ---- passages ----

@pytest.mark.parametrize("text, found, key", [
    ('Genesis 4.17-5.32: "Seeds Of Sin & Hope"', "Genesis 4.17-5.32", "genesis4:17-5:32"),
    ("Genesis 4:17–5:32 | Seeds of Sin & Hope", "Genesis 4:17–5:32", "genesis4:17-5:32"),
    ("Genesis 4:17-5.32 | Seeds of Sin & Hope", "Genesis 4:17-5.32", "genesis4:17-5:32"),
    ("Advent Week 1: Isaiah 9.1-7 - Rejoicing at the Messiah's Coming", "Isaiah 9.1-7", "isaiah9:1-7"),
    ("Advent Week 2: Isaiah 11 - The Reign of the Messiah", "Isaiah 11", "isaiah11"),
    ("Scripture Reading: 1 John 3:1—3", "1 John 3:1—3", "1john3:1-3"),
    ("Psalms 23", "Psalms 23", "psalm23"),
    ("genesis 2.5 - 17", "genesis 2.5 - 17", "genesis2:5-17"),
])
def test_passages_are_found_and_reduced_to_one_form(text, found, key):
    assert find_passage(text) == found
    assert passage_key(text) == key


@pytest.mark.parametrize("text", ["One Off", "Hebrews", "", None, "Advent Week 1", "Jobs 3 openings"])
def test_text_without_a_chapter_is_not_a_passage(text):
    assert find_passage(text) is None and passage_key(text) is None


def test_same_passage_needs_a_passage_on_both_sides():
    assert same_passage("Genesis 4.1-16", "Genesis 4:1–16 | Cain's Sin")
    assert not same_passage("Genesis 4.1-16", "Genesis 4:1-17")
    assert not same_passage("One Off", "One Off")


# ---- parser ----

def test_q4_rows_parse_to_the_documented_shape():
    rows, problems = parse_tab("Q4", Q4, SETTINGS, NOV_18, date(2027, 1, 13))
    assert [r["date"] for r in rows] == ["2026-11-22", "2026-11-29", "2026-12-06", "2026-12-13",
                                         "2026-12-20", "2026-12-27"]
    assert rows[0] == {
        "date": "2026-11-22", "tab": "Q4", "row": 11,
        "raw": 'Genesis 4.17-5.32: "Seeds Of Sin & Hope"',
        "passage": "Genesis 4.17-5.32", "passage_key": "genesis4:17-5:32",
        "preachers": ["Matt"],
    }
    assert rows[-1] == {
        "date": "2026-12-27", "tab": "Q4", "row": 16, "raw": "One Off",
        "passage": None, "passage_key": None, "preachers": ["Joe", "Matt"],
    }
    assert problems == ['Q4 row 9: date "11/8/20206" is not a date']


def test_undated_backlog_rows_are_skipped_not_reported():
    rows, problems = parse_tab("Q4", Q4, SETTINGS, date(2026, 1, 1), date(2027, 12, 31))
    assert len(rows) == 12                      # 13 dated rows minus the one with the typo
    assert all("5.1-6:8" not in r["raw"] and "Mark" not in r["raw"] for r in rows)
    assert len(problems) == 1


def test_columns_are_found_by_header_text_not_position():
    moved = [["Notes", "Preacher", "Series | Text | Title", "Date"],
             ["x", "Pat", "Mark 1.1-8: \"Beginning\"", "11/22/2026"]]
    rows, problems = parse_tab("Q4", moved, SETTINGS, NOV_18, date(2026, 12, 31))
    assert problems == []
    assert rows[0]["preachers"] == ["Pat"] and rows[0]["passage_key"] == "mark1:1-8" and rows[0]["row"] == 2


def test_missing_header_row_is_reported():
    rows, problems = parse_tab("Q4", [["a", "b"], ["11/22/2026", "Pat"]], SETTINGS, NOV_18, date(2026, 12, 31))
    assert rows == [] and "couldn't find the header row" in problems[0]


@pytest.mark.parametrize("cell, expected", [
    ("11/22/2026", date(2026, 11, 22)), (" 1/3/2027 ", date(2027, 1, 3)),
    ("11/8/20206", None), ("13/40/2026", None), ("Nov 22", None), ("", None),
])
def test_dates_are_read_strictly(cell, expected):
    assert parse_date(cell) == expected


@pytest.mark.parametrize("cell, names", [
    ("Joe/Matt", ["Joe", "Matt"]), ("Brian H", ["Brian H"]), ("Pat & Sam", ["Pat", "Sam"]),
    ("Pat and Sam", ["Pat", "Sam"]), ("-", []), ("", []), ("?", []), ("Brandon", ["Brandon"]),
    ("Joel?", ["Joel"]), ("Joe?/Matt", ["Joe", "Matt"]), ("??", []),     # pencilled in
])
def test_preacher_cells_split_into_names(cell, names):
    assert split_preachers(cell) == names


def test_quarter_tabs_cover_the_window_across_a_year_end():
    assert quarter_tabs(SETTINGS, date(2026, 11, 18), date(2026, 12, 30)) == ["Q4"]
    assert quarter_tabs(SETTINGS, date(2026, 12, 2), date(2027, 1, 27)) == ["Q4", "Q1"]
    assert quarter_tabs(SETTINGS, date(2026, 9, 20), date(2026, 10, 4)) == ["Q3", "Q4"]


# ---- config ----

def test_schedule_block_is_read_and_checked():
    cfg = parse_config({"sheets": {"preaching_schedule": {
        "id": "x", "schedule": {"time_zone": "America/Denver", "preacher_header": "Speaker"}}}})
    settings = cfg.sheets["preaching_schedule"].schedule
    assert settings.time_zone == "America/Denver" and settings.preacher_header == "Speaker"
    assert settings.tab_format == "Q{quarter}"
    assert parse_config({"sheets": {"s": {"id": "x"}}}).sheets["s"].schedule is None


@pytest.mark.parametrize("block, phrase", [
    ({}, "needs a time_zone"),
    ({"time_zone": "Mountain"}, "not a time zone"),
    ({"time_zone": "America/Denver", "tab_format": "Q{month}"}, "may only use"),
    ("Q4", "block of settings"),
])
def test_schedule_block_mistakes_are_explained(block, phrase):
    with pytest.raises(ConfigError, match=phrase):
        parse_config({"sheets": {"s": {"id": "x", "schedule": block}}})


# ---- cache ----

def test_cache_round_trip_and_staleness(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOEBE_STATE_DIR", str(tmp_path))
    made = datetime(2026, 11, 18, 9, 0, 4, tzinfo=timezone(timedelta(hours=-7)))
    path = schedule_cache.write_cache({"generated_at": made.isoformat(), "rows": [{"date": "2026-11-22"}]})
    assert path == tmp_path / "cache" / "preaching_schedule.json"
    assert [p.name for p in path.parent.iterdir()] == ["preaching_schedule.json"]   # no temp file left

    data, why = schedule_cache.read_cache(now=made + timedelta(minutes=5))
    assert why is None and data["rows"][0]["date"] == "2026-11-22"

    data, why = schedule_cache.read_cache(now=made + timedelta(minutes=45))
    assert data is None and "45 minutes old" in why


def test_cache_problems_are_reasons_not_crashes(tmp_path, monkeypatch):
    monkeypatch.delenv("PHOEBE_STATE_DIR", raising=False)
    assert "PHOEBE_STATE_DIR" in schedule_cache.read_cache()[1]
    with pytest.raises(schedule_cache.CacheError, match="PHOEBE_STATE_DIR"):
        schedule_cache.write_cache({})

    monkeypatch.setenv("PHOEBE_STATE_DIR", str(tmp_path))
    assert "hasn't been read yet" in schedule_cache.read_cache()[1]
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "preaching_schedule.json").write_text("{not json")
    assert "couldn't be read" in schedule_cache.read_cache()[1]


# ---- the tool ----

CONFIG = parse_config({"sheets": {"preaching_schedule": {
    "id": SHEET_ID, "default_tab": "Q4", "columns": "A:H", "schedule": {"time_zone": "America/Denver"}}}})
META = {"properties": {"title": "Preaching Schedule"},
        "sheets": [{"properties": {"title": f"Q{n}", "index": n}} for n in (1, 2, 3, 4)]}


@pytest.fixture
def schedule_tool(monkeypatch, tmp_path):
    def wire(pages, now, state_dir=True):
        fake = FakeGoogle({SHEET_PATH: META, **pages})
        monkeypatch.setattr(ws_server, "_client", make_client(fake))
        monkeypatch.setattr(ws_server, "_config", CONFIG)
        monkeypatch.setattr(ws_server, "_now", lambda: now)
        if state_dir:
            monkeypatch.setenv("PHOEBE_STATE_DIR", str(tmp_path))
        else:
            monkeypatch.delenv("PHOEBE_STATE_DIR", raising=False)
        return fake
    return wire


def test_preaching_schedule_reads_the_quarter_tab_and_saves_the_cache(schedule_tool, tmp_path):
    # 8:38 pm Wednesday in Denver is already Thursday in UTC; the window must start Wednesday.
    fake = schedule_tool({f"{SHEET_PATH}/values/'Q4'!A:H": {"values": Q4}},
                         datetime(2026, 11, 19, 3, 38, tzinfo=timezone.utc))
    result = ws_server.preaching_schedule(weeks=4)
    assert result["from"] == "2026-11-18" and result["to"] == "2026-12-16"
    assert result["generated_at"] == "2026-11-18T20:38:00-07:00"
    assert [r["date"] for r in result["rows"]] == ["2026-11-22", "2026-11-29", "2026-12-06", "2026-12-13"]
    assert result["problems"] == ['Q4 row 9: date "11/8/20206" is not a date']
    assert result["cache"] == "saved for check_sunday_readiness"
    assert [r.url.path for r in fake.api_requests] == [SHEET_PATH, f"{SHEET_PATH}/values/'Q4'!A:H"]

    saved = json.loads((tmp_path / "cache" / "preaching_schedule.json").read_text())
    assert saved["rows"] == result["rows"] and "cache" not in saved


def test_preaching_schedule_reads_two_tabs_near_a_quarter_end(schedule_tool):
    q3 = [["", "Date", "Series | Text | Title", "Preacher"],
          ["", "9/27/2026", 'Genesis 2.1-3: "Rest"', "Pat"]]
    schedule_tool({f"{SHEET_PATH}/values/'Q3'!A:H": {"values": q3},
                   f"{SHEET_PATH}/values/'Q4'!A:H": {"values": Q4}},
                  datetime(2026, 9, 23, 15, 0, tzinfo=timezone.utc))
    rows = ws_server.preaching_schedule(weeks=3)["rows"]
    assert [(r["date"], r["tab"]) for r in rows] == [("2026-09-27", "Q3"), ("2026-10-04", "Q4"), ("2026-10-11", "Q4")]


def test_preaching_schedule_still_answers_when_the_cache_cannot_be_saved(schedule_tool):
    schedule_tool({f"{SHEET_PATH}/values/'Q4'!A:H": {"values": Q4}},
                  datetime(2026, 11, 18, 16, 0, tzinfo=timezone.utc), state_dir=False)
    result = ws_server.preaching_schedule(weeks=4)
    assert result["rows"] and result["cache"].startswith("NOT saved: PHOEBE_STATE_DIR")


def test_preaching_schedule_needs_a_schedule_block(monkeypatch):
    monkeypatch.setattr(ws_server, "_config", parse_config({"sheets": {"s": {"id": "x"}}}))
    with pytest.raises(ToolError, match="schedule:"):
        ws_server.preaching_schedule()


# ---- whole chapters and leading labels (Dec 2026, Advent plans) ----

@pytest.mark.parametrize("a, b, expected", [
    ("Isaiah 11", "Isaiah 11:1-16", True),          # the chapter, and its verses
    ("Isaiah 11:1-10", "Isaiah 11", True),
    ("Isaiah 11", "Isaiah 11:3", True),
    ("Isaiah 11", "Isaiah 11:1-11:16", True),
    ("Isaiah 11", "Isaiah 11:1-12:6", False),       # runs into the next chapter
    ("Isaiah 11", "Isaiah 11-12", False),           # two chapters
    ("Isaiah 11", "Isaiah 12:1-6", False),
    ("Isaiah 11", "Micah 11:1-6", False),
    ("1 John 3", "1 John 3:16", True),
    ("1 John 3", "John 3:16", False),
    ("Isaiah 11:1-10", "Isaiah 11:1-16", False),    # two different verse ranges still differ
    ("Genesis 4.17-5.32", "Genesis 4:17-5:32", True),
    (None, "Isaiah 11", False),
])
def test_a_whole_chapter_agrees_with_verses_inside_it(a, b, expected):
    from shared.passages import same_or_whole_chapter
    assert same_or_whole_chapter(a, b) is expected
    assert same_or_whole_chapter(b, a) is expected


@pytest.mark.parametrize("title, expected", [
    ("Advent Week 2 | Isaiah 11 | The Reign of the Messiah in Righteousness",
     "Isaiah 11 | The Reign of the Messiah in Righteousness"),
    ("Advent Week 3 | Isaiah 35 | Redemption through the Messiah's Salvation",
     "Isaiah 35 | Redemption through the Messiah's Salvation"),
    ("Genesis 4:17-5:32 | Seeds of Sin & Hope", "Genesis 4:17-5:32 | Seeds of Sin & Hope"),
    ("Sermon: Isaiah 11 | The Reign | Matt Example", "Sermon: Isaiah 11 | The Reign | Matt Example"),
    ("Genesis Introduction | A Firm Foundation", "Genesis Introduction | A Firm Foundation"),
    ("Christmas Eve | Carols | Lessons", "Christmas Eve | Carols | Lessons"),   # no passage anywhere
    ("", ""),
    (None, ""),
])
def test_a_leading_label_is_dropped_only_before_a_passage(title, expected):
    from shared.passages import drop_label
    assert drop_label(title) == expected


# ---- one sheet per year (Dec 2026: the 2027 sheet) ----

SHEET_2027 = "SHEET2027ID"
PATH_2027 = SHEET_PATH.replace(SHEET_ID, SHEET_2027)
TWO_YEARS = parse_config({"sheets": {
    "preaching_schedule": {"id": SHEET_ID, "default_tab": "Q4", "columns": "A:H",
                           "schedule": {"time_zone": "America/Denver", "year": 2026}},
    "preaching_schedule_2027": {"id": SHEET_2027, "default_tab": "Q1", "columns": "A:F",
                                "schedule": {"time_zone": "America/Denver", "year": 2027}}}})
# Shaped like the real 2027 sheet: fewer columns, preacher in F, someone pencilled in.
Q1_2027 = [
    ["", "", "E4:12 Schedule", "", "Q1 Preaching Schedule"],
    [],
    ["", "Date", "Topic / Section", "Teacher", "Series | Text | Title", "Preacher"],
    ["", "1/3/2027", "Hebrews", "Sam", '"Rest" Series: Genesis 2.1-3: "The Rest of God"', "Matt"],
    ["", "1/10/2027", "Hebrews", "Sam", 'Matthew 11.28-30: "Rest for the Weary"', "Matt"],
    ["", "1/17/2027", "Hebrews", "Sam", 'Hebrews 4.3-11: "Try To Get Some Rest"', "Matt"],
    ["", "1/24/2027", "Hebrews", "Sam", 'Genesis 6:1-8 "The Climax"', "Joel?"],
    ["", "1/31/2027", "Hebrews", "Sam", 'Genesis 6:9-7.24: "The Ark"', "Matt"],
]


def wire_two_years(monkeypatch, tmp_path, pages, now):
    meta_2027 = {"properties": {"title": "2027"},
                 "sheets": [{"properties": {"title": f"Q{n}", "index": n}} for n in (1, 2, 3, 4)]}
    fake = FakeGoogle({SHEET_PATH: META, PATH_2027: meta_2027, **pages})
    monkeypatch.setattr(ws_server, "_client", make_client(fake))
    monkeypatch.setattr(ws_server, "_config", TWO_YEARS)
    monkeypatch.setattr(ws_server, "_now", lambda: now)
    monkeypatch.setenv("PHOEBE_STATE_DIR", str(tmp_path))
    return fake


def test_late_december_reads_q4_of_this_year_s_sheet_and_q1_of_next_year_s(monkeypatch, tmp_path):
    # Wed Dec 9, 2026, 9:00 am: the window runs into February, which the 2026 sheet's Q1 can't cover.
    fake = wire_two_years(monkeypatch, tmp_path, {
        f"{SHEET_PATH}/values/'Q4'!A:H": {"values": Q4},
        f"{PATH_2027}/values/'Q1'!A:F": {"values": Q1_2027}},
        datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc))
    result = ws_server.preaching_schedule(weeks=8)
    assert [(r["date"], r["tab"]) for r in result["rows"]] == [
        ("2026-12-13", "Q4"), ("2026-12-20", "Q4"), ("2026-12-27", "Q4"),
        ("2027-01-03", "Q1"), ("2027-01-10", "Q1"), ("2027-01-17", "Q1"), ("2027-01-24", "Q1"),
        ("2027-01-31", "Q1")]
    jan_24 = next(r for r in result["rows"] if r["date"] == "2027-01-24")
    assert jan_24["preachers"] == ["Joel"] and jan_24["passage"] == "Genesis 6:1-8"
    assert result["sheet"] == "preaching_schedule, preaching_schedule_2027"
    assert result["problems"] == ['Q4 row 9: date "11/8/20206" is not a date']     # the fixture's typo
    assert f"{SHEET_PATH}/values/'Q1'!A:H" not in [r.url.path for r in fake.api_requests]


def test_dates_typed_with_last_year_on_a_year_sheet_are_reported(monkeypatch, tmp_path):
    copied = [row[:] for row in Q1_2027]
    copied[3][1] = "1/3/2026"           # the template's year, left in
    wire_two_years(monkeypatch, tmp_path, {f"{PATH_2027}/values/'Q1'!A:F": {"values": copied}},
                   datetime(2027, 1, 1, 16, 0, tzinfo=timezone.utc))
    result = ws_server.preaching_schedule(weeks=3)
    assert [r["date"] for r in result["rows"]] == ["2027-01-10", "2027-01-17"]
    assert result["problems"] == ['Q1 row 4: date "1/3/2026" is in 2026, but this sheet is for 2027']


def test_a_year_with_no_sheet_is_a_problem_not_a_crash(monkeypatch, tmp_path):
    only_2026 = parse_config({"sheets": {"preaching_schedule": {
        "id": SHEET_ID, "columns": "A:H", "schedule": {"time_zone": "America/Denver", "year": 2026}}}})
    fake = FakeGoogle({SHEET_PATH: META, f"{SHEET_PATH}/values/'Q4'!A:H": {"values": Q4}})
    monkeypatch.setattr(ws_server, "_client", make_client(fake))
    monkeypatch.setattr(ws_server, "_config", only_2026)
    monkeypatch.setattr(ws_server, "_now", lambda: datetime(2026, 12, 23, 16, 0, tzinfo=timezone.utc))
    monkeypatch.setenv("PHOEBE_STATE_DIR", str(tmp_path))
    result = ws_server.preaching_schedule(weeks=3)
    assert [r["date"] for r in result["rows"]] == ["2026-12-27"]
    assert result["problems"] == ['Q4 row 9: date "11/8/20206" is not a date',
                                  "No schedule sheet for 2027 is listed in workspace.yaml"]


@pytest.mark.parametrize("year, phrase", [("2027", "a year like"), (27, "a year like"), (True, "a year like")])
def test_a_schedule_year_must_be_a_year(year, phrase):
    with pytest.raises(ConfigError, match=phrase):
        parse_config({"sheets": {"s": {"id": "x", "schedule": {"time_zone": "America/Denver", "year": year}}}})


def test_two_sheets_for_one_year_are_refused():
    block = {"time_zone": "America/Denver", "year": 2027}
    with pytest.raises(ConfigError, match="same year"):
        parse_config({"sheets": {"a": {"id": "x", "schedule": block}, "b": {"id": "y", "schedule": block}}})
