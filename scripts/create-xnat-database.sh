#!/bin/bash
# Create the xnat role and database in xnat-postgres-0, if they do not exist yet.
# The password comes from Secret xnat-postgres. An existing role is not changed.
set -euo pipefail
KUBECTL="${KUBECTL:-kubectl}"
password=$($KUBECTL -n ais-xnat get secret xnat-postgres -o jsonpath='{.data.password}' | base64 -d)
$KUBECTL -n ais-xnat exec -i xnat-postgres-0 -- \
    sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" exec psql -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 -q' <<SQL
\\set password '${password//\'/\'\'}'
SELECT format('CREATE ROLE xnat LOGIN PASSWORD %L', :'password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xnat') \\gexec
SELECT 'CREATE DATABASE xnat OWNER xnat'
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'xnat') \\gexec
SQL
