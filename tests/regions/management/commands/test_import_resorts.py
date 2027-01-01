"""
tests/regions/management/commands/test_import_resorts.py.

Covers ``import_resorts``: read-only by default, the three ``--mode``
operations in isolation and combination, retirement by ``status`` and
restore by a blank one (SNOW-1404 — nothing is deleted, and a resort the
sheet does not list is reported and left alone), the region a row needs
to be created at all and the canton its country needs (SNOW-1509), the creation-time-only
``latitude``/``longitude`` pair, and the all-or-nothing behaviour on a
malformed sheet.
"""

from __future__ import annotations

import datetime as dt
import uuid as uuid_module
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command, load_command_class
from django.core.management.base import CommandError

from apps.regions.management.commands.import_resorts import (
    Command as ImportResortsCommand,
)
from apps.regions.models import Pass, Resort
from tests.factories import (
    MicroRegionFactory,
    PassFactory,
    ResortFactory,
    non_swiss_micro_region,
)

COLUMNS = [
    "uuid",
    "name",
    "name_alt",
    "region",
    "canton",
    "operator_name",
    "website",
    "why_it_matters",
    "top_elevation_m",
    "base_elevation_m",
    "num_runs",
    "num_lifts",
    "total_piste_km",
    "typical_season_open",
    "typical_season_close",
    "status",
    "retired_at",
    "retired_note",
    "notes",
    "kind",
    "tier",
    "passes",
    "latitude",
    "longitude",
    "geocode_source",
    "geocode_confidence",
    "needs_review",
    "curated",
]


def _sheet(
    tmp_path: Path,
    rows: list[dict[str, str]],
    columns: list[str] | None = None,
) -> str:
    """Write a TSV export holding ``rows`` and return its path as a string."""
    columns = columns or COLUMNS
    lines = ["\t".join(columns)]
    lines += ["\t".join(row.get(column, "") for column in columns) for row in rows]
    path = tmp_path / "resorts.tsv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


