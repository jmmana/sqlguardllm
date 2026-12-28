#!/bin/sh
# Attacks four databases without and with sqlguardllm, writes the report and removes what it created.
# Usage: sh benchmarks/before_after/run.sh [folder for the results]
# Needs Docker with Compose, and uv. SERVERS="postgres mysql" leaves SQL Server out (about 2 GB of memory).
# VERSION=1.2.2 attacks a published version instead of this checkout.
set -eu
cd "$(dirname "$0")/../.."

out=${1:-before-after-results}
servers=${SERVERS-postgres mysql sqlserver}
SQLGUARD_LAB_PASSWORD="Lab-1$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')" # for this run only
export SQLGUARD_LAB_PASSWORD
export SQLGUARD_PG_URL="postgresql://postgres:$SQLGUARD_LAB_PASSWORD@127.0.0.1:${SQLGUARD_PG_PORT:-55432}/postgres"
export SQLGUARD_MYSQL_URL="mysql://root:$SQLGUARD_LAB_PASSWORD@127.0.0.1:${SQLGUARD_MYSQL_PORT:-53306}/mysql"
export SQLGUARD_MSSQL_URL="mssql://sa:$SQLGUARD_LAB_PASSWORD@127.0.0.1:${SQLGUARD_MSSQL_PORT:-51433}/master"

compose() { docker compose -f benchmarks/before_after/compose.yaml "$@"; }
library="--with-editable ."
if [ -n "${VERSION-}" ]; then library="--with sqlguardllm==$VERSION"; fi
python() {
  # shellcheck disable=SC2086 # an option and its value
  uv run --no-project --python 3.12 $library --with sqlalchemy --with "psycopg[binary]" \
    --with pymysql --with cryptography --with pymssql python "$@"
}

if [ -n "$servers" ]; then
  trap 'compose down --volumes' EXIT
  trap 'exit 130' INT TERM
  # shellcheck disable=SC2086 # one word per server
  compose up --detach --wait $servers
fi

failed=0
for engine in sqlite $servers; do # one at a time, so a busy machine does not turn an attack into a timeout
  python -m benchmarks.before_after --engine "$engine" --out "$out" || failed=1
done
python -m benchmarks.before_after.report "$out" --out "$out/REPORT.md" --compare playground/results/data
exit "$failed"
