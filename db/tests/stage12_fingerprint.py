#!/usr/bin/env python3
"""Read-only deterministic main-database integrity fingerprint.

The live fingerprint uses a psycopg connection with a REPEATABLE READ,
READ ONLY transaction. Every query is executed through a server-side named
cursor and consumed in fetch batches, so rows are hashed incrementally in
Python rather than being buffered as a whole database dump or as all rows of a
table.

Covered objects and data
------------------------
- Migration ledger: public.schema_migrations.version_num, checksum, applied_at.
- Schemas: names, owners, ACL text.
- Relations: schema/name/kind, persistence, RLS and forced-RLS flags,
  replica identity, owner, ACL text, options, partition flag.
- Columns: position, name, formatted type, nullability, defaults presence,
  identity/generated mode, storage, compression, ACL text, options.
- Default expressions: pg_attrdef expressions.
- Indexes: names and pg_get_indexdef definitions plus validity/unique flags.
- Constraints: names, types, pg_get_constraintdef definitions, deferrability,
  validation state.
- Functions/procedures: identity arguments, kind, language, volatility,
  security-definer, leakproof, strict, settings, body/bin, owner, ACL text.
- Triggers: non-internal trigger definitions and enabled state.
- Policies: command, USING/WITH CHECK expressions, and role names.
- Types: names, kind/category, nullability, base type, owner, ACL text.
- Views and materialized views: pg_get_viewdef definitions.
- Extensions: name, version, schema.
- Sequences: pg_sequences metadata and last/start/min/max/increment/cache/
  cycle state.
- Table data: every row of every base table and materialized view in
  non-system schemas, including Timescale chunks and materialization tables,
  ordered by row JSON text and hashed incrementally.

Excluded global or non-database state
-------------------------------------
Roles, role membership, tablespaces, pg_database settings, large objects
(pg_largeobject), system catalogs, TOAST physical storage, planner statistics,
WAL, replication slots, transaction IDs, comments, and physical row layout are
not covered.

Concurrency limitation
----------------------
The read-only REPEATABLE READ snapshot gives a consistent view within each
capture, but concurrent DML, DDL, sequence use, maintenance, Timescale
background jobs, server-version changes, or other database activity can change
the fingerprint between the pre-check and post-check. This check detects
persistent changes visible to these queries; it does not prove that the main
database was never accessed. The session and transaction search_path are pinned
to `pg_catalog, public`, so the fingerprint never resolves objects through an
inherited or environment-controlled search_path.
"""
from __future__ import annotations

import hashlib
import itertools
import re
import struct
from dataclasses import dataclass

from stage12_env import DbUrl, Stage12Error

DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
USER_SCHEMA_FILTER = (
    "n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg_toast%' "
    "AND n.nspname NOT LIKE 'pg_temp_%'"
)
_CURSOR_IDS = itertools.count(1)


class FingerprintError(Stage12Error):
    """Fingerprint capture or comparison was unavailable or inconclusive."""


@dataclass(frozen=True)
class FingerprintResult:
    digest: str
    table_count: int


class FingerprintHasher:
    def __init__(self) -> None:
        self._hash = hashlib.sha256()
        self._field("stage12-fingerprint-v1")

    def _field(self, value: object) -> None:
        if value is None:
            data = b"\x00"
        else:
            data = b"\x01" + str(value).encode("utf-8")
        self._hash.update(struct.pack(">Q", len(data)))
        self._hash.update(data)

    def section(self, name: str) -> None:
        self._field("SECTION")
        self._field(name)

    def row(self, values: object) -> None:
        self._field("ROW")
        for value in values:
            self._field(value)

    def hexdigest(self) -> str:
        return self._hash.hexdigest()


def compare_fingerprints(before: str | None, after: str | None) -> None:
    if not before or not after:
        raise FingerprintError("fingerprint comparison is inconclusive")
    if not DIGEST_RE.fullmatch(before) or not DIGEST_RE.fullmatch(after):
        raise FingerprintError("fingerprint comparison has an invalid digest")
    if before != after:
        raise FingerprintError("main-database fingerprint changed")


def _stream(conn: object, hasher: FingerprintHasher, section: str, query: object) -> None:
    hasher.section(section)
    name = f"stage12_fp_{next(_CURSOR_IDS)}"
    with conn.cursor(name=name) as cur:
        cur.itersize = 1000
        cur.execute(query)
        for row in cur:
            hasher.row(row)