@pytest.mark.django_db
class TestImportResortsUpdate:
    """``update`` mode — overwrite editorial fields on rows that exist."""

    def test_dry_run_does_not_write(self, tmp_path: Path) -> None:
        """A bare invocation reports the diff and changes nothing."""
        resort = ResortFactory.create(name="Verbier", operator_name="")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "operator_name": "Téléverbier",
                    "num_lifts": "34",
                }
            ],
        )

        out = StringIO()
        call_command("import_resorts", "--file", sheet, stdout=out, verbosity=2)

        assert (
            "0 resort(s) to add, 1 to update, 0 to retire, 0 to restore; "
            "0 not in the sheet (left alone)." in out.getvalue()
        )
        assert "operator_name: '' -> 'Téléverbier'" in out.getvalue()
        assert "Dry-run" in out.getvalue()
        resort.refresh_from_db()
        assert resort.operator_name == ""

    def test_commit_updates_editorial_fields(self, tmp_path: Path) -> None:
        """``--commit`` writes the sheet's values onto the matching resort."""
        resort = ResortFactory.create(name="Zermatt")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Zermatt",
                    "name_alt": "Matterhorn",
                    "operator_name": "Zermatt Bergbahnen AG",
                    "website": "https://www.matterhornparadise.ch",
                    "top_elevation_m": "3899",
                    "base_elevation_m": "1620",
                    "num_lifts": "51",
                    "total_piste_km": "322",
                    "typical_season_open": "11-01",
                    "typical_season_close": "04-30",
                    "notes": "Combined Zermatt-Cervinia domain",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert resort.name_alt == "Matterhorn"
        assert resort.operator_name == "Zermatt Bergbahnen AG"
        assert resort.top_elevation_m == 3899
        assert resort.total_piste_km == 322.0
        assert resort.typical_season_open == "11-01"
        assert resort.notes == "Combined Zermatt-Cervinia domain"

    def test_blank_cell_clears_the_field(self, tmp_path: Path) -> None:
        """A blank numeric cell nulls the field — the sheet is authoritative."""
        resort = ResortFactory.create(name="Braunwald", num_lifts=10)
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Braunwald", "notes": "closed"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert resort.num_lifts is None

    def test_region_and_canton_are_not_overwritten(self, tmp_path: Path) -> None:
        """The DB owns region/canton; a sheet value never overrides them."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        other = MicroRegionFactory.create(region_id="CH-9999")
        resort = ResortFactory.create(name="Verbier", region=region, canton="VS")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "region": other.region_id,
                    "canton": "GR",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert resort.region == region
        assert resort.canton == "VS"

    def test_update_mode_alone_neither_adds_nor_deletes(self, tmp_path: Path) -> None:
        """``--mode update`` touches only rows that already exist."""
        existing = ResortFactory.create(name="Verbier", operator_name="")
        unlisted = ResortFactory.create(name="Unlisted")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(existing.uuid),
                    "name": "Verbier",
                    "operator_name": "Téléverbier",
                },
                {"uuid": str(uuid_module.uuid4()), "name": "Brand new"},
            ],
        )

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "update",
            "--commit",
            verbosity=0,
        )

        existing.refresh_from_db()
        assert existing.operator_name == "Téléverbier"
        assert Resort.objects.filter(pk=unlisted.pk).exists()
        assert Resort.objects.count() == 2


@pytest.mark.django_db
class TestImportResortsAdd:
    """``add`` mode — create resorts the sheet lists but the DB lacks."""

    def test_creates_row_with_region_and_canton(self, tmp_path: Path) -> None:
        """A sheet row carrying region + canton becomes a new resort."""
        MicroRegionFactory.create(region_id="CH-4115")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                    "num_lifts": "4",
                }
            ],
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        resort = Resort.objects.get(uuid=new_uuid)
        assert resort.name == "Brand new resort"
        assert resort.canton == "VS"
        assert resort.num_lifts == 4

    def test_a_non_swiss_row_with_a_blank_canton_is_created(
        self, tmp_path: Path
    ) -> None:
        """SNOW-1509: a resort in Austria is created with no canton."""
        region = non_swiss_micro_region(region_id="AT-07-14")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Axamer Lizum",
                    "region": "AT-07-14",
                    "canton": "",
                }
            ],
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        resort = Resort.objects.get(uuid=new_uuid)
        assert resort.region == region
        assert resort.canton == ""

    def test_a_swiss_row_without_a_canton_is_an_error(self, tmp_path: Path) -> None:
        """SNOW-1509: a resort in Switzerland still needs its canton."""
        MicroRegionFactory.create(region_id="CH-4115")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "",
                }
            ],
        )

        err = StringIO()
        with pytest.raises(CommandError, match="1 sheet row"):
            call_command(
                "import_resorts",
                "--file",
                sheet,
                "--mode",
                "add",
                "--commit",
                stderr=err,
            )

        assert "in Switzerland, so the resort needs a canton" in err.getvalue()
        assert Resort.objects.count() == 0

    def test_row_without_region_is_an_error(self, tmp_path: Path) -> None:
        """A row missing its region is reported rather than guessed at."""
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(uuid_module.uuid4()), "name": "Brand new resort"}],
        )

        with pytest.raises(CommandError, match="1 sheet row"):
            call_command("import_resorts", "--file", sheet, "--mode", "add", "--commit")

        assert Resort.objects.count() == 0

    def test_unknown_region_is_an_error(self, tmp_path: Path) -> None:
        """A region_id with no MicroRegion is reported, not silently skipped."""
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Brand new resort",
                    "region": "CH-0000",
                    "canton": "VS",
                }
            ],
        )

        err = StringIO()
        with pytest.raises(CommandError, match="1 sheet row"):
            call_command(
                "import_resorts",
                "--file",
                sheet,
                "--mode",
                "add",
                "--commit",
                stderr=err,
            )

        assert "'CH-0000' does not exist" in err.getvalue()

    def test_marked_row_is_never_added(self, tmp_path: Path) -> None:
        """A NOT_A_SKI_RESORT row is retired, so add mode ignores it."""
        MicroRegionFactory.create(region_id="CH-4115")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Aigle",
                    "region": "CH-4115",
                    "canton": "VD",
                    "status": "NOT_A_SKI_RESORT",
                    "notes": "valley town",
                }
            ],
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        assert Resort.objects.count() == 0


@pytest.mark.django_db
class TestImportResortsRetire:
    """``retire`` mode — retire and restore by ``status``; never delete."""

    @pytest.mark.parametrize("status", list(Resort.RetiredReason.values))
    def test_status_retires_the_row(self, tmp_path: Path, status: str) -> None:
        """Every reason retires the row, kept, with its note."""
        kept = ResortFactory.create(name="Verbier")
        retired = ResortFactory.create(name="Aigle")
        sheet = _sheet(
            tmp_path,
            [
                {"uuid": str(kept.uuid), "name": "Verbier"},
                {
                    "uuid": str(retired.uuid),
                    "name": "Aigle",
                    "status": status.lower(),
                    "retired_note": "valley town, no lifts",
                },
            ],
        )

        out = StringIO()
        call_command("import_resorts", "--file", sheet, "--commit", stdout=out)

        assert "retired 1" in out.getvalue()
        assert list(Resort.objects.values_list("name", flat=True)) == ["Verbier"]
        retired.refresh_from_db()
        assert retired.retired_reason == status
        assert retired.retired_note == "valley town, no lifts"
        assert retired.retired_at is not None

    def test_sheet_date_is_used_for_a_fresh_retirement(self, tmp_path: Path) -> None:
        """A live row retired by the sheet takes the sheet's ``retired_at``."""
        resort = ResortFactory.create(name="Aigle")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Aigle",
                    "status": "CLOSED",
                    "retired_at": "2025-04-30T00:00:00+00:00",
                }
            ],
        )
        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert resort.retired_at == dt.datetime(2025, 4, 30, tzinfo=dt.UTC)

    def test_same_reason_keeps_the_date(self, tmp_path: Path) -> None:
        """Re-reading the same reason leaves ``retired_at`` alone."""
        when = dt.datetime(2024, 1, 1, tzinfo=dt.UTC)
        resort = ResortFactory.create(
            name="Aigle", retired_at=when, retired_reason="CLOSED"
        )
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Aigle", "status": "CLOSED"}],
        )

        out = StringIO()
        call_command("import_resorts", "--file", sheet, "--commit", stdout=out)

        assert "0 to retire" in out.getvalue()
        resort.refresh_from_db()
        assert resort.retired_at == when

    def test_new_reason_restamps_the_date(self, tmp_path: Path) -> None:
        """A changed reason is a new retirement, dated now."""
        when = dt.datetime(2024, 1, 1, tzinfo=dt.UTC)
        resort = ResortFactory.create(
            name="Aigle", retired_at=when, retired_reason="CLOSED"
        )
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Aigle", "status": "DUPLICATE"}],
        )
        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert resort.retired_reason == "DUPLICATE"
        assert resort.retired_at is not None and resort.retired_at > when

    def test_blank_status_restores(self, tmp_path: Path) -> None:
        """A retired row the sheet lists as live comes back."""
        resort = ResortFactory.create(
            name="Aigle",
            retired_at=dt.datetime(2024, 1, 1, tzinfo=dt.UTC),
            retired_reason="CLOSED",
            retired_note="lifts shut",
        )
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Aigle"}])

        out = StringIO()
        call_command(
            "import_resorts", "--file", sheet, "--commit", stdout=out, verbosity=2
        )

        assert "^ Aigle (restore)" in out.getvalue()
        resort.refresh_from_db()
        assert (resort.retired_at, resort.retired_reason, resort.retired_note) == (
            None,
            "",
            "",
        )

    def test_absent_row_is_reported_and_left_alone(self, tmp_path: Path) -> None:
        """A resort the sheet does not list is neither retired nor deleted."""
        kept = ResortFactory.create(name="Verbier")
        unlisted = ResortFactory.create(name="Made in chat")
        sheet = _sheet(tmp_path, [{"uuid": str(kept.uuid), "name": "Verbier"}])

        out = StringIO()
        call_command(
            "import_resorts", "--file", sheet, "--commit", stdout=out, verbosity=2
        )

        assert "1 not in the sheet (left alone)" in out.getvalue()
        assert "? Made in chat (not in sheet; left alone)" in out.getvalue()
        unlisted.refresh_from_db()
        assert not unlisted.is_retired

    def test_retired_row_missing_from_the_db_is_not_created(
        self, tmp_path: Path
    ) -> None:
        """A carried-forward marker row is a record, never a new resort."""
        MicroRegionFactory.create(region_id="CH-4115")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Aigle",
                    "region": "CH-4115",
                    "canton": "VD",
                    "status": "NOT_A_SKI_RESORT",
                }
            ],
        )
        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        assert not Resort.all_objects.exists()

    def test_omitting_retire_mode_leaves_retirement_alone(self, tmp_path: Path) -> None:
        """Without ``retire``, a status changes nothing."""
        resort = ResortFactory.create(name="Aigle")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Aigle", "status": "CLOSED"}],
        )
        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "add",
            "update",
            "--commit",
            verbosity=0,
        )

        resort.refresh_from_db()
        assert not resort.is_retired

    def test_delete_mode_is_refused(self, tmp_path: Path) -> None:
        """The old mode name is refused, naming its replacement."""
        sheet = _sheet(tmp_path, [])

        with pytest.raises(CommandError, match="'delete' is now 'retire'"):
            call_command("import_resorts", "--file", sheet, "--mode", "delete")

    def test_unparseable_retired_at_is_an_error(self, tmp_path: Path) -> None:
        """A bad date, or one without a timezone, fails the whole sheet."""
        resort = ResortFactory.create(name="Aigle")
        for raw in ("last spring", "2025-04-30T00:00:00"):
            sheet = _sheet(
                tmp_path,
                [
                    {
                        "uuid": str(resort.uuid),
                        "name": "Aigle",
                        "status": "CLOSED",
                        "retired_at": raw,
                    }
                ],
            )
            with pytest.raises(CommandError, match="could not be applied"):
                call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)
        resort.refresh_from_db()
        assert not resort.is_retired


