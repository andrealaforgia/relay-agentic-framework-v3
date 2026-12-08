"""An applied migration is history. Editing one must be noticed, not silently skipped."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg_pool import AsyncConnectionPool

from relay.persistence.database import MigrationDrift, migrate


async def test_migrating_twice_applies_nothing_new(database: AsyncConnectionPool) -> None:
    assert await migrate(database) == []


async def test_an_applied_migration_whose_content_changed_is_an_error(
    database: AsyncConnectionPool,
) -> None:
    async with database.connection() as connection:
        await connection.execute(
            "UPDATE schema_migrations SET checksum = 'what-was-really-applied' "
            "WHERE version = '0001_foundation.sql'"
        )

    with pytest.raises(MigrationDrift, match="0001_foundation.sql"):
        await migrate(database)


async def test_an_applied_migration_missing_from_this_build_is_an_error(
    database: AsyncConnectionPool,
) -> None:
    async with database.connection() as connection:
        await connection.execute(
            "INSERT INTO schema_migrations (version, checksum) VALUES ('0000_gone.sql', 'x')"
        )

    with pytest.raises(MigrationDrift, match="0000_gone.sql"):
        await migrate(database)


# Every migration that has been pushed, by content. A build that has been pushed may have
# been run, and an installation made by it records these and refuses a build in which
# any of them reads differently. What comes after is a new migration, never an addition
# to one of these: a migration is added to this list in the commit that first pushes it.
SHIPPED = {
    "0001_foundation.sql": "09329c490ba244d5c797870679eaecbb8fd06c768614465f678c5968f1c5f3cf",
    "0002_executions.sql": "5eee91cb96afffead89a524e2a37b1a1a43045ad347bcaadc56fed424823ff1f",
    "0003_green_pairing.sql": "47fa13a9345a3ea0017db8583b451f35e10e4b61a11abfe1a17f8ba47bc00081",
    "0004_red_cycles.sql": "24277d5d5e7d00ff1c8cef2cc60e589f8656966bfca0d4917e26f2516a4eaf97",
    "0005_reviews.sql": "69ec14ca49b3fd2bca07b797165611794a000b7ed1aa21a94cd821cef62173f6",
    "0006_integration.sql": "85f61828eb4ae19397aed3e694f442e5340395bd3fcd9f5edb88153de14d6a4e",
    "0007_stories.sql": "b22edfbd9d9976e49ae4fb76d9a28dc30052af9c350f5f4ecec0a5928e76c889",
    "0008_closure.sql": "05f786930308dd6372a4af7c8a0b46455373f72323e69834a4428fe895504b46",
    "0009_assignments.sql": "23c256bd6ad8c673055946ba79abff9584cc168441229c9660712a5562ac4c1e",
    "0010_decisions.sql": "a7f46928a9a48b82760beac92af6fe07ffeb312592eb9837844c5dab814465dc",
    "0011_basis.sql": "5a63fa898479e191cbdb8c4c554b779be6342bc9aa91db4b7c523c7a1fd0c7a3",
    "0012_roadmap_revisions.sql": "be4da5393835b9629e3b21b25712239c96453e74f7db8ad63967d8a746ad41d6",
    "0013_obligations.sql": "67e658cb0fb43eb26ec4a0c617a663cb49606b42411c7f77b71f93074a17f71d",
    "0014_completion.sql": "78daa16d7862c9f07e6e637c3c1a67edfdd8a30ac5c09eb101e889bcce30d834",
    "0015_invocations.sql": "34cf81d4ffef9ced6a9bb51948f0c5d621564951b76a77f214e6a5c247654721",
    "0016_installation.sql": "11e9895fb1d31021ff63c82f5b413fa98264d5eba2f1b3aff9c2191409a0c389",
    "0017_enrolment.sql": "b69abf31a36f0792569da7ff3c0e6f2490b29076479e792c2a708221c6f75231",
    "0018_prepared.sql": "c45e8b0533564ba622bc13245be79bc42d0944b4af4194e495a2870679c8c79b",
    "0019_confirmation.sql": "0d7c50dfe5e722383092875f82b0464d2d022fa15cea7b92c1f78dce7feb5ff5",
    "0020_held_since.sql": "b88fe7d42a6ec7dfac1d0dd063858be3aac271eae6f6805c9eb19a582ff30d4b",
    "0021_conversations.sql": "d89852099301e96df5af8a13b72f5a4a0e852e072c35cb4f390e701081723300",
    "0022_turn_deadlines.sql": "19a770f04366b31d24a8997169a8089eb5a8407b374fd2afd80baa11f867f735",
    "0023_turns_open_before_deadlines.sql": "6892ad233a4816997f50d8113e908153d325f3bdf4e4de207ff346825cace4fc",
    "0024_every_turn_has_a_deadline.sql": "35464ce37865c677df0093e2a4c5516ef1aae53200a3e93d948d428acee22021",
    "0025_exchanges.sql": "33d674be74d2f2d4f2ec38b8153780c429aa0d8936d09f41f18f5081c3d7a01d",
    "0026_exchanges_retired.sql": "4f733bbbad82ae6b2ed7c71fda02aab83d2f8abd4bb8beb7136dd82b44b87c64",
    "0027_exchanges_of_cancelled_features.sql": "e3bf01fa978bf959b32898f048837dba40c1d9cee8e193c42d64f134d6c0b505",
    "0028_gates_of_cancelled_features.sql": "9303e7e4b28292cab4f64014c15409fb1a026b477383e9b5dac132d613f4a150",
    "0029_counterpart_work.sql": "4d3e6f9e310647259627c4dbd09ef02501f2b28e90c114fa34174a9b1a2ef747",
    "0030_workers_serving.sql": "01736a5a6423a0a19fde28cfcc06f72cef7e44c136a9084dab366288d0df35fb",
    "0031_counterpart_unable_by_worker.sql": "21546d22b00cdc1160fda320d0bd66bc9c56188026eb36fcc5ea6a2c255bac3d",
    "0032_exchange_effort.sql": "1677a98ed3bfdfb040c65ed5e6aeb45433a03c5b7c2e26f640363063824436c8",
    "0033_exchange_waiting.sql": "d79b68420776f90fd02905f3f37e2967f2c00c32b0d29f29a0a910a76458c163",
    "0034_waiting_reasons_of_earlier_waits.sql": "8d466185d30d7cff04d1579581267df36c9f2c59f813e4155350f486c8510556",
    "0035_set_aside_and_repairs.sql": "2eb4117c0ba12d11ac0c1a75190b123b437abf3f4a15cf3b322de6938ef03cce",
    "0036_requests_closed_in.sql": "1dfa2d3a0a17f60a4fdf6c79304ba4c4f0a8b454d50f06cf9f6716e774bf0efe",
    "0037_dead_letters.sql": "72697906d32104c2a6237134a2bb74f55f84750e96137ba3324eabc0fa43ceee",
    "0038_handling_attempts.sql": "eedeef3ae15582a9ea498d9434fb9a43b8925a23e265a003a24fdc410c7209b1",
    "0039_calls_that_give_nothing.sql": "192e2d371ae9d35f01e0f76bb111276b5cd1d3f0cd1ea2e743516861a5577a5a",
    "0040_retries_and_limits.sql": "1b9bf1038a6a00b6e9989b584bbb6539af8aeb3d18dcf6be6d6ecf0f5ea54607",
    "0041_outstanding_retries.sql": "aaf2a6f8708653432dff03d6453e0cac1599a992eea7e7c2bf593eedfb9133b0",
    "0042_outages_caps_and_hosts.sql": "cfa2ee14853898e53809bc5bb3d82dd18bdeb6f2619ec2680bb08e24c18f9916",
    "0043_faults_by_runtime.sql": "58d3ee19c44d034ee7625221342a827f08d22270ecf4eee5bba917a12711d07e",
    "0044_faults_per_project_and_profile.sql": "06ee014e044965aa762fa0d539e645004fcb04e0c17906e309aba39132168df3",
    "0045_fault_reviews.sql": "2b41c0cf2dab17e9db6d6758d80dd673ec9d3eeda521ca996b6c836e75ee74a7",
    "0046_worker_detection.sql": "ae9e1fc3c192a14e6e67cb30bc2f6de3c5dd6a7ceb886ec7d8d9080772f9ff84",
    "0047_leader_session.sql": "e1a2464b529c7c7e6115481483bcd93b1825148a251605e7a5d30b3a74d4d9d8",
    "0048_budgets.sql": "355ed6dbb9b4a75bf3f3caaafc00af6e95db4d6390669f1846418e978b9ff9b4",
    "0049_budget_counters.sql": "a12b7aaaa6e1c4570a1bf6020d772a26abe785e02870290db2c065205a7271b6",
    "0050_autonomy.sql": "887c370ccea95ec1476970c7e6613eb3cc201c0d0c08f27d94c706416ef25c6c",
    "0051_autonomy_failures.sql": "057c7a1461081006a2f71a88c78ffd77321ffa6ce3f7ae39801da991a0fddb71",
    "0052_policies_of_cancelled_features.sql": "b043e0973051700ec64d4cbbbc3bd7f37b7cbf75b50109f00c5bd9aaad481f32",
    "0053_capture_sessions.sql": "4abb91c1a43f44d8823d2b7e3f6cd07a721457fe64dc27dbd260c1f38567e315",
    "0054_ingestion.sql": "a251279583a1bfa20aea92e91888cd85fde5016a7732ddd716ba3d269f1ce1ee",
    "0055_ingest_claims.sql": "e5a6c490aaeaaab4c224a93330109f48b925fdc052c3bcec9e7b4152b792fafa",
    "0056_ingest_approvals.sql": "8f636575418c7aaa98539f944bac72781d10e84fa9d8204b6fe5535a46c1761e",
    "0057_ingest_calls.sql": "8b5704474f2acfe864aa996a5ba755b2a24ce4f6d00df46af5ab30a6f809e861",
    "0058_ingest_claim_basis.sql": "da8fe0094016eaf5864abb53f0229c14728f6f8127200381f3d04cdb86572fd2",
    "0059_ingest_call_launch.sql": "cec9c40aa0df85ee46e17336401d3f3546a92edd23125aba56bad0b647001149",
    "0060_ingest_call_launched.sql": "1d344c06b6b99ad6e93d7f85a064f3e6c702b21ba35cb146245c313914ad31e7",
    "0061_ingest_call_provider_end.sql": "d8454d6c9e1463dc4ac08e00f6e800dcb9bb34a1fd75d6e123ba2fd3e5b86c6f",
    "0062_ingest_behaviours.sql": "b723a7ed8a7d53109e805f4de3ce9ecbea067b3fc7f17884c5e8df09111c9202",
    "0063_ingest_claims_rendered_anew.sql": "498066b7be78a0536da36eaee7c7d76999e9b114e46676d359ec4d1c97cb20cc",
    "0064_ingest_verification.sql": "1cbf34c40e46ee0545a1f2f6931dc4dc3a55cde3f335914bcc000f3ae038ebdb",
    "0065_ingest_questions.sql": "7ec457f26765202929dfaca5117d9a329f74021509d260a94ef5c2912fc20920",
    "0066_ingest_reviews.sql": "57d429aae9df33f052adaef927bd09e333bd038cf6e371eb8fc6936550ab8861",
    "0067_ingest_theory.sql": "7b266c628d7f11fe46381934e0816fafc1ceaac39b82175ca40e7c1a31b66235",
    "0068_ingest_understanding.sql": "59b23f21e4ee4c1708714bd8c5df322ece4ee252eb5d79283d4749f85ff2f994",
    "0069_prepared_drew_on.sql": "cfc5ec05d66d0029c613d1e8666eeeb51822944418da6b230d9f830a828ef3b3",
    "0070_ingest_refresh.sql": "150981488d35a412fb63bc17df3f99adf17e96f5b7a5588264136b08991b536b",
    "0071_ingest_refresh_plan.sql": "3b061d7ee792d4947e2d694c3ac9bc235bf10aa9fc552af5d29b1955dd128f72",
    "0072_ingest_resolutions.sql": "12b9f31d7428597da41ad44508f2ff32f1d21cc81d1a13a083ec05b8df266d78",
    "0073_ingest_observation.sql": "824f1dbd35e89b15b62b326bce1362bc4d8dfe6207abf576839daa5224f49681",
    "0074_ingest_refresh_as_built.sql": "212039154743daf10d668057df69472f2ae48f22d2b43931f13fa6a0cf7ccf0c",
    "0075_ingest_evidence_history.sql": "81ec0e4ba7970c329a02b444eb6988b1cde5426fede581f9ccfee0e126ecef1f",
    "0076_ingest_response_revisions.sql": "dee0c6c55b8db2bba84a0531280cbc312b5e508d54fef6240077b77ffcbc2e85",
    "0077_ingest_challenges.sql": "f6e32b544bf19d5180171f90b86966a530ec5eb793a9be91aac3eecdcce2199d",
    "0078_ingest_explain.sql": "f09d472066fb8dd82d9fd4b2e1b93ac7cd807bf30bb5ea15bce9c85389e31095",
    "0079_ingest_explain_admission.sql": "c5407ccfe3476e44b8af15f7b3eaa84d618ebe41873014eef4d275560feb2f92",
    "0080_ingest_operations.sql": "b54beb927a826583f1c649fe2bbb32013f647e120c8e9103531fcbe8370390ca",
    "0081_ingest_verification_deadlines.sql": "5495360983689633f418fa2ca3c886d82514687cb3b384ad96d753a35c658b80",
    "0082_ingest_requests.sql": "858c194c8424dbe5eed79275393ca3915159519df033e879e65ec1c99ff08896",
    "0083_ingest_requests_held.sql": "b96d69a4a54b7c1d62ae0137b02aca72e07276ab33256f556bfc21b6413f256a",
    "0084_ingest_upgrade_repaired.sql": "01753c0bbcdd779385a0604644137c77b2c0f0ff71abc37e22af295ea9b37803",
}


# What a build pushed before step 2's second round of fixes had: the installation such a
# build made is the one the upgrade tests start from.
BEFORE_0019 = {name for name in SHIPPED if name < "0019"}


def test_the_migrations_a_shipped_build_applied_read_as_they_did_then() -> None:
    """3C-S1B-1.4."""
    import hashlib
    from importlib import resources

    migrations = resources.files("relay.persistence") / "migrations"
    now = {
        script.name: hashlib.sha256(script.read_bytes()).hexdigest()
        for script in migrations.iterdir()
        if script.name.endswith(".sql")
    }

    # Every migration there is, and none left out: one that is not in the list fails
    # this until it is added, which is done in the commit that first pushes it; and
    # from then on a change to it fails this for good.
    assert now == SHIPPED


async def test_an_installation_made_by_the_last_build_keeps_what_it_is_across_the_upgrade(
    namespace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3C-S1B-1.4: a database `relay up` of step 1a made opens under this build, which
    applies what is new and nothing else: the installation's identity, its term and its
    projects are as they were."""
    from importlib import resources

    from relay.persistence import database as database_module
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    real = resources.files("relay.persistence") / "migrations"
    as_shipped = tmp_path / "persistence" / "migrations"
    as_shipped.mkdir(parents=True)
    for script in real.iterdir():
        if script.name in BEFORE_0019:
            (as_shipped / script.name).write_bytes(script.read_bytes())

    class TheLastBuild:
        @staticmethod
        def files(_: str) -> Path:
            return tmp_path / "persistence"

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with open_pool(DATABASE_URL, schema=namespace) as pool:
            with monkeypatch.context() as then:
                then.setattr(database_module, "resources", TheLastBuild)
                assert sorted(await migrate(pool)) == sorted(BEFORE_0019)

            async with pool.connection() as connection:
                # A control plane of the last build has led it: as that build left it, a
                # term opened. Today's `Leadership.take` writes what that schema has not.
                await connection.execute("UPDATE installation SET term = term + 1")
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO projects (project_id, repository, trunk) VALUES ('vat', 'r', 'main')"
                )
                # What the last build left of the Product Owner's work: a passphrase, an
                # action prepared and not yet confirmed, and a decision with its receipt.
                await connection.execute("UPDATE installation SET passphrase = 'scrypt$kept'")
                await connection.execute(
                    "INSERT INTO prepared_actions (code, project_id, verb, target, why, shown, "
                    "basis, expires_at) VALUES ('c0de0001', 'vat', 'approve', 'a-gate', "
                    "'it looks right', 'shown', 'sha256:b', now() + interval '1 hour')"
                )
                await connection.execute(
                    "INSERT INTO human_actions (principal, request_id, target, action, payload, "
                    "digest, disposition, outcome) VALUES ('product-owner', 'r-1', 'vat', "
                    "'start', '{\"problem\": \"p\"}', 'd', 'effective', 'started F1')"
                )
                # As step 1a's processes had it: a statement, and nothing of who or when.
                await connection.execute(
                    "UPDATE installation SET policy = jsonb_build_object('statement', "
                    "'none applies, said in 1a'::text)"
                )
                before = await (
                    await connection.execute("SELECT installation_id, term FROM installation")
                ).fetchone()

            applied = await migrate(pool)

            assert applied and all(name not in BEFORE_0019 for name in applied)
            async with pool.connection() as connection:
                after = await (
                    await connection.execute("SELECT installation_id, term FROM installation")
                ).fetchone()
                projects = await (
                    await connection.execute("SELECT project_id FROM projects")
                ).fetchall()
                await connection.execute(
                    "SELECT count(*) FROM boundary_requests"
                )  # and what is new is there
            assert after == before and before is not None and before["term"] == 1
            assert [each["project_id"] for each in projects] == ["vat"]
            # 3C-S2-2.1: what the last build left is there and can be used by this one.
            from relay.application import prepared
            from relay.cli.deciding import receipt_on_record

            kept = await prepared.find(pool, "c0de0001")
            assert kept is not None and (kept.consumed_by, kept.expired, kept.ended) == (
                None,
                False,
                None,
            )
            receipt = await receipt_on_record(pool, "r-1", "vat", "start", "", "p", None)
            assert receipt is not None and receipt.outcome == "started F1"
            async with pool.connection() as connection:
                which = await (
                    await connection.execute("SELECT passphrase_revision FROM installation")
                ).fetchone()
            assert which is not None and which["passphrase_revision"] == 1
            # 3C-S1B-2.8: the statement is kept and can be read, and what was never
            # kept of it is said to be unknown, not made up and not a crash.
            from relay.application import authority

            carried = await authority.policy_of(pool)
            assert carried is not None
            assert (carried.statement, carried.revision, carried.stated_by, carried.stated_at) == (
                "none applies, said in 1a",
                0,
                "",
                None,
            )
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


