#!/usr/bin/env python3
"""Shared Stage 12 continuous-aggregate job matching and retention components.

TimescaleDB can expose a continuous-aggregate job against either the
schema-qualified view name or the schema-qualified materialization hypertable
name. Stage 12 checks must accept both catalog representations and must verify
retention intervals by their EXTRACT components, not by text or full-interval
equality alone.
"""
from __future__ import annotations

from collections.abc import Mapping

AGGREGATE_VIEWS = (
    "metric_if_5m_v1",
    "metric_host_5m_v1",
    "metric_sensor_5m_v1",
    "metric_if_1h_v1",
    "metric_host_1h_v1",
    "metric_sensor_1h_v1",
)

CAGG_OWNER = "app_tenant_cagg_owner"

RETENTION_COMPONENT_NAMES = ("year", "month", "day", "hour", "minute", "second")

FIVE_MINUTE_RETENTION = (0, 0, 90, 0, 0, 0)
HOURLY_RETENTION = (1, 0, 0, 0, 0, 0)

RETENTION_EXPECTATIONS = {
    "metric_if_5m_v1": FIVE_MINUTE_RETENTION,
    "metric_host_5m_v1": FIVE_MINUTE_RETENTION,
    "metric_sensor_5m_v1": FIVE_MINUTE_RETENTION,
    "metric_if_1h_v1": HOURLY_RETENTION,
    "metric_host_1h_v1": HOURLY_RETENTION,
    "metric_sensor_1h_v1": HOURLY_RETENTION,
}


def expected_retention_components(view):
    try:
        return RETENTION_EXPECTATIONS[view]
    except KeyError:
        raise ValueError(f"unknown Stage 12 aggregate view: {view}") from None


def catalog_job_keys(view_schema, view_name, mat_schema, mat_name):
    """Return every catalog key that can identify the aggregate's jobs."""
    keys = [(view_schema, view_name)]
    if mat_schema is not None and mat_name is not None:
        materialization = (mat_schema, mat_name)
        if materialization not in keys:
            keys.append(materialization)
    return tuple(keys)


def job_matches_view(
    job_schema,
    job_name,
    view_schema,
    view_name,
    mat_schema,
    mat_name,
):
    return (job_schema, job_name) in catalog_job_keys(
        view_schema, view_name, mat_schema, mat_name
    )


def _normalize_component(value):
    if value is None:
        return None
    try:
        integer = int(value)
    except (TypeError, ValueError):
        return value
    return integer if integer == value else value


def retention_components_match(view, values):
    expected = expected_retention_components(view)
    if isinstance(values, Mapping):
        normalized = {str(key).lower(): value for key, value in values.items()}
        try:
            actual = tuple(
                _normalize_component(normalized[name])
                for name in RETENTION_COMPONENT_NAMES
            )
        except KeyError:
            return False
    else:
        actual = tuple(values)
        if len(actual) != len(RETENTION_COMPONENT_NAMES):
            return False
        actual = tuple(_normalize_component(value) for value in actual)
    return actual == expected


def retention_component_sql(interval_expression):
    return ", ".join(
        f"EXTRACT({name.upper()} FROM {interval_expression})"
        for name in RETENTION_COMPONENT_NAMES
    )


def job_join_condition(job_alias="j", cagg_alias="ca"):
    return (
        f"(({job_alias}.hypertable_schema = {cagg_alias}.view_schema "
        f"AND {job_alias}.hypertable_name::text = {cagg_alias}.view_name::text) "
        f"OR ({job_alias}.hypertable_schema = "
        f"{cagg_alias}.materialization_hypertable_schema "
        f"AND {job_alias}.hypertable_name::text = "
        f"{cagg_alias}.materialization_hypertable_name::text))"
    )