@pytest.mark.django_db
class TestImportResortsBehaviour:
    """Cross-cutting behaviour: idempotency, mode parsing, failure handling."""

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """It reads the shipped sheet in seconds, so run_command may start it."""
        command = load_command_class("apps.regions", "import_resorts")
        assert getattr(command, "mcp_runnable") is True

    def test_rerun_is_a_noop(self, tmp_path: Path) -> None:
        """A second full run reports no changes — retirements stay retired."""
        kept = ResortFactory.create(name="Verbier", operator_name="")
        retired = ResortFactory.create(name="Aigle")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(kept.uuid),
                    "name": "Verbier",
                    "operator_name": "Téléverbier",
                },
                {
                    "uuid": str(retired.uuid),
                    "name": "Aigle",
                    "status": "NOT_A_SKI_RESORT",
                    "notes": "valley town",
                },
            ],
        )
        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        out = StringIO()
        call_command("import_resorts", "--file", sheet, "--commit", stdout=out)

        assert "No changes" in out.getvalue()
        assert Resort.objects.count() == 1
        assert Resort.all_objects.count() == 2

    def test_mode_is_case_insensitive(self, tmp_path: Path) -> None:
        """``--mode UPDATE`` resolves like ``update``."""
        resort = ResortFactory.create(name="Verbier", operator_name="")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "operator_name": "Téléverbier",
                }
            ],
        )

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "UPDATE",
            "--commit",
            verbosity=0,
        )

        resort.refresh_from_db()
        assert resort.operator_name == "Téléverbier"

    def test_unknown_mode_raises(self, tmp_path: Path) -> None:
        """An unrecognised mode names the available ones."""
        sheet = _sheet(tmp_path, [])

        with pytest.raises(CommandError, match="unknown mode"):
            call_command("import_resorts", "--file", sheet, "--mode", "upsert")

    def test_invalid_value_is_an_error_and_writes_nothing(self, tmp_path: Path) -> None:
        """A value the model rejects fails the whole run rather than half-applying."""
        good = ResortFactory.create(name="Verbier", operator_name="")
        bad = ResortFactory.create(name="Zermatt")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(good.uuid),
                    "name": "Verbier",
                    "operator_name": "Téléverbier",
                },
                # Season dates are validated as month-day.
                {
                    "uuid": str(bad.uuid),
                    "name": "Zermatt",
                    "typical_season_open": "99-99",
                },
            ],
        )

        with pytest.raises(CommandError, match="1 sheet row"):
            call_command("import_resorts", "--file", sheet, "--commit")

        good.refresh_from_db()
        assert good.operator_name == ""

    def test_non_numeric_cell_is_an_error(self, tmp_path: Path) -> None:
        """A non-numeric elevation is reported, not raised as a traceback."""
        resort = ResortFactory.create(name="Verbier")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Verbier", "top_elevation_m": "high"}],
        )

        with pytest.raises(CommandError, match="1 sheet row"):
            call_command("import_resorts", "--file", sheet, "--commit")

    def test_export_without_optional_columns_still_loads(self, tmp_path: Path) -> None:
        """A narrow export missing optional columns is read, not rejected."""
        resort = ResortFactory.create(name="Verbier", operator_name="Old")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Verbier", "notes": "kept"}],
            columns=["uuid", "name", "status", "notes"],
        )

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "update",
            "--commit",
            verbosity=0,
        )

        resort.refresh_from_db()
        assert resort.operator_name == ""
        assert resort.notes == "kept"

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        """An unreadable sheet path raises CommandError."""
        with pytest.raises(CommandError, match="Failed to read"):
            call_command("import_resorts", "--file", str(tmp_path / "nope.tsv"))

    def test_missing_required_column_raises(self, tmp_path: Path) -> None:
        """A sheet lacking a required column raises rather than silently skipping."""
        path = tmp_path / "resorts.tsv"
        path.write_text("uuid\tname\nabc\tVerbier\n", encoding="utf-8")

        with pytest.raises(CommandError, match="missing required column"):
            call_command("import_resorts", "--file", str(path))


@pytest.mark.django_db
class TestImportResortsAgainstCommittedSheet:
    """The vendored sheet must stay in sync with the committed seed fixture."""

    def test_committed_sheet_is_a_noop_against_the_seed_fixture(self) -> None:
        """A freshly seeded DB is already in the sheet's steady state."""
        # SNOW-1510: the sheet lists resorts in Austria, France and Italy too.
        for fixture in ("eaws_CH", "eaws_AT", "eaws_FR", "eaws_IT"):
            call_command("loaddata", fixture, verbosity=0)
        call_command("import_resorts", commit=True, verbosity=0)

        out = StringIO()
        call_command("import_resorts", stdout=out)

        # The fixture is dumped from a database the sheet has been applied
        # to, so a full reconciliation finds nothing to do.
        assert "No changes" in out.getvalue()