async def test_two_commands_setting_up_one_empty_database_at_once_both_succeed(
    namespace: str,
) -> None:
    """3C-S1B-3.5: nothing has been made in it, not even the table that records what has
    been. The first migration is one at a time from before its first statement."""
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with (
            open_pool(DATABASE_URL, schema=namespace) as one,
            open_pool(DATABASE_URL, schema=namespace) as other,
        ):
            applied = await asyncio.gather(*(migrate(each) for each in (one, other, one, other)))

            assert sorted(len(each) for each in applied)[:3] == [0, 0, 0]
            assert max(len(each) for each in applied) == len(SHIPPED)
            async with one.connection() as connection:
                installations = await (
                    await connection.execute("SELECT count(*) AS n FROM installation")
                ).fetchone()
            assert installations is not None and installations["n"] == 1
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


@pytest.mark.parametrize("as_pushed_in", ["ba8611d", "5f6da3d"])
async def test_an_installation_opened_by_either_build_that_was_pushed_with_0018_upgrades(
    namespace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, as_pushed_in: str
) -> None:
    """3C-S2-3.1: `0018` was pushed in two forms. One build had it as it is now. The build
    after had it with the three additions that are now `0019`, and an installation that
    build opened has those columns already, perhaps with something in them. Both are
    brought to this build, and what the second had recorded in those columns is kept."""
    from importlib import resources

    from relay.persistence import database as database_module
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    real = resources.files("relay.persistence") / "migrations"
    then = tmp_path / "persistence" / "migrations"
    then.mkdir(parents=True)
    for script in real.iterdir():
        if script.name.endswith(".sql") and script.name < "0019":
            (then / script.name).write_bytes(script.read_bytes())
    if as_pushed_in == "5f6da3d":
        fixture = Path(__file__).resolve().parent.parent / "fixtures" / "migrations"
        (then / "0018_prepared.sql").write_bytes(
            (fixture / "0018_prepared.as_pushed_in_5f6da3d.sql").read_bytes()
        )

    class ThatBuild:
        @staticmethod
        def files(_: str) -> Path:
            return tmp_path / "persistence"

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with open_pool(DATABASE_URL, schema=namespace) as pool:
            with monkeypatch.context() as that:
                that.setattr(database_module, "resources", ThatBuild)
                await migrate(pool)
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO projects (project_id, repository, trunk) VALUES ('vat', 'r', 'main')"
                )
                await connection.execute(
                    "INSERT INTO prepared_actions (code, project_id, verb, target, why, shown, "
                    "basis, expires_at) VALUES ('c0de0001', 'vat', 'approve', 'a-gate', 'why', "
                    "'shown', 'sha256:b', now() + interval '1 hour')"
                )
                if as_pushed_in == "5f6da3d":
                    # What only that build could have left: a code taken, a passphrase
                    # numbered, and a receipt saying how its decision was confirmed.
                    await connection.execute(
                        "UPDATE prepared_actions SET consumed_by = 'confirm:c0de0001'"
                    )
                    await connection.execute(
                        "UPDATE installation SET passphrase = 'scrypt$kept', passphrase_revision = 3"
                    )
                    await connection.execute(
                        "INSERT INTO human_actions (principal, request_id, target, action, "
                        "payload, digest, disposition, outcome, confirmed) VALUES "
                        "('product-owner', 'r-1', 'vat', 'start', '{}', 'd', 'effective', "
                        "'started F1', '{\"passphrase_revision\": 3}')"
                    )

            applied = await migrate(pool)
            assert await migrate(pool) == []  # and it is settled: nothing more to do

            async with pool.connection() as connection:
                recorded = await (
                    await connection.execute(
                        "SELECT version, checksum FROM schema_migrations WHERE version >= '0018'"
                    )
                ).fetchall()
                code = await (
                    await connection.execute("SELECT consumed_by FROM prepared_actions")
                ).fetchone()
                which = await (
                    await connection.execute("SELECT passphrase_revision FROM installation")
                ).fetchone()
                kept = await (
                    await connection.execute("SELECT confirmed FROM human_actions")
                ).fetchall()
            assert {each["version"]: each["checksum"] for each in recorded} == {
                name: SHIPPED[name] for name in SHIPPED if name >= "0018"
            }
            later = sorted(name for name in SHIPPED if name > "0019_confirmation.sql")
            assert code is not None and which is not None
            if as_pushed_in == "5f6da3d":
                # What 0019 adds was there: said to be applied, not run. Only what came
                # after it is run.
                assert sorted(applied) == later
                assert code["consumed_by"] == "confirm:c0de0001"
                assert which["passphrase_revision"] == 3
                assert [each["confirmed"] for each in kept] == [{"passphrase_revision": 3}]
            else:
                assert sorted(applied) == ["0019_confirmation.sql", *later]
                assert code["consumed_by"] is None and which["passphrase_revision"] == 0
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


