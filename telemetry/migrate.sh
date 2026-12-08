#!/usr/bin/env bash
set -euo pipefail

retention_days="${RETENTION_DAYS:-90}"
detail_days="${DETAIL_RETENTION_DAYS:-90}"

ch() {
  "${CLICKHOUSE_CLIENT:-clickhouse-client}" --host=127.0.0.1 --port="${CLICKHOUSE_PORT:-9000}" "$@"
}

set_ttl() {
  local table="$1" column="$2" days="$3"
  local wanted="toDateTime(${column}) + toIntervalDay(${days})"
  [ "$(ch --query "EXISTS TABLE ${table}")" = 1 ] || return 0
  if ! ch --query "SELECT engine_full FROM system.tables WHERE database || '.' || name = '${table}'" | grep -qF "TTL ${wanted}"; then
    ch --query "ALTER TABLE ${table} MODIFY TTL ${wanted}"
    echo "retention ${table}: ${days} days"
  fi
}

populate() {
  local mv="$1" table="$2"
  local marker="populate:${table}"
  [ "$(ch --query "SELECT count() FROM ai.migrations FINAL WHERE name = '${marker}'")" = 0 ] || return 0
  local cutoff columns select
  cutoff="$(ch --query "SELECT toString(metadata_modification_time) FROM system.tables WHERE database = 'ai' AND name = '${mv}'")"
  columns="$(ch --query "SELECT arrayStringConcat(groupArray(name), ', ') FROM (SELECT name FROM system.columns WHERE database = 'ai' AND table = '${mv}' ORDER BY position)")"
  select="$(ch --query "SELECT as_select FROM system.tables WHERE database = 'ai' AND name = '${mv}' FORMAT TSVRaw")"
  ch --query "
    INSERT INTO ${table} (${columns})
    SELECT ${columns}
    FROM (${select})
    WHERE ts < toDateTime('${cutoff}')
      AND (
        ts < toDateTime('${cutoff}') - INTERVAL 1 HOUR
        OR (ts, session_id) NOT IN (
          SELECT ts, session_id FROM ${table} WHERE ts >= toDateTime('${cutoff}') - INTERVAL 1 HOUR
        )
      )"
  ch --query "INSERT INTO ai.migrations (name) VALUES ('${marker}')"
  echo "populated ${table} from raw rows before ${cutoff}"
}

populate event_log_mv ai.event_log
populate timing_log_mv ai.timing_log
populate outcome_log_mv ai.outcome_log

set_ttl otel.otel_logs Timestamp "$retention_days"
set_ttl otel.otel_traces Timestamp "$retention_days"
set_ttl otel.otel_traces_trace_id_ts Start "$retention_days"
for metric_table in sum gauge histogram exponential_histogram summary; do
  set_ttl "otel.otel_metrics_${metric_table}" TimeUnix "$retention_days"
done
set_ttl ai.event_log ts "$detail_days"
set_ttl ai.timing_log ts "$detail_days"
set_ttl ai.outcome_log ts "$detail_days"