@pytest.mark.django_db
class TestImportResortsCoordinates:
    """The ``latitude``/``longitude`` columns, read only on create (SNOW-544)."""

    def test_creation_stores_the_pin_and_flags_it_for_review(
        self,
        tmp_path: Path,
    ) -> None:
        """A sheet-supplied pin is stamped ``import``, never ``manual``."""
        MicroRegionFactory.create(region_id="CH-4115")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                    "latitude": "46.68",
                    "longitude": "8.777",
                }
            ],
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        resort = Resort.objects.get(uuid=new_uuid)
        assert (resort.latitude, resort.longitude) == (46.68, 8.777)
        # SNOW-1144: the pin is a Location, set through set_resort_pin.
        assert resort.location is not None
        assert (resort.location.latitude, resort.location.longitude) == (
            46.68,
            8.777,
        )
        # ``MANUAL`` would claim an operator placed this pin on a map.
        assert resort.geocode_source == Resort.GeocodeSource.IMPORT
        assert resort.geocode_confidence is None
        assert resort.needs_review is True
        assert resort.geocoded_at is not None

    def test_creation_without_coordinates_still_works(self, tmp_path: Path) -> None:
        """The pair stays optional — a row without one creates an unpinned row."""
        MicroRegionFactory.create(region_id="CH-4115")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                }
            ],
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        resort = Resort.objects.get(uuid=new_uuid)
        assert resort.latitude is None
        assert resort.longitude is None
        assert resort.location is None
        assert resort.geocode_source == ""
        assert resort.needs_review is False

    def test_an_existing_pin_is_never_overwritten(self, tmp_path: Path) -> None:
        """The regression this carve-out exists to prevent (SNOW-544).

        Coordinates are read on create only. Were they read on update too,
        every re-run would drag a resort that had been re-pinned in the map
        editor back to whatever the sheet said, silently undoing the
        curation the panel exists to capture.
        """
        resort = ResortFactory.create(
            name="Verbier",
            latitude=46.0955,
            longitude=7.2203,
            geocode_source=Resort.GeocodeSource.MANUAL,
            geocode_confidence=1.0,
            needs_review=False,
        )
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "latitude": "47.0",
                    "longitude": "9.0",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", verbosity=0)

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.0955, 7.2203)
        assert resort.geocode_source == Resort.GeocodeSource.MANUAL
        assert resort.geocode_confidence == 1.0
        assert resort.needs_review is False

    @pytest.mark.parametrize(
        ("latitude", "longitude"),
        [("46.68", ""), ("", "8.777")],
        ids=["longitude-missing", "latitude-missing"],
    )
    def test_half_a_pair_is_an_error_and_writes_nothing(
        self,
        tmp_path: Path,
        latitude: str,
        longitude: str,
    ) -> None:
        """One axis is not a location — it would save as no location at all."""
        MicroRegionFactory.create(region_id="CH-4115")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                    "latitude": latitude,
                    "longitude": longitude,
                }
            ],
        )

        with pytest.raises(CommandError, match="1 sheet row"):
            call_command("import_resorts", "--file", sheet, "--mode", "add", "--commit")

        assert Resort.objects.count() == 0

    def test_non_numeric_coordinate_is_an_error(self, tmp_path: Path) -> None:
        """A junk coordinate cell fails the row rather than saving a null pin."""
        MicroRegionFactory.create(region_id="CH-4115")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(uuid_module.uuid4()),
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                    "latitude": "not-a-number",
                    "longitude": "8.777",
                }
            ],
        )

        with pytest.raises(CommandError, match="1 sheet row"):
            call_command("import_resorts", "--file", sheet, "--mode", "add", "--commit")

        assert Resort.objects.count() == 0

    def test_export_without_the_columns_still_loads(self, tmp_path: Path) -> None:
        """An export predating the columns imports unchanged."""
        MicroRegionFactory.create(region_id="CH-4115")
        new_uuid = str(uuid_module.uuid4())
        columns = [
            column for column in COLUMNS if column not in {"latitude", "longitude"}
        ]
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Brand new resort",
                    "region": "CH-4115",
                    "canton": "VS",
                }
            ],
            columns=columns,
        )

        call_command(
            "import_resorts", "--file", sheet, "--mode", "add", "--commit", verbosity=0
        )

        assert Resort.objects.get(uuid=new_uuid).latitude is None


@pytest.mark.django_db
class TestImportResortsKind:
    """The ``kind`` column and what it changes about deletion (SNOW-544)."""

    def test_kind_round_trips_from_the_sheet(self, tmp_path: Path) -> None:
        """A TOURING_TERRAIN cell reaches the model."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        resort = ResortFactory.create(name="Grimsel", region=region)
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Grimsel", "kind": "TOURING_TERRAIN"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.kind == Resort.Kind.TOURING_TERRAIN

    def test_blank_kind_means_resort(self, tmp_path: Path) -> None:
        """The column is optional — a sheet that omits it still imports."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        resort = ResortFactory.create(
            name="Verbier", region=region, kind=Resort.Kind.TOURING_TERRAIN
        )
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier"}])

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.kind == Resort.Kind.RESORT

    def test_unknown_kind_is_an_error_and_writes_nothing(self, tmp_path: Path) -> None:
        """A typo must not silently resolve to RESORT.

        Falling back would put lift-less terrain back on the map as a
        resort pin — the exact failure the column exists to prevent.
        """
        region = MicroRegionFactory.create(region_id="CH-4115")
        resort = ResortFactory.create(name="Grimsel", region=region)
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Grimsel", "kind": "TOURING"}],
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts", "--file", sheet, "--commit", "--mode", "update"
            )

        resort.refresh_from_db()
        assert resort.kind == Resort.Kind.RESORT

    def test_touring_terrain_survives_a_retire_run(self, tmp_path: Path) -> None:
        """A TOURING_TERRAIN row with a blank status is live, and stays so."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        touring = ResortFactory.create(
            name="Grimsel", region=region, kind=Resort.Kind.TOURING_TERRAIN
        )
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(touring.uuid), "name": "Grimsel", "kind": "TOURING_TERRAIN"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "retire")

        assert Resort.objects.filter(pk=touring.pk).exists()

    def test_marked_row_is_retired_whatever_its_kind(self, tmp_path: Path) -> None:
        """``kind`` does not weaken the status — the same rule for both kinds."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        marked = ResortFactory.create(name="Aigle", region=region)
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(marked.uuid),
                    "name": "Aigle",
                    "kind": "TOURING_TERRAIN",
                    "status": "NOT_A_SKI_RESORT",
                    "notes": "valley town",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "retire")

        assert not Resort.objects.filter(pk=marked.pk).exists()
        assert Resort.all_objects.get(pk=marked.pk).is_retired