async def test_a_turn_left_open_by_the_build_before_deadlines_is_recovered_after_upgrade(
    namespace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3C-S4-2.4: a session of the build that had `0021` and no deadlines was interrupted.
    After the upgrade its open turn has a deadline, from when it started, and is read as
    one nobody knows the end of; a turn that was settled keeps its charge untouched."""
    from importlib import resources

    from relay.application.conversations import give_up_on_turns_left_open
    from relay.application.usage import live_usage
    from relay.persistence import database as database_module
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    real = resources.files("relay.persistence") / "migrations"
    then = tmp_path / "persistence" / "migrations"
    then.mkdir(parents=True)
    for script in real.iterdir():
        if script.name.endswith(".sql") and script.name < "0022":
            (then / script.name).write_bytes(script.read_bytes())

    class ThatBuild:
        @staticmethod
        def files(_: str) -> Path:
            return tmp_path / "persistence"

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with open_pool(DATABASE_URL, schema=namespace) as pool:
            with monkeypatch.context() as that:
                that.setattr(database_module, "resources", ThatBuild)
                await migrate(pool)
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO projects (project_id, repository, trunk) VALUES ('vat', 'r', 'main')"
                )
                await connection.execute(
                    "INSERT INTO conversations (conversation_id, project_id) VALUES "
                    "('00000000-0000-7000-8000-000000000001', 'vat')"
                )
                for number, state, more in (
                    (1, "applied", ", ended_at, provider_cost_usd, usage"),
                    (2, "intended", ""),  # interrupted two hours ago
                    (3, "intended", ""),  # and one that began a minute ago
                ):
                    await connection.execute(
                        "INSERT INTO conversation_turns (turn_id, conversation_id, project_id, "
                        f"number, said, model, state, started_at{more}) VALUES (gen_random_uuid(), "
                        "'00000000-0000-7000-8000-000000000001', 'vat', %s, 'said', 'm', %s, "
                        "now() - %s::interval" + (", now(), 0.25, '[]'::jsonb)" if more else ")"),
                        (number, state, "1 minute" if number == 3 else "2 hours"),
                    )

            applied = await migrate(pool)

            assert "0023_turns_open_before_deadlines.sql" in applied
            account = (await live_usage(pool, "vat"))["by_role"]["interpreter"]
            assert (account["calls"], account["calls_whose_end_is_not_known"]) == (1, 1)
            assert account["calls_in_flight"] == 1  # the one a minute old may be running yet
            assert account["charged_by_the_provider"]["usd"] == "0.25"
            assert await give_up_on_turns_left_open(pool, "vat") == 1
            async with pool.connection() as connection:
                rows = await (
                    await connection.execute(
                        "SELECT number, state, provider_cost_usd, gives_up_at IS NOT NULL AS "
                        "timed, gives_up_at - started_at AS allowed FROM conversation_turns "
                        "ORDER BY number"
                    )
                ).fetchall()
            assert [(each["state"], each["timed"]) for each in rows] == [
                ("applied", False),  # settled: not touched
                ("uncertain", True),
                ("intended", True),
            ]
            assert rows[0]["provider_cost_usd"] == Decimal("0.25")
            assert rows[1]["allowed"].total_seconds() == 31 * 60
            # 3C-S4-3.3: a session of that build, still at its prompt through the upgrade,
            # records its next turn as that build did: with no deadline. It is given one.
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO conversation_turns (turn_id, conversation_id, project_id, "
                    "number, said, model) VALUES (gen_random_uuid(), "
                    "'00000000-0000-7000-8000-000000000001', 'vat', 4, 'after upgrade', 'm')"
                )
                late = await (
                    await connection.execute(
                        "SELECT gives_up_at - started_at AS allowed FROM conversation_turns "
                        "WHERE number = 4"
                    )
                ).fetchone()
                assert late is not None and late["allowed"].total_seconds() == 31 * 60
                await connection.execute(
                    "UPDATE conversation_turns SET started_at = started_at - interval '1 hour', "
                    "gives_up_at = gives_up_at - interval '1 hour' WHERE number = 4"
                )
            after = (await live_usage(pool, "vat"))["by_role"]["interpreter"]
            assert after["calls_whose_end_is_not_known"] == 2  # and it is given up on in turn
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


async def test_an_exchange_of_a_feature_cancelled_before_upgrade_is_retired(
    namespace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S2-2.5: cancelled under the build with `0026`, whose cancellation did not
    retire exchanges, with a round still owed. After upgrade the exchange is retired and
    the round abandoned, and the feature's other exchange, of a feature still open, is not."""
    from importlib import resources

    from relay.persistence import database as database_module
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    real = resources.files("relay.persistence") / "migrations"
    then = tmp_path / "persistence" / "migrations"
    then.mkdir(parents=True)
    for script in real.iterdir():
        if script.name.endswith(".sql") and script.name < "0027":
            (then / script.name).write_bytes(script.read_bytes())

    class ThatBuild:
        @staticmethod
        def files(_: str) -> Path:
            return tmp_path / "persistence"

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with open_pool(DATABASE_URL, schema=namespace) as pool:
            with monkeypatch.context() as that:
                that.setattr(database_module, "resources", ThatBuild)
                await migrate(pool)
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO projects (project_id, repository, trunk) VALUES ('vat', 'r', 'main')"
                )
                for feature, closed in (("F1", "cancelled"), ("F2", None)):
                    await connection.execute(
                        "INSERT INTO features (project_id, feature_id, problem, state, closed_by) "
                        "VALUES ('vat', %s, 'p', 'planning', %s)",
                        (feature, closed),
                    )
                    await connection.execute(
                        "INSERT INTO exchanges (exchange_id, project_id, feature_id, policy, "
                        "provider, model, cap, allowance) VALUES (gen_random_uuid(), 'vat', %s, "
                        "'best_effort', 'codex', 'm', 4, 4)",
                        (feature,),
                    )
                    await connection.execute(
                        "INSERT INTO exchange_rounds (round_id, exchange_id, number, "
                        "roadmap_revision, material, digest) SELECT gen_random_uuid(), "
                        "exchange_id, 1, 1, '{}'::jsonb, 'd' FROM exchanges WHERE feature_id = %s",
                        (feature,),
                    )

            assert "0027_exchanges_of_cancelled_features.sql" in await migrate(pool)

            async with pool.connection() as connection:
                rows = await (
                    await connection.execute(
                        "SELECT e.feature_id, e.state, r.state AS round FROM exchanges e "
                        "JOIN exchange_rounds r USING (exchange_id) ORDER BY e.feature_id"
                    )
                ).fetchall()
            assert [(each["feature_id"], each["state"], each["round"]) for each in rows] == [
                ("F1", "retired", "abandoned"),
                ("F2", "open", "owed"),
            ]
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')