def _stream_table(conn: object, hasher: FingerprintHasher, schema: str, table: str) -> int:
    from psycopg import sql

    hasher.section("table")
    hasher.row((schema, table))
    query = sql.SQL(
        "SELECT row_to_json(t)::text FROM {}.{} AS t "
        "ORDER BY row_to_json(t)::text"
    ).format(sql.Identifier(schema), sql.Identifier(table))
    name = f"stage12_fp_data_{next(_CURSOR_IDS)}"
    count = 0
    with conn.cursor(name=name) as cur:
        cur.itersize = 1000
        cur.execute(query)
        for row in cur:
            hasher.row(row)
            count += 1
    hasher.section("table_end")
    hasher.row((schema, table, count))
    return count


def capture_fingerprint(
    url: DbUrl,
    *,
    connect_timeout: int = 10,
    statement_timeout_ms: int = 300000,
) -> FingerprintResult:
    try:
        import psycopg
    except ImportError as exc:
        raise FingerprintError("psycopg is required for fingerprinting") from exc

    hasher = FingerprintHasher()
    table_count = 0
    try:
        with psycopg.connect(
            host=url.hostname,
            port=url.port,
            dbname=url.database,
            user=url.username,
            password=url.password,
            connect_timeout=connect_timeout,
            options=(
                "-c default_transaction_read_only=on "
                "-c search_path=pg_catalog,public"
            ),
        ) as conn:
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT set_config('search_path', %s, true)",
                    ("pg_catalog,public",),
                )
                cur.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(statement_timeout_ms),),
                )
                cur.execute(
                    "SELECT set_config('lock_timeout', %s, true)",
                    ("10000",),
                )

            _stream(
                conn,
                hasher,
                "identity",
                "SELECT current_database(), current_setting('server_version'), "
                "pg_is_in_recovery()::text",
            )
            _stream(
                conn,
                hasher,
                "migration_ledger",
                "SELECT version_num, checksum, applied_at::text "
                "FROM public.schema_migrations ORDER BY version_num",
            )
            _stream(
                conn,
                hasher,
                "schemas",
                "SELECT n.nspname, pg_get_userbyid(n.nspowner), "
                "coalesce(n.nspacl::text, '') "
                "FROM pg_namespace n "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname",
            )
            _stream(
                conn,
                hasher,
                "relations",
                "SELECT n.nspname, c.relname, c.relkind, c.relpersistence, "
                "c.relrowsecurity::text, c.relforcerowsecurity::text, "
                "c.relreplident, pg_get_userbyid(c.relowner), "
                "coalesce(c.relacl::text, ''), "
                "coalesce(c.reloptions::text, ''), "
                "c.relispartition::text "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, c.relkind",
            )
            _stream(
                conn,
                hasher,
                "columns",
                "SELECT n.nspname, c.relname, a.attnum::text, a.attname, "
                "format_type(a.atttypid, a.atttypmod), a.attnotnull::text, "
                "a.atthasdef::text, a.attidentity, a.attgenerated, "
                "a.attstorage, a.attcompression, "
                "coalesce(a.attacl::text, ''), "
                "coalesce(a.attoptions::text, '') "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE a.attnum > 0 AND NOT a.attisdropped "
                f"AND {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, a.attnum",
            )
            _stream(
                conn,
                hasher,
                "defaults",
                "SELECT n.nspname, c.relname, a.attname, "
                "pg_get_expr(d.adbin, d.adrelid) "
                "FROM pg_attrdef d "
                "JOIN pg_class c ON c.oid = d.adrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.adnum "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, a.attnum",
            )
            _stream(
                conn,
                hasher,
                "indexes",
                "SELECT n.nspname, c.relname, ic.relname, "
                "pg_get_indexdef(i.indexrelid), i.indisunique::text, "
                "i.indisprimary::text, i.indisvalid::text, "
                "i.indisready::text, i.indislive::text "
                "FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indrelid "
                "JOIN pg_class ic ON ic.oid = i.indexrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, ic.relname",
            )
            _stream(
                conn,
                hasher,
                "constraints",
                "SELECT n.nspname, c.relname, con.conname, con.contype, "
                "pg_get_constraintdef(con.oid), con.condeferrable::text, "
                "con.condeferred::text, con.convalidated::text "
                "FROM pg_constraint con "
                "JOIN pg_class c ON c.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, con.conname",
            )
            _stream(
                conn,
                hasher,
                "functions",
                "SELECT n.nspname, p.proname, "
                "pg_get_function_identity_arguments(p.oid), p.prokind, "
                "l.lanname, p.provolatile, p.prosecdef::text, "
                "p.proleakproof::text, p.proisstrict::text, "
                "coalesce(p.proconfig::text, ''), "
                "coalesce(p.prosrc, ''), coalesce(p.probin, ''), "
                "pg_get_userbyid(p.proowner), coalesce(p.proacl::text, '') "
                "FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "JOIN pg_language l ON l.oid = p.prolang "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, p.proname, "
                "pg_get_function_identity_arguments(p.oid)",
            )
            _stream(
                conn,
                hasher,
                "triggers",
                "SELECT n.nspname, c.relname, t.tgname, "
                "pg_get_triggerdef(t.oid), t.tgenabled "
                "FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE NOT t.tgisinternal AND {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, t.tgname",
            )
            _stream(
                conn,
                hasher,
                "policies",
                "SELECT n.nspname, c.relname, p.polname, p.polcmd, "
                "coalesce(pg_get_expr(p.polqual, p.polrelid), ''), "
                "coalesce(pg_get_expr(p.polwithcheck, p.polrelid), ''), "
                "coalesce((SELECT string_agg(pg_get_userbyid(r), ',' "
                "ORDER BY pg_get_userbyid(r)) FROM unnest(p.polroles) AS r), '') "
                "FROM pg_policy p "
                "JOIN pg_class c ON c.oid = p.polrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname, p.polname",
            )
            _stream(
                conn,
                hasher,
                "types",
                "SELECT n.nspname, t.typname, t.typtype, t.typcategory, "
                "t.typnotnull::text, "
                "coalesce(format_type(t.typbasetype, t.typtypmod), ''), "
                "pg_get_userbyid(t.typowner), coalesce(t.typacl::text, ''), "
                "t.typrelid::text "
                "FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                f"WHERE {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, t.typname",
            )
            _stream(
                conn,
                hasher,
                "views",
                "SELECT n.nspname, c.relname, pg_get_viewdef(c.oid, true) "
                "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                f"WHERE c.relkind IN ('v', 'm') AND {USER_SCHEMA_FILTER} "
                "ORDER BY n.nspname, c.relname",
            )
            _stream(
                conn,
                hasher,
                "extensions",
                "SELECT e.extname, e.extversion, n.nspname "
                "FROM pg_extension e "
                "JOIN pg_namespace n ON n.oid = e.extnamespace "
                "ORDER BY e.extname",
            )
            _stream(
                conn,
                hasher,
                "sequences",
                "SELECT schemaname, sequencename, coalesce(last_value::text, ''), "
                "coalesce(start_value::text, ''), increment_by::text, "
                "coalesce(max_value::text, ''), coalesce(min_value::text, ''), "
                "cache_size::text, cycle::text "
                "FROM pg_sequences "
                "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') "
                "AND schemaname NOT LIKE 'pg_toast%' "
                "AND schemaname NOT LIKE 'pg_temp_%' "
                "ORDER BY schemaname, sequencename",
            )

            tables: list[tuple[str, str]] = []
            name = f"stage12_fp_tables_{next(_CURSOR_IDS)}"
            with conn.cursor(name=name) as cur:
                cur.itersize = 1000
                cur.execute(
                    "SELECT n.nspname, c.relname "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE c.relkind IN ('r', 'm') "
                    f"AND {USER_SCHEMA_FILTER} "
                    "ORDER BY n.nspname, c.relname"
                )
                for row in cur:
                    tables.append((row[0], row[1]))
            hasher.section("tables")
            for schema, table in tables:
                _stream_table(conn, hasher, schema, table)
                table_count += 1
            hasher.section("tables_end")
            conn.rollback()
    except FingerprintError:
        raise
    except Exception:
        raise FingerprintError("main-database fingerprint is unavailable") from None
    return FingerprintResult(digest=hasher.hexdigest(), table_count=table_count)