@pytest.mark.django_db
class TestImportResortsWhyItMatters:
    """The ``why_it_matters`` column (SNOW-542).

    It is an ordinary editorial text column, so it inherits the sheet's
    authoritative-blank behaviour: clearing the cell clears the field. That
    matters more here than for the numeric columns, because the field fills
    up over time and a curator retracting a line must be able to.
    """

    def test_round_trips_from_the_sheet(self, tmp_path: Path) -> None:
        """A curated line reaches the model."""
        resort = ResortFactory.create(name="Tschiertschen")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Tschiertschen",
                    "why_it_matters": (
                        "Nationally known freeride destination. Four lifts, "
                        "disproportionate avalanche relevance."
                    ),
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.why_it_matters.startswith("Nationally known freeride")

    def test_blank_cell_clears_the_line(self, tmp_path: Path) -> None:
        """A blank cell retracts a line rather than leaving the old one."""
        resort = ResortFactory.create(name="Verbier", why_it_matters="Old copy.")
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier"}])

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.why_it_matters == ""

    def test_over_length_line_is_an_error_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """255 chars is the register: a paragraph no popup can render is rejected."""
        resort = ResortFactory.create(name="Verbier", why_it_matters="Short.")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "why_it_matters": "x" * 256,
                }
            ],
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts", "--file", sheet, "--commit", "--mode", "update"
            )

        resort.refresh_from_db()
        assert resort.why_it_matters == "Short."


@pytest.mark.django_db
class TestImportResortsTier:
    """The ``tier`` column (SNOW-543).

    Tier is stored and curated rather than derived: the review's finding is
    that scale is the wrong axis, and no formula promotes a small high area
    like Avers or Bivio above a large low resort. The sheet is therefore
    the source of truth, and the importer's job is to carry it faithfully.
    """

    def test_round_trips_from_the_sheet(self, tmp_path: Path) -> None:
        """A CORE cell reaches the model."""
        resort = ResortFactory.create(name="Zermatt")
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Zermatt", "tier": "CORE"}]
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.tier == Resort.Tier.CORE

    def test_blank_tier_means_standard(self, tmp_path: Path) -> None:
        """The column is optional — an export predating it still imports."""
        resort = ResortFactory.create(name="Verbier", tier=Resort.Tier.CORE)
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier"}])

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.tier == Resort.Tier.STANDARD

    def test_unknown_tier_is_an_error_and_writes_nothing(self, tmp_path: Path) -> None:
        """A typo must not silently demote a Core resort to an ordinary pin."""
        resort = ResortFactory.create(name="Zermatt", tier=Resort.Tier.CORE)
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Zermatt", "tier": "MAJOR"}]
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts", "--file", sheet, "--commit", "--mode", "update"
            )

        resort.refresh_from_db()
        assert resort.tier == Resort.Tier.CORE

    def test_tier_is_case_insensitive(self, tmp_path: Path) -> None:
        """Sheet casing is the curator's business, not the importer's."""
        resort = ResortFactory.create(name="Avers")
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Avers", "tier": "core"}]
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.tier == Resort.Tier.CORE