async def test_a_gate_opened_on_a_cancelled_feature_before_upgrade_is_closed(
    namespace: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S4-S2-3.5: a late acceptance opened a gate on a cancelled feature under the build
    before. After upgrade the gate is closed and its inbox item with it, so an approval of
    it finds it no longer open; another feature's gate is not touched."""
    from importlib import resources

    from relay.persistence import database as database_module
    from relay.persistence.database import open_pool
    from tests.integration.conftest import DATABASE_URL

    real = resources.files("relay.persistence") / "migrations"
    then = tmp_path / "persistence" / "migrations"
    then.mkdir(parents=True)
    for script in real.iterdir():
        if script.name.endswith(".sql") and script.name < "0028":
            (then / script.name).write_bytes(script.read_bytes())

    class ThatBuild:
        @staticmethod
        def files(_: str) -> Path:
            return tmp_path / "persistence"

    async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
        await connection.execute(f'CREATE SCHEMA "{namespace}"')
    try:
        async with open_pool(DATABASE_URL, schema=namespace) as pool:
            with monkeypatch.context() as that:
                that.setattr(database_module, "resources", ThatBuild)
                await migrate(pool)
            async with pool.connection() as connection:
                await connection.execute(
                    "INSERT INTO projects (project_id, repository, trunk) VALUES ('vat', 'r', 'main')"
                )
                for feature, closed in (("F1", "cancelled"), ("F2", None)):
                    await connection.execute(
                        "INSERT INTO features (project_id, feature_id, problem, state, closed_by) "
                        "VALUES ('vat', %s, 'p', 'planning', %s)",
                        (feature, closed),
                    )
                    await connection.execute(
                        "INSERT INTO gates (gate_id, project_id, feature_id, kind, basis, "
                        "manifest, manifest_digest) VALUES (gen_random_uuid(), 'vat', %s, "
                        "'roadmap', '{}'::jsonb, '{}'::jsonb, 'd')",
                        (feature,),
                    )
                    await connection.execute(
                        "INSERT INTO inbox_items (item_id, project_id, kind, gate_id) SELECT "
                        "gen_random_uuid(), 'vat', 'gate', gate_id FROM gates WHERE feature_id = %s",
                        (feature,),
                    )

            assert "0028_gates_of_cancelled_features.sql" in await migrate(pool)

            async with pool.connection() as connection:
                rows = await (
                    await connection.execute(
                        "SELECT g.feature_id, g.state, i.state AS item FROM gates g "
                        "JOIN inbox_items i USING (gate_id) ORDER BY g.feature_id"
                    )
                ).fetchall()
            assert [(each["feature_id"], each["state"], each["item"]) for each in rows] == [
                ("F1", "superseded", "closed"),
                ("F2", "open", "open"),
            ]
    finally:
        async with open_pool(DATABASE_URL) as admin, admin.connection() as connection:
            await connection.execute(f'DROP SCHEMA "{namespace}" CASCADE')