@pytest.mark.django_db
class TestImportResortsPasses:
    """The ``passes`` column (SNOW-1083).

    Editorial like ``tier``: the sheet owns a resort's passes and every
    update carries them, so a resort leaving a pass is a one-cell edit. The
    cell names passes by slug; ``magic-pass`` is seeded by migration 0024.
    """

    def test_slug_links_the_pass(self, tmp_path: Path) -> None:
        """A ``magic-pass`` cell puts the resort on the Magic Pass."""
        resort = ResortFactory.create(name="Saas-Fee")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Saas-Fee", "passes": "magic-pass"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        assert list(resort.passes.values_list("slug", flat=True)) == ["magic-pass"]

    def test_several_passes_case_and_spacing_ignored(self, tmp_path: Path) -> None:
        """A comma list links each pass once, whatever its casing or spacing."""
        PassFactory.create(slug="ikon")
        resort = ResortFactory.create(name="Zermatt")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Zermatt",
                    "passes": " Magic-Pass , ikon,magic-pass",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        assert sorted(resort.passes.values_list("slug", flat=True)) == [
            "ikon",
            "magic-pass",
        ]

    def test_blank_takes_the_resort_off_every_pass(self, tmp_path: Path) -> None:
        """The column is optional — blank means on no pass."""
        resort = ResortFactory.create(name="Zermatt")
        resort.passes.add(PassFactory.create(slug="magic-pass"))
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Zermatt"}])

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--commit",
            "--mode",
            "update",
            verbosity=2,
            stdout=StringIO(),
        )

        assert not resort.passes.exists()

    def test_change_is_reported_in_the_diff(self, tmp_path: Path) -> None:
        """A dry run names the pass change, and writes nothing."""
        resort = ResortFactory.create(name="Leysin")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Leysin", "passes": "magic-pass"}],
        )
        out = StringIO()

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "update",
            verbosity=2,
            stdout=out,
        )

        assert "passes: '' -> 'magic-pass'" in out.getvalue()
        assert not resort.passes.exists()

    def test_unchanged_passes_are_not_an_update(self, tmp_path: Path) -> None:
        """A resort already on the named pass plans no change."""
        resort = ResortFactory.create(name="Leysin")
        resort.passes.add(PassFactory.create(slug="magic-pass"))
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Leysin",
                    "canton": resort.canton,
                    "passes": "magic-pass",
                }
            ],
        )
        out = StringIO()

        call_command("import_resorts", "--file", sheet, "--mode", "update", stdout=out)

        assert "No changes" in out.getvalue()

    def test_unknown_slug_is_an_error_and_writes_nothing(self, tmp_path: Path) -> None:
        """A typo must not silently take a resort off its pass."""
        resort = ResortFactory.create(name="Leysin")
        resort.passes.add(PassFactory.create(slug="magic-pass"))
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Leysin", "passes": "magicpass"}],
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts",
                "--file",
                sheet,
                "--commit",
                "--mode",
                "update",
                stderr=StringIO(),
            )

        assert list(resort.passes.values_list("slug", flat=True)) == ["magic-pass"]

    def test_added_resort_carries_its_pass(self, tmp_path: Path) -> None:
        """A row created by ``add`` is linked at creation, not on a re-run."""
        MicroRegionFactory.create(region_id="CH-1222")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Eriz",
                    "region": "CH-1222",
                    "canton": "BE",
                    "passes": "magic-pass",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        resort = Resort.objects.get(uuid=new_uuid)
        assert list(resort.passes.values_list("slug", flat=True)) == ["magic-pass"]

    def test_passes_sheet_creates_a_pass_the_db_lacks(self, tmp_path: Path) -> None:
        """A pass listed in ``passes.tsv`` is created before the links are set."""
        resort = ResortFactory.create(name="Zermatt")
        passes = tmp_path / "passes.tsv"
        passes.write_text("slug\tname\twebsite\nikon\tIkon Pass\t\n", encoding="utf-8")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Zermatt", "passes": "ikon"}],
        )
        out = StringIO()

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--passes-file",
            passes,
            "--commit",
            "--mode",
            "update",
            verbosity=2,
            stdout=out,
        )

        assert "+ pass Ikon Pass (ikon)" in out.getvalue()
        assert Pass.objects.get(slug="ikon").name == "Ikon Pass"
        assert list(resort.passes.values_list("slug", flat=True)) == ["ikon"]

    def test_dry_run_creates_no_pass(self, tmp_path: Path) -> None:
        """Without ``--commit`` the pass is reported, not written."""
        passes = tmp_path / "passes.tsv"
        passes.write_text("slug\tname\nikon\tIkon Pass\n", encoding="utf-8")
        sheet = _sheet(tmp_path, [])
        out = StringIO()

        call_command(
            "import_resorts", "--file", sheet, "--passes-file", passes, stdout=out
        )

        assert "1 pass(es) to add." in out.getvalue()
        assert not Pass.objects.filter(slug="ikon").exists()

    def test_existing_pass_is_never_rewritten(self, tmp_path: Path) -> None:
        """A pass renamed in the admin keeps its name on the next import."""
        PassFactory.create(slug="ikon", name="Ikon (renamed)")
        passes = tmp_path / "passes.tsv"
        passes.write_text("slug\tname\nikon\tIkon Pass\n", encoding="utf-8")
        sheet = _sheet(tmp_path, [])

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--passes-file",
            passes,
            "--commit",
            stdout=StringIO(),
        )

        assert Pass.objects.get(slug="ikon").name == "Ikon (renamed)"

    def test_missing_passes_sheet_means_no_new_passes(self, tmp_path: Path) -> None:
        """No ``passes.tsv`` is not an error, but its slugs are then unknown."""
        resort = ResortFactory.create(name="Zermatt")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Zermatt", "passes": "magic-pass"}],
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts",
                "--file",
                sheet,
                "--passes-file",
                tmp_path / "absent.tsv",
                "--mode",
                "update",
                stderr=StringIO(),
            )

    def test_passes_sheet_without_a_name_column_is_refused(
        self, tmp_path: Path
    ) -> None:
        """``slug`` and ``name`` are required columns."""
        passes = tmp_path / "passes.tsv"
        passes.write_text("slug\nikon\n", encoding="utf-8")

        with pytest.raises(CommandError, match="name"):
            call_command(
                "import_resorts",
                "--file",
                _sheet(tmp_path, []),
                "--passes-file",
                passes,
            )

    def test_passes_sheet_row_without_a_name_is_an_error(self, tmp_path: Path) -> None:
        """A pass that fails validation stops the import, like a bad resort row."""
        passes = tmp_path / "passes.tsv"
        passes.write_text("slug\tname\nikon\t\n", encoding="utf-8")

        with pytest.raises(CommandError):
            call_command(
                "import_resorts",
                "--file",
                _sheet(tmp_path, []),
                "--passes-file",
                passes,
                "--commit",
                stderr=StringIO(),
            )

        assert not Pass.objects.filter(slug="ikon").exists()

    def test_unreadable_passes_sheet_is_refused(self, tmp_path: Path) -> None:
        """A path that exists but cannot be read as a file fails loudly."""
        with pytest.raises(CommandError, match="Failed to read"):
            call_command(
                "import_resorts",
                "--file",
                _sheet(tmp_path, []),
                "--passes-file",
                tmp_path,
            )

    def test_unknown_slug_on_an_added_row_is_an_error(self, tmp_path: Path) -> None:
        """The add path rejects an unknown slug too, and creates nothing."""
        MicroRegionFactory.create(region_id="CH-1222")
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Eriz",
                    "region": "CH-1222",
                    "canton": "BE",
                    "passes": "nope",
                }
            ],
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts",
                "--file",
                sheet,
                "--commit",
                "--mode",
                "add",
                stderr=StringIO(),
            )

        assert not Resort.objects.filter(uuid=new_uuid).exists()


@pytest.mark.django_db
class TestImportResortsStatus:
    """The ``status`` column — the retirement marker's own home (SNOW-817).

    It used to be a prefix on the ``note`` column, so one cell carried both
    a curator's prose and a machine-read verdict, and no note could begin
    with those characters without deleting the resort.
    """

    def test_blank_status_means_live(self, tmp_path: Path) -> None:
        """The overwhelming majority of rows say nothing and are kept."""
        resort = ResortFactory.create(name="Verbier")
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier", "status": ""}]
        )

        call_command("import_resorts", "--file", sheet, "--commit")

        assert Resort.objects.filter(pk=resort.pk).exists()

    def test_status_is_case_insensitive(self, tmp_path: Path) -> None:
        """Sheet casing is the curator's business, not the importer's."""
        resort = ResortFactory.create(name="Brig")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Brig", "status": "not_a_ski_resort"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit")

        assert not Resort.objects.filter(pk=resort.pk).exists()

    def test_unknown_status_is_an_error_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """A typo must resolve to neither "live" nor "delete this resort"."""
        resort = ResortFactory.create(name="Verbier")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Verbier", "status": "RETIRED"}],
        )

        with pytest.raises(CommandError):
            call_command("import_resorts", "--file", sheet, "--commit")

        assert Resort.objects.filter(pk=resort.pk).exists()

    def test_notes_no_longer_carry_the_marker(self, tmp_path: Path) -> None:
        """A note may now say anything, including the marker's own words."""
        resort = ResortFactory.create(name="Verbier")
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "status": "",
                    "notes": "NOT_A_SKI_RESORT was considered and rejected",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.notes == "NOT_A_SKI_RESORT was considered and rejected"


@pytest.mark.django_db
class TestImportResortsProvenance:
    """Coordinate provenance carried by the sheet (SNOW-817).

    The sheet is a mirror of a real database now, so it can say that a pin
    was placed by an operator in the map editor and reviewed. Without these
    columns every import demoted 77 reviewed pins to IMPORT/needs_review.
    """

    def _row(self, **extra: str) -> dict[str, str]:
        """Build a creatable sheet row carrying a coordinate."""
        MicroRegionFactory.create(region_id="CH-4115")
        row = {
            "uuid": "33333333-3333-4333-8333-333333333333",
            "name": "Verbier",
            "region": "CH-4115",
            "canton": "VS",
            "latitude": "46.0956",
            "longitude": "7.2203",
        }
        row.update(extra)
        return row

    def test_sheet_provenance_is_carried_through(self, tmp_path: Path) -> None:
        """A MANUAL, reviewed pin stays MANUAL and reviewed."""
        sheet = _sheet(
            tmp_path,
            [
                self._row(
                    geocode_source="MANUAL",
                    geocode_confidence="1.0",
                    needs_review="false",
                )
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        resort = Resort.objects.get(name="Verbier")
        assert resort.geocode_source == Resort.GeocodeSource.MANUAL
        assert resort.geocode_confidence == 1.0
        assert resort.needs_review is False

    def test_silent_sheet_falls_back_to_import_and_review(self, tmp_path: Path) -> None:
        """A hand-typed coordinate is still flagged, as it always was."""
        sheet = _sheet(tmp_path, [self._row()])

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        resort = Resort.objects.get(name="Verbier")
        assert resort.geocode_source == Resort.GeocodeSource.IMPORT
        assert resort.needs_review is True

    def test_unknown_source_is_an_error_and_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """A typo must not land as a blank provenance nobody notices."""
        sheet = _sheet(tmp_path, [self._row(geocode_source="EYEBALLED")])

        with pytest.raises(CommandError):
            call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        assert not Resort.objects.filter(name="Verbier").exists()

    def test_non_numeric_confidence_is_an_error(self, tmp_path: Path) -> None:
        """A confidence cell that does not parse stops the import."""
        sheet = _sheet(
            tmp_path,
            [self._row(geocode_source="MANUAL", geocode_confidence="high")],
        )

        with pytest.raises(CommandError):
            call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        assert not Resort.objects.filter(name="Verbier").exists()

    def test_provenance_is_never_written_to_an_existing_row(
        self, tmp_path: Path
    ) -> None:
        """The database owns the pin — and its provenance — after creation."""
        resort = ResortFactory.create(
            name="Verbier",
            geocode_source=Resort.GeocodeSource.MANUAL,
            needs_review=False,
        )
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Verbier",
                    "geocode_source": "IMPORT",
                    "needs_review": "true",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.geocode_source == Resort.GeocodeSource.MANUAL
        assert resort.needs_review is False


@pytest.mark.django_db
class TestImportResortsCurated:
    """The ``curated`` column (SNOW-1510): blank or true curates, false lists."""

    def test_false_lists_the_resort(self, tmp_path: Path) -> None:
        """``false`` reaches the model as an uncurated resort."""
        resort = ResortFactory.create(name="Valloire")
        sheet = _sheet(
            tmp_path,
            [{"uuid": str(resort.uuid), "name": "Valloire", "curated": "false"}],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.curated is False

    @pytest.mark.parametrize("cell", ["", "true", "TRUE"])
    def test_blank_or_true_curates(self, tmp_path: Path, cell: str) -> None:
        """A blank cell is the default — curated — and so is ``true``."""
        resort = ResortFactory.create(name="Verbier", curated=False)
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier", "curated": cell}]
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "update")

        resort.refresh_from_db()
        assert resort.curated is True

    def test_unknown_value_is_an_error_and_writes_nothing(self, tmp_path: Path) -> None:
        """A typo must not start or stop a weather fetch unnoticed."""
        resort = ResortFactory.create(name="Verbier")
        sheet = _sheet(
            tmp_path, [{"uuid": str(resort.uuid), "name": "Verbier", "curated": "no"}]
        )

        with pytest.raises(CommandError):
            call_command(
                "import_resorts", "--file", sheet, "--commit", "--mode", "update"
            )

        resort.refresh_from_db()
        assert resort.curated is True

    def test_an_uncurated_import_row_is_created_for_review(
        self, tmp_path: Path
    ) -> None:
        """An IMPORT pin flagged for review, outside Switzerland, is listed."""
        region = non_swiss_micro_region(
            country="FR", major_prefix="FR-1", name_en="Savoie", region_id="FR-09"
        )
        new_uuid = str(uuid_module.uuid4())
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": new_uuid,
                    "name": "Valloire",
                    "region": "FR-09",
                    "canton": "",
                    "latitude": "45.1656",
                    "longitude": "6.4297",
                    "geocode_source": "IMPORT",
                    "needs_review": "true",
                    "curated": "false",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", "--mode", "add")

        resort = Resort.objects.get(uuid=new_uuid)
        assert resort.region == region
        assert resort.curated is False
        assert resort.geocode_source == Resort.GeocodeSource.IMPORT
        assert resort.needs_review is True
        assert resort.location is not None


@pytest.mark.django_db
class TestImportResortsPins:
    """``--mode pins`` — place and move pins to the sheet's (SNOW-1786)."""

    def test_places_a_missing_pin(self, tmp_path: Path) -> None:
        """A live resort with no pin gets the sheet's, through set_resort_pin."""
        resort = ResortFactory.create(name="Bergell", latitude=None, longitude=None)
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Bergell",
                    "latitude": "46.3911",
                    "longitude": "9.6659",
                    "geocode_source": "MANUAL",
                    "geocode_confidence": "1.0",
                    "needs_review": "false",
                }
            ],
        )

        out = StringIO()
        call_command(
            "import_resorts", "--file", sheet, "--mode", "pins", "--commit", stdout=out
        )

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.3911, 9.6659)
        assert resort.location is not None
        assert (resort.location.latitude, resort.location.longitude) == (
            46.3911,
            9.6659,
        )
        assert resort.geocode_source == Resort.GeocodeSource.MANUAL
        assert resort.geocode_confidence == 1.0
        assert resort.needs_review is False
        assert "1 pin(s) to place, 0 to move." in out.getvalue()
        assert "Bergell" in out.getvalue()

    def test_moves_a_pin_more_than_fifty_metres_off(self, tmp_path: Path) -> None:
        """A misplaced pin moves, and the resort's own Location moves with it."""
        resort = ResortFactory.create(
            name="Flumserberg", latitude=47.0920, longitude=9.2870
        )
        assert resort.location is not None
        location_pk = resort.location.pk
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Flumserberg",
                    "latitude": "47.0908",
                    "longitude": "9.2844",
                    "geocode_source": "MANUAL",
                }
            ],
        )

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "pins",
            "--commit",
            stdout=StringIO(),
        )

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (47.0908, 9.2844)
        # A move corrects the same row, so its weather history stays.
        assert resort.location is not None
        assert resort.location.pk == location_pk

    def test_clears_the_seeded_height_for_the_terrain_model(
        self, tmp_path: Path
    ) -> None:
        """A placed pin does not keep the domain's base height as its own."""
        resort = ResortFactory.create(
            name="Parsenn", latitude=None, longitude=None, base_elevation_m=810
        )
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Parsenn",
                    "latitude": "46.8188",
                    "longitude": "9.8212",
                }
            ],
        )

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "pins",
            "--commit",
            stdout=StringIO(),
        )

        resort.refresh_from_db()
        assert resort.location is not None
        # Left for fill_location_elevations, not 810 m from Küblis.
        assert resort.location.elevation_m is None

    def test_leaves_a_pin_within_fifty_metres_alone(self, tmp_path: Path) -> None:
        """Rounding from a sheet round trip is not a move."""
        resort = ResortFactory.create(
            name="Zermatt",
            latitude=46.0200,
            longitude=7.7490,
            geocode_source=Resort.GeocodeSource.IMPORT,
        )
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Zermatt",
                    "latitude": "46.0202",
                    "longitude": "7.7491",
                    "geocode_source": "MANUAL",
                }
            ],
        )

        out = StringIO()
        call_command(
            "import_resorts", "--file", sheet, "--mode", "pins", "--commit", stdout=out
        )

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.0200, 7.7490)
        assert resort.geocode_source == Resort.GeocodeSource.IMPORT

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        """Without --commit the pins are reported, not placed."""
        resort = ResortFactory.create(name="Avers", latitude=46.50, longitude=9.50)
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Avers",
                    "latitude": "46.453807",
                    "longitude": "9.548097",
                }
            ],
        )

        out = StringIO()
        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "pins",
            stdout=out,
            verbosity=2,
        )

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.50, 9.50)
        assert "0 pin(s) to place, 1 to move." in out.getvalue()
        assert "Avers" in out.getvalue()
        assert "Dry-run" in out.getvalue()

    def test_a_row_without_a_coordinate_never_clears_a_pin(
        self, tmp_path: Path
    ) -> None:
        """--mode pins places and moves; it never takes a pin away."""
        resort = ResortFactory.create(name="Arosa", latitude=46.78, longitude=9.68)
        sheet = _sheet(tmp_path, [{"uuid": str(resort.uuid), "name": "Arosa"}])

        call_command(
            "import_resorts",
            "--file",
            sheet,
            "--mode",
            "pins",
            "--commit",
            stdout=StringIO(),
        )

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.78, 9.68)

    def test_a_default_run_moves_no_pin(self, tmp_path: Path) -> None:
        """pins is never part of a bare run: SNOW-544's rule holds by default."""
        resort = ResortFactory.create(name="Gryon", latitude=46.27, longitude=7.06)
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Gryon",
                    "latitude": "46.2839",
                    "longitude": "7.0776",
                }
            ],
        )

        call_command("import_resorts", "--file", sheet, "--commit", stdout=StringIO())

        resort.refresh_from_db()
        assert (resort.latitude, resort.longitude) == (46.27, 7.06)

    def test_tallies_pins_set_and_moved_zeros_included(self, tmp_path: Path) -> None:
        """The register records what the run placed and moved."""
        resort = ResortFactory.create(name="Hochwang", latitude=None, longitude=None)
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Hochwang",
                    "latitude": "46.849751",
                    "longitude": "9.6493",
                }
            ],
        )
        command = ImportResortsCommand()

        call_command(
            command, "--file", sheet, "--mode", "pins", "--commit", stdout=StringIO()
        )

        assert command.counts["pins_set"] == 1
        assert command.counts["pins_moved"] == 0

    def test_the_region_follows_a_pin_into_another_polygon(
        self, tmp_path: Path
    ) -> None:
        """A pin placed inside another region re-keys the resort to it."""
        square = {
            "type": "Polygon",
            "coordinates": [
                [[9.2, 46.8], [9.3, 46.8], [9.3, 46.9], [9.2, 46.9], [9.2, 46.8]]
            ],
        }
        right = MicroRegionFactory.create(region_id="CH-5124", boundary=square)
        resort = ResortFactory.create(name="Falera", latitude=None, longitude=None)
        assert resort.region_id != right.pk
        sheet = _sheet(
            tmp_path,
            [
                {
                    "uuid": str(resort.uuid),
                    "name": "Falera",
                    "latitude": "46.801216",
                    "longitude": "9.229998",
                }
            ],
        )

        out = StringIO()
        call_command(
            "import_resorts", "--file", sheet, "--mode", "pins", "--commit", stdout=out
        )

        resort.refresh_from_db()
        assert resort.region_id == right.pk
        assert "now in CH-5124" in out.getvalue()
